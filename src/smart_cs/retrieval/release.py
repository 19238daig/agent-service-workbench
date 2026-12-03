"""Rebind a policy segment or remove it before reviewing the remaining response."""
from smart_cs.retrieval.evidence import revalidate_evidence, unavailable_reason
from smart_cs.retrieval.grounding import GroundedAnswerService, PROTOCOL, SCOPE_NOTICE
from smart_cs.schemas.errors import ApplicationError


def policy_task_reason(reason):
    if reason in ('retrieval_unavailable', 'capacity_exceeded'):
        return 'POLICY_RETRIEVAL_UNAVAILABLE'
    return 'POLICY_EVIDENCE_UNAVAILABLE'


def policy_notice(reason, source=''):
    """Use the same server-owned text for task collection and release checks."""
    answer = GroundedAnswerService.stopped(reason)['answer']
    if '到账' in source:
        return '关于退款到账时间，' + answer
    if '运费' in source:
        return '关于运费规则，' + answer
    return answer


def withdraw_policy(state, reason):
    stopped = GroundedAnswerService.stopped(reason)
    text = stopped['answer']
    evidence = {k: v for k, v in stopped.items() if k != 'answer'}
    evidence.update(retrieved_count=0, used_count=0, sources=[])
    results = dict(state.get('sub_results') or {})
    plan = dict(state.get('task_plan') or {})
    tasks = [dict(task) for task in plan.get('tasks', [])]
    blocked = set()
    for task in tasks:
        if task['kind'] == 'policy_lookup':
            notice = policy_notice(reason, (task.get('source') or {}).get('text', ''))
            task.update(result={'text': notice, 'knowledge_evidence': evidence},
                        status='blocked', reason_code=policy_task_reason(reason))
            blocked.add(task['id'])
            results[task['id']] = notice
        elif blocked.intersection(task['depends_on']):
            blocked.add(task['id'])
            results.pop(task['id'], None)
            task.update(result={}, status='blocked', reason_code='TASK_DEPENDENCY_UNSATISFIED')
    if tasks:
        plan.update(tasks=tasks, active_task_id=None)
        if not any(t['status'] == 'needs_information' for t in tasks):
            partial = plan.get('protocol') == 'finite-tasks-v2' and any(t['status'] == 'completed' for t in tasks)
            plan.update(status='partial' if partial else 'blocked', missing_fields=[])
    else:
        results['knowledge_rag'] = text
    results.pop('compliance', None)
    if tasks:
        results.pop('knowledge_rag', None)
    update = {}
    if state.get('action_plan') and not state['action_plan'].get('read_only'):
        # A previously reviewed draft binds the old policy and must be re-planned.
        results.pop('ticket_handler', None)
        results['task_notice'] = '政策依据已变化，本轮办理已停止，请重新提出申请。'
        update = {'action_plan': {}, 'action_review': {}, 'action_request': {}}
    return {**state, **update, 'task_plan': plan, 'knowledge_evidence': evidence, 'sub_results': results,
            'content_review': {}, 'compliance_passed': False, 'final_response': ''}


async def release_state(state, database, identity):
    """Return the original object for a valid release, a new object requiring review otherwise."""
    evidence = state.get('knowledge_evidence') or {}
    results = state.get('sub_results') or {}
    sources = {task['id']: (task.get('source') or {}).get('text', '')
               for task in (state.get('task_plan') or {}).get('tasks', [])
               if task['kind'] == 'policy_lookup' and task['id'] in results}
    if 'knowledge_rag' in results:
        sources['knowledge_rag'] = ''
    if not sources and not evidence:
        return state
    try:
        if evidence.get('protocol') != PROTOCOL:
            return withdraw_policy(state, 'retrieval_unavailable')
        if evidence.get('status') == 'clarify':
            try:
                reason = evidence.get('reason_code')
                matches = all(results[key] == policy_notice(reason, source) for key, source in sources.items())
            except KeyError:
                return withdraw_policy(state, 'invalid_output')
            if sources and not evidence.get('citations') and not evidence.get('claims') and matches:
                return state
            return withdraw_policy(state, 'invalid_output')
        if (not sources or evidence.get('status') != 'answered' or not evidence.get('citations')
                or not evidence.get('claims') or evidence.get('support_check') != 'literal_quote_and_model_review'):
            return withdraw_policy(state, 'invalid_output')
        rendered = '\n\n'.join(c['text'] + ' ' + ''.join(f'[{n}]' for n in c['citation_numbers'])
                                 for c in evidence['claims']) + '\n\n' + SCOPE_NOTICE
        if any(results[key] != rendered for key in sources):
            return withdraw_policy(state, 'invalid_output')
        if database is None:
            raise ApplicationError('UNVERIFIED_RETRIEVER', '缺少可复核的检索来源。', 503)
        await revalidate_evidence(database, evidence, identity)
    except (KeyError, TypeError, ValueError):
        return withdraw_policy(state, 'invalid_output')
    except Exception as error:
        reason = unavailable_reason(error)
        if reason is None:
            raise
        return withdraw_policy(state, reason)
    return state
