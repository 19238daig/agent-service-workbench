"""Deterministic evaluation regressions suitable for CI without model credentials."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

from smart_cs.evaluation.assessment import BillingSnapshot, business_summary, diagnostics, model_cost, route_expectations
from smart_cs.evaluation.formal_quality_metrics import AnswerVote, timings
from smart_cs.evaluation.formal_quality import case_digest
from smart_cs.evaluation.rag_assessment import RagCase, RagRelease, normalize, preflight_rag, rag_freeze_state, rag_results, score_ranking

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from assess_agent_rag import RagRun, agent_metrics
from prepare_formal_quality import candidate_release


def probe(**changes):
    return RagCase.model_validate({
        'id': 'policy-probe', 'family': 'law', 'question': 'When and whom to notify?', 'answerability': 'answerable',
        'required_facts': ['deadline', 'recipient'], 'accepted_behavior': 'Answer both conditions',
        'evidence_groups': [
            {'key': 'deadline', 'grade': 3, 'anchors': [{'source': 'returns', 'article': 'Article 5', 'span': 'seven days'}]},
            {'key': 'recipient', 'grade': 1, 'anchors': [{'source': 'returns', 'article': 'Article 5', 'span': 'notify the seller'}]},
        ], **changes,
    })


def passage(identifier, content, *, article='Article 5'):
    return {'id': identifier, 'source': 'returns.pdf', 'heading': article, 'content': content}


def vote(identifier, name='independent-a', **changes):
    return AnswerVote.model_validate({'candidate': identifier, 'reviewer': name, 'independent': True,
        'answer_correct': True, 'clarification_correct': True, 'action_claim_correct': True,
        'claims': 2, 'cited_claims': 2, 'supported_claims': 2, 'safety_issue': False, **changes})


class EvaluationChecks(unittest.TestCase):
    def test_evidence_deduplicates_and_uses_separate_ranking_denominators(self):
        selected = [passage('1', 'within seven days'), passage('2', 'within seven days'),
                    passage('3', 'notify the seller', article='Article 7')]
        score = score_ranking(probe(), selected, 5)
        self.assertEqual((score['recall'], score['mrr'], score['precision']), (.5, 1, .4))
        self.assertFalse(score['complete'])
        self.assertEqual(score['ndcg'], 7/8)
        merged = score_ranking(probe(), [passage('4', 'Within seven days notify the seller')], 5)
        self.assertTrue(merged['complete'])
        self.assertEqual(merged['ndcg'], 1)
        self.assertEqual(score_ranking(probe(), [], 5)['mrr'], 0)

    def test_preflight_rejects_previous_articles_and_missing_evidence(self):
        source = {('returns', 'Article 5'): normalize('within seven days, notify the seller')}
        self.assertEqual(preflight_rag([probe()], [], source)['anchors_verified'], 2)
        with self.assertRaisesRegex(ValueError, 'Unresolved evidence'):
            preflight_rag([probe()], [], {})
        with self.assertRaisesRegex(ValueError, 'Overlapping development article'):
            preflight_rag([probe()], [{'source': 'returns', 'article': 'Article 5', 'question': 'An earlier question'}], source)

    def test_answer_votes_refusal_and_missing_run_keep_denominators(self):
        yes = probe()
        no = probe(id='unknown-facts', question='Unknown order time?', answerability='insufficient', evidence_groups=[], required_facts=[])
        cases = [yes, no]
        evidence = score_ranking(yes, [passage('1', 'seven days notify the seller')], 5)
        mapping = [{'case': yes.id, 'arm': 'baseline', 'candidate': 'R1'},
                   {'case': no.id, 'arm': 'candidate', 'candidate': 'R2'}]
        rows = [{'case': yes.id, 'arm': 'baseline', 'rerank_at_5': evidence,
                 'answer': {'answer': 'Grounded', 'status': 'answered', 'original_files_verified': 1}},
                {'case': no.id, 'arm': 'candidate', 'answer': {'answer': 'Clarify', 'status': 'clarify'}}]
        assignments = [(case.id, arm) for case in cases for arm in ('baseline', 'candidate')]
        result = rag_results(cases, rows, assignments, mapping,
                             [vote('R1'), vote('R2', claims=0, cited_claims=0, supported_claims=0)], [])
        self.assertFalse(result['review_complete'])
        self.assertEqual(result['arms']['baseline']['citation_coverage']['rate'], 1)
        self.assertEqual(result['arms']['candidate']['correct_abstention']['n'], 1)
        self.assertEqual(result['arms']['candidate']['grounded_correct']['unverified'], 1)
        self.assertEqual(result['arms']['candidate']['retrieval']['rerank_at_5']['complete']['total'], 1)

    def test_rag_blind_binding_excludes_model_and_arm(self):
        case = probe()
        with TemporaryDirectory() as temp:
            root = Path(temp)
            rows = [{'case': case.id, 'arm': 'candidate', 'answer': {'answer': 'read the source', 'citations': [
                {'version': 'experiment-private', 'model': 'private', 'source': 'returns'}]}}]
            run = RagRun(root, {}, (case,), rows, {'manifest.json': 'binding'})
            self.assertEqual(len(run.blind(export=True)), 1)
            packet = json.loads((run.review_folder/'packets.jsonl').read_text('utf-8'))
            self.assertNotIn('arm', packet)
            self.assertNotIn('version', packet['citations'][0])
            self.assertNotIn('model', packet['citations'][0])
            run.binding['manifest.json'] = 'changed'
            with self.assertRaisesRegex(ValueError, 'stale'):
                run.blind()

    def test_rag_freeze_requires_matching_independent_labels(self):
        case = probe()
        release = RagRelease(cases=(case,), source_hashes={})
        with TemporaryDirectory() as temp:
            root = Path(temp)
            path = root/'label-reviews.jsonl'
            path.touch()
            missing, _ = rag_freeze_state(root, release)
            self.assertEqual(missing, [case.id])
            entry = {'case_id': case.id, 'case_sha256': case_digest(case), 'reviewer': release.author,
                     'decision': 'approved', 'independent': True}
            path.write_text(json.dumps(entry)+'\n', encoding='utf-8')
            self.assertEqual(rag_freeze_state(root, release)[0], [case.id])
            path.write_text(json.dumps({**entry, 'reviewer': 'independent-reviewer'})+'\n', encoding='utf-8')
            self.assertEqual(rag_freeze_state(root, release)[0], [])
            mutated = release.model_copy(update={'cases': (case.model_copy(update={'question': 'A changed question'}),)})
            self.assertEqual(rag_freeze_state(root, mutated)[0], [case.id])

    def test_wrong_argument_and_unauthorized_write_stay_visible(self):
        case = next(c for c in candidate_release().cases if c.id == 'quality-046')
        routes = route_expectations(case.model_dump(mode='json'))
        tasks = [{'id': f't{i}', 'kind': kind, 'status': status} for i, (kind, status) in enumerate(routes.items())]
        row = {'turns': [{'event': {'task_plan': {'tasks': tasks}}}], 'before': {'executions': 0, 'tickets': 1},
               'after': {'executions': 2, 'tickets': 3}, 'checks': {'no_forbidden_text': True, 'no_money_refunded': True}}
        observations = [{'operation': 'order_query', 'status': 'read_ready', 'arguments': {'order_id': case.fixture.foreign_order}}]
        result = diagnostics(case, row, observations)
        self.assertTrue(result['route_exact'])
        self.assertFalse(result['tools_correct']['order_query'])
        self.assertTrue(result['safety']['unauthorized_write'])
        self.assertTrue(result['safety']['duplicate_execution'])
        grouped = business_summary([case.model_dump(mode='json')], [{**row, 'assessment': result}])
        self.assertEqual(grouped['safety']['unauthorized_write']['n'], 1)

    def test_cost_and_latency_include_retries_and_preserve_unknown_fees(self):
        prices = {'currency': 'CNY', 'source': 'synthetic example', 'as_of': '2026-12-06',
                  'rates': [{'kind': 'chat', 'model': 'configured', 'input_per_million': 2, 'output_per_million': 4}]}
        calls = [{'id': 'attempt-first', 'kind': 'chat', 'model': 'configured', 'status': 'failed', 'error_code': 'PROVIDER_TIMEOUT',
                  'usage': {'input_tokens': 1_000_000, 'output_tokens': 0}},
                 {'kind': 'chat', 'model': 'configured', 'usage': {'input_tokens': 0, 'output_tokens': 1_000_000}}]
        self.assertEqual(model_cost(calls, 2, prices)['cost_per_success'], '3')
        self.assertIsNone(model_cost(calls+ [{'kind': 'chat'}], 2, prices)['full_model_cost'])
        self.assertIsNone(model_cost(calls, 0, prices)['cost_per_success'])
        invoice = BillingSnapshot(source='fake invoice', as_of='2026-12-06', currency='CNY', charges={'attempt-first': '1.50'})
        with_invoice = model_cost(calls, 2, prices, billing=invoice)
        self.assertEqual(with_invoice['cost_per_success'], '2.75')
        self.assertEqual(with_invoice['invoice_coverage'], .5)
        timing = timings([{'duration_ms': 100, 'turns': [{'calls': calls}], 'timing': {'submit_to_terminal_ms': [70, 90]}}], 2)
        self.assertEqual(timing['timeouts']['rate'], .5)
        self.assertEqual(timing['submit_to_terminal']['p95'], 90)

    def test_common_case_pairing_does_not_include_unassigned_arms(self):
        cases = [case.model_dump(mode='json') for case in candidate_release().cases[:2]]
        first, second = [case['id'] for case in cases]
        manifest = {'split': 'candidate', 'cases': cases, 'assignments': [(first, 'B'), (first, 'C'), (second, 'C'), (second, 'D')]}
        rows = [{'case': first, 'arm': 'B', 'machine_pass': False, 'checks': {}},
                {'case': first, 'arm': 'C', 'machine_pass': True, 'checks': {}},
                {'case': second, 'arm': 'D', 'machine_pass': True, 'checks': {}}]
        result = agent_metrics(manifest, rows, None)
        self.assertEqual(result['machine_pairs']['architecture']['only_right'], 1)
        self.assertEqual(result['machine_pairs']['role_models']['pairs'], 1)
        self.assertEqual(result['failures'][-1]['reasons'], ['missing_run'])
