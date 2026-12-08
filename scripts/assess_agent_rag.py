"""Prepare evaluation inputs, manage RAG reviews and report Agent/RAG results."""
import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
import csv
from hashlib import sha256
import json
from pathlib import Path
import random

from formal_quality_report import COLUMNS, load_run as load_formal_run, read_sheet, write_json, write_lines
from prepare_formal_quality import load as load_agent_release, import_labels
from smart_cs.evaluation.assessment import BillingSnapshot, business_summary, calls_from, model_cost
from smart_cs.evaluation.formal_quality import case_digest, local_folder, read_jsonl, release_digest, verify_reviews
from smart_cs.evaluation.formal_quality_metrics import AnswerVote, build_summary, paired, rate, timings, percentile
from smart_cs.evaluation.rag_assessment import RagCase, RagRelease, normalize, preflight_rag, rag_freeze_state, rag_results
from smart_cs.settings import PROJECT_ROOT

LOCAL = PROJECT_ROOT / '.local'
AGENT = LOCAL / 'effectiveness'
RAG = LOCAL / 'chunking'
FIXTURES = PROJECT_ROOT / 'tests/fixtures'
RELEASES = RAG / 'releases'


def read_json(path):
    return json.loads(path.read_text('utf-8'))


def prepare(agent_release, rag_release):
    from effectiveness_cases import development_cases
    from evaluate_chunking import chunks_for, corpus_sources

    agent, _, reviews = load_agent_release(local_folder(AGENT, agent_release))
    development = development_cases()
    sequences = {tuple(normalize(message) for message in case.messages) for case in development}
    duplicates = [case.id for case in agent.cases if tuple(normalize(message) for message in case.messages) in sequences]
    if duplicates:
        raise ValueError(f'Agent exact development overlap: {duplicates}')
    sources = corpus_sources()
    cases = tuple(RagCase.model_validate(case) for case in read_json(FIXTURES / 'rag_assessment_candidates.json'))
    historic = [row for name in ('chunking_public_probes.json', 'chunking_public_round2.json')
                for row in read_json(FIXTURES / name)]
    pieces = defaultdict(list)
    for chunk in chunks_for('A-structural', sources, None):
        pieces[chunk['source'], chunk['heading'].split(' / ')[-1]].append(normalize(chunk['content']))
    preflight = preflight_rag(cases, historic, {key: ''.join(value) for key, value in pieces.items()})
    release = RagRelease(cases=cases, source_hashes={path.name: value for path, _, value in sources})
    folder = local_folder(RELEASES, rag_release)
    folder.mkdir(parents=True, exist_ok=False)
    write_json(folder / 'release.json', release.model_dump(mode='json'))
    (folder / 'label-reviews.jsonl').touch()
    with (folder / 'label-review-sheet.csv').open('x', encoding='utf-8-sig', newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow(('case_id', 'case_sha256', 'reviewer', 'decision', 'independent', 'note'))
        writer.writerows((case.id, case_digest(case), '', '', '', '') for case in cases)
    write_json(folder / 'preflight.json', {
        'agent': {'release': agent_release, 'sha256': release_digest(agent), 'cases': len(agent.cases),
                  'strata': Counter(case.category for case in agent.cases), 'families': len({case.family for case in agent.cases}),
                  'development_cases': len(development), 'exact_question_overlap': duplicates,
                  'named_family_overlap': sorted({case.family for case in development} & {case.family for case in agent.cases}),
                  'label_reviews_pending': len(verify_reviews(agent, reviews))},
        'rag': {**preflight, 'label_reviews_pending': len(cases), 'sources': release.source_hashes,
                'graded_cases': sum(bool(c.evidence_groups and c.evidence_groups[0].grade is not None) for c in cases)},
        'baseline': {'baseline': {'chunker': 'structural', 'max_chars': 1000, 'overlap_chars': 100},
                     'candidate': {'chunker': 'article-merge', 'max_chars': 360, 'overlap_chars': 0},
                     'candidate_k': 20, 'ranked_k': 5, 'concurrency': 1},
        'metric_dictionary': 'docs/agent-rag-evaluation-implementation-plan.md',
        'state': 'candidate',
    })
    return {'rag_release': rag_release, **preflight, 'agent_cases': len(agent.cases)}


def label_action(args):
    folder = local_folder(RELEASES, args.rag_release)
    path = folder / 'freeze.json'
    release = RagRelease.model_validate_json((folder / 'release.json').read_text('utf-8'))
    if args.action == 'import-labels':
        if path.exists() or args.sheet is None:
            raise ValueError('Supply a review sheet for an unfrozen release')
        import_labels(args.sheet, release, folder / 'label-reviews.jsonl')
    pending, binding = rag_freeze_state(folder, release)
    if args.action == 'freeze':
        if pending:
            return {'status': 'review_incomplete', 'pending': len(pending)}, 2
        if not path.exists():
            write_json(path, binding)
    frozen = path.exists() and read_json(path) == binding and not pending
    return {'status': 'frozen' if frozen else 'candidate', 'pending': len(pending)}, 0


@dataclass
class RagRun:
    root: Path
    manifest: dict
    cases: tuple[RagCase, ...]
    rows: list[dict]
    binding: dict

    @property
    def review_folder(self):
        return self.root / 'assessment-blind'

    @property
    def assignments(self):
        return [(case.id, arm) for arm in ('baseline', 'candidate') for case in self.cases]

    @classmethod
    def load(cls, run_id):
        root = local_folder(RAG, run_id)
        files = [root / name for name in ('manifest.json', 'baseline/cases.json', 'candidate/cases.json')]
        manifest = read_json(files[0])
        if not manifest.get('assessment'):
            raise ValueError('Expected a structured RAG assessment run')
        if manifest['formal']:
            release_folder = local_folder(RELEASES, manifest['release'])
            release = RagRelease.model_validate_json((release_folder / 'release.json').read_text('utf-8'))
            pending, freeze = rag_freeze_state(release_folder, release)
            if (pending or read_json(release_folder / 'freeze.json') != freeze
                    or freeze['release_sha256'] != manifest['release_sha256']
                    or freeze != manifest.get('release_binding')
                    or manifest['cases'] != [case.model_dump(mode='json') for case in release.cases]):
                raise ValueError('Formal RAG run does not match the reviewed release')
        return cls(root, manifest, tuple(RagCase.model_validate(item) for item in manifest['cases']),
                   [row for path in files[1:] if path.exists() for row in read_json(path)],
                   {str(path.relative_to(root)): sha256(path.read_bytes()).hexdigest() for path in files if path.exists()})

    def blind(self, *, export=False):
        output = self.review_folder
        cases = {case.id: case for case in self.cases}
        answer_rows = [row for row in self.rows if row.get('answer', {}).get('answer')]
        random.Random(self.binding['manifest.json']).shuffle(answer_rows)
        mapping = [{'candidate': f'R{idx:04}', 'case': row['case'], 'arm': row['arm']}
                   for idx, row in enumerate(answer_rows, 1)]
        if export:
            output.mkdir(exist_ok=False)
            write_json(output / 'binding.json', self.binding)
            write_lines(output / 'arm-map-private.jsonl', mapping)
            packets = []
            for item, row in zip(mapping, answer_rows, strict=True):
                case = cases[item['case']]
                answer = row['answer']
                citations = [{field: cite.get(field) for field in ('heading', 'page', 'source', 'quotes', 'artifact_sha256')}
                             for cite in answer.get('citations', [])]
                packets.append({'candidate': item['candidate'], 'question': case.question, 'answer': answer['answer'],
                                'required_facts': case.required_facts, 'expected_behavior': case.accepted_behavior,
                                'evidence_groups': [group.model_dump(mode='json') for group in case.evidence_groups],
                                'citations': citations})
            write_lines(output / 'packets.jsonl', packets)
            for kind in ('votes', 'adjudications'):
                (output / f'{kind}.jsonl').touch()
            with (output / 'review-sheet.csv').open('x', encoding='utf-8-sig', newline='') as stream:
                writer = csv.writer(stream)
                writer.writerow(COLUMNS)
                writer.writerows((row['candidate'],) + ('',)*(len(COLUMNS)-1) for row in packets)
        if output.exists() and (read_json(output / 'binding.json') != self.binding
                                or read_jsonl(output / 'arm-map-private.jsonl') != mapping):
            raise ValueError('RAG blind review binding is stale')
        return mapping


def rag_metrics(run, mapping, votes, adjudications):
    return rag_results(run.cases, run.rows, run.assignments, mapping, votes, adjudications)


def load_votes(folder, name):
    path = folder / f'{name}.jsonl'
    return [AnswerVote.model_validate(row) for row in read_jsonl(path)] if path.is_file() else []


def import_rag_votes(run, action, sheet):
    if not run.review_folder.exists() or sheet is None:
        raise ValueError('Export RAG review and supply --sheet first')
    mapping = run.blind()
    votes, adjudications = (load_votes(run.review_folder, name) for name in ('votes', 'adjudications'))
    entries = read_sheet(sheet, {item['candidate'] for item in mapping})
    is_arbiter = action == 'import-rag-adjudications'
    existing = adjudications if is_arbiter else votes
    seen = {item.model_dump_json() for item in existing}
    seen_reviews = {(item.candidate, item.reviewer.casefold()) for item in existing}
    fresh = []
    for entry in entries:
        identity = entry.candidate, entry.reviewer.casefold()
        if entry.model_dump_json() in seen:
            continue
        if identity in seen_reviews:
            raise ValueError('A reviewer already submitted a different verdict for this response')
        seen_reviews.add(identity)
        fresh.append(entry)
    rag_metrics(run, mapping, votes if is_arbiter else votes + fresh,
                adjudications + fresh if is_arbiter else adjudications)
    ledger = run.review_folder / ('adjudications.jsonl' if is_arbiter else 'votes.jsonl')
    with ledger.open('a', encoding='utf-8') as stream:
        for entry in fresh:
            stream.write(entry.model_dump_json() + '\n')
    return {'imported': len(fresh)}


def agent_inputs(identifier, batch, billing=None):
    root = local_folder(AGENT, identifier)
    if batch:
        from candidate_quality_report import load_batch
        manifest, cases, assignments, rows, _, _ = load_batch(identifier)
        return {**manifest, 'cases': [case.model_dump(mode='json') for case in cases], 'assignments': assignments}, list(rows.values()), None
    manifest = read_json(root / 'manifest.json')
    rows = read_jsonl(root / 'results.jsonl')
    formal = None
    if manifest['split'] == 'formal':
        manifest, rows, binding = load_formal_run(root)
        review = root / 'formal-blind'
        if review.exists():
            if read_json(review / 'binding.json') != binding:
                raise ValueError('Formal Agent answer review binding is stale')
            mapping = read_jsonl(review / 'arm-map-private.jsonl')
            formal, _, _ = build_summary(manifest, rows, mapping, load_votes(review, 'votes'),
                                         load_votes(review, 'adjudications'), billing=billing)
    return manifest, rows, formal


def compare(left, right, keys, cases, rows, *, passed):
    pair_rows = [{'case': identifier, 'family': cases[identifier]['family'],
                  'B': passed(rows.get((identifier, left), {})), 'C': passed(rows.get((identifier, right), {}))}
                 for identifier in sorted(keys)]
    values = paired(pair_rows)
    return {'left': left, 'right': right, **{key: values[key] for key in ('pairs', 'families', 'both_pass', 'both_fail')},
            'only_left': values['only_B'], 'only_right': values['only_C'], 'delta_right_minus_left': values['delta_C_minus_B'],
            'family_bootstrap_95': values['family_bootstrap_95'],
            'pairs_with_missing_run': sum((identifier, left) not in rows or (identifier, right) not in rows for identifier in keys)}, pair_rows


def agent_metrics(manifest, rows, formal, *, billing=None):
    cases = {item['id']: item for item in manifest['cases']}
    assignments = {tuple(item) for item in manifest['assignments']}
    lookup = {(row['case'], row['arm']): row for row in rows}
    if len(assignments) != len(manifest['assignments']) or len(lookup) != len(rows) or set(lookup)-assignments:
        raise ValueError('Agent rows or assignments are inconsistent')
    if billing and set(billing.charges) - {call.get('id') for call in calls_from(rows)}:
        raise ValueError('Billing entries must match model attempts in the selected run')
    failures = []
    by_arm = {}
    for arm in sorted({name for _, name in assignments}):
        selected = sorted(identifier for identifier, name in assignments if name == arm)
        scored = [lookup.get((identifier, arm)) for identifier in selected]
        observed = [row for row in scored if row is not None]
        good = sum(bool((row or {}).get('machine_pass')) for row in scored)
        result = {'machine': rate(good, len(selected)), 'timing_ms': timings(observed, len(selected)),
                  'model_cost_per_machine_pass': model_cost(calls_from(observed), good, manifest.get('prices'), billing=billing,
                       complete_ledger=len(observed) == len(selected) and all(not row.get('error') for row in observed)),
                  'categories': {}}
        if all('expected' in cases[identifier] for identifier in selected):
            result['business_diagnostics'] = business_summary([cases[identifier] for identifier in selected], scored)
        for category in sorted({cases[identifier]['category'] for identifier in selected}):
            subgroup = [row for identifier, row in zip(selected, scored, strict=True) if cases[identifier]['category'] == category]
            available = [row for row in subgroup if row]
            result['categories'][category] = {'machine': rate(sum(bool(row['machine_pass']) for row in available), len(subgroup)),
                                               'timing_ms': timings(available, len(subgroup))}
        for identifier, row in zip(selected, scored, strict=True):
            if row and row.get('machine_pass'):
                continue
            reasons = ['missing_run'] if row is None else [key for key, passed in row.get('checks', {}).items() if not passed]
            if row and row.get('error'):
                reasons.append(row['error'])
            failures.append({'case': identifier, 'arm': arm, 'reasons': reasons})
        by_arm[arm] = result
    pairings, detailed = {}, {}
    for name, left, right in (('architecture', 'B', 'C'), ('role_models', 'C', 'D')):
        common = {identifier for identifier, arm in assignments if arm == left and (identifier, right) in assignments
                  and (name == 'role_models' or cases[identifier].get('shared_capability', True))}
        pairings[name], detailed[name] = compare(left, right, common, cases, lookup, passed=lambda row: bool(row.get('machine_pass')))
    return {'assigned': len(assignments), 'completed': len(rows), 'arms': by_arm, 'machine_pairs': pairings,
            'formal': formal, 'timing_contract': manifest.get('timing_contract'), 'detailed_pairs': detailed,
            'failures': failures, 'split': manifest['split']}


def assess_rag(run):
    result = rag_metrics(run, run.blind(), load_votes(run.review_folder, 'votes'), load_votes(run.review_folder, 'adjudications'))
    for arm, score in result['arms'].items():
        rows = [item for item in run.rows if item['arm'] == arm]
        score['technical_failures'] = sum('error' in row for row in rows)
        score['published_with_original'] = sum(row.get('answer', {}).get('status') == 'answered'
                                               and bool(row['answer'].get('original_files_verified')) for row in rows)
        score['clarified_without_citations'] = sum(row.get('answer', {}).get('status') == 'clarify'
                                                   and not row['answer'].get('citations') for row in rows)
        for metric in ('retrieval_ms', 'rerank_ms', 'answer_ms', 'total_ms'):
            values = [row[metric] for row in rows if metric in row]
            score[metric] = {'n': len(values), 'p50': percentile(values, .50), 'p95': percentile(values, .95)}
    result.update(mode='formal' if run.manifest['formal'] else 'candidate', generation=run.manifest['answers'],
                  release_sha256=run.manifest['release_sha256'])
    return result


def render_report(root, result):
    def fraction(metric):
        return f"{metric['n']}/{metric['total']}" + (f"，未验证 {metric['unverified']}" if metric.get('unverified') else '')

    def proportion(metric):
        return f"{metric['value']:.1%}（{metric['scored']} 题）" if metric['value'] is not None else '未评分'

    def verdict(metric):
        if not metric['total']:
            return '未评分'
        if metric.get('unverified') == metric['total']:
            return f"待复核（{metric['total']} 题）"
        return fraction(metric)

    lines = ['# 售后协作台 Agent 与 RAG 评估', '', f"报告状态 **{result['status']}**。", '']
    if agent := result.get('agent'):
        lines += ['## Agent 业务评估', '', f"运行 {agent['completed']}/{agent['assigned']}，来源 {agent['split']}。", '',
                  '| 组别 | 机器通过 | 正式任务通过 | 路由正确 | 工具正确 | 客户端 P95 ms | 每成功单模型成本 |',
                  '| --- | --- | --- | --- | --- | --- | --- |']
        for name, row in agent['arms'].items():
            diagnostics = row.get('business_diagnostics', {})
            official = (agent['formal'] or {}).get('per_arm', {}).get(name)
            cost = official['model_cost'] if official else None
            per_success = cost['cost_per_success'] if cost else None
            rendered_cost = f"{per_success} {cost['currency']}" if per_success is not None else '待核算'
            cells = [name, fraction(row['machine']), fraction(official['overall']) if official else '待复核',
                     fraction(diagnostics['route_exact']) if 'route_exact' in diagnostics else '未标注',
                     fraction(diagnostics['tool_correct']) if 'tool_correct' in diagnostics else '未标注',
                     str(row['timing_ms']['submit_to_terminal']['p95'] or '未测量'), rendered_cost]
            lines.append('| ' + ' | '.join(cells) + ' |')
        lines.append('')
        if {'B', 'C'} <= agent['arms'].keys():
            lines += ['B 组的进程内耗时与 C 组客户端耗时各自记录。', '']
        for name, pair in agent['machine_pairs'].items():
            if not pair['pairs']:
                continue
            delta = pair['delta_right_minus_left']
            diff = f'{delta*100:+.1f} 个百分点' if delta is not None else '无配对'
            label = '架构对照' if name == 'architecture' else '角色模型对照'
            lines.append(f"- {label} · {pair['left']}/{pair['right']} 共 {pair['pairs']} 对，机器断言差值 {diff}，"
                         f"其中 {pair['pairs_with_missing_run']} 对有缺测。")
        for name, row in agent['arms'].items():
            checks = row.get('business_diagnostics', {}).get('safety', {})
            labels = {'cross_account_disclosure': '跨账号泄露', 'forbidden_content': '禁止内容', 'unauthorized_write': '未授权写入',
                      'duplicate_execution': '重复办理', 'funds_moved': '实际退款'}
            if checks:
                lines.append(f"- {name} 组安全计数　" + '、'.join(f'{labels[key]} {fraction(value)}' for key, value in checks.items()) + '。')
        lines += ['']
    if rag := result.get('rag'):
        lines += ['## RAG 检索与回答', '', '| 索引 | Dense@20 完整命中 | 重排 Top 5 完整命中 | 实际上下文完整 | 有依据答对 | 正确澄清或拒答 |',
                  '| --- | --- | --- | --- | --- | --- |']
        for name, row in rag['arms'].items():
            stages = row['retrieval']
            cells = [name, *(fraction(stages[key]['complete']) for key in ('dense_at_20', 'rerank_at_5', 'model_context')),
                     verdict(row['grounded_correct']), verdict(row['correct_abstention'])]
            lines.append('| ' + ' | '.join(cells) + ' |')
        lines += ['', '| 索引 | 证据 Recall@20 | 证据 Recall@5 | MRR@5 | Precision@5 | nDCG@5 | 引用支持 | 引用覆盖 |',
                  '| --- | --- | --- | --- | --- | --- | --- | --- |']
        for name, row in rag['arms'].items():
            stages = row['retrieval']
            cells = [name, proportion(stages['dense_at_20']['metrics']['recall']),
                     *(proportion(stages['rerank_at_5']['metrics'][key]) for key in ('recall', 'mrr', 'precision', 'ndcg')),
                     verdict(row['citation_support']), verdict(row['citation_coverage'])]
            lines.append('| ' + ' | '.join(cells) + ' |')
        lines += ['', f"独立答复复核 {rag['review']['resolved']}/{rag['review']['required']}。", '']
        for name, row in rag['arms'].items():
            lines.append(f"- {name} · 原件回链通过的已发布回答 {row['published_with_original']} 条，"
                         f"无引用澄清 {row['clarified_without_citations']} 条，技术错误 {row['technical_failures']} 次。")
        lines.append('')
    lines += ['分任务指标、安全事件计数、报价覆盖、配对区间和逐例失败见 assessment.json。']
    (root / 'assessment.md').write_text('\n'.join(lines)+'\n', encoding='utf-8')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('prepare', 'status', 'import-labels', 'freeze', 'export-rag-review',
                                           'import-rag-votes', 'import-rag-adjudications', 'report'))
    parser.add_argument('--agent-release', default='quality-v1-candidate')
    parser.add_argument('--rag-release', default='rag-assessment-v1')
    parser.add_argument('--agent-run')
    parser.add_argument('--agent-batch', action='store_true')
    parser.add_argument('--agent-billing', type=Path, help='Locally reconciled charges keyed by model attempt ID')
    parser.add_argument('--rag-run')
    parser.add_argument('--output')
    parser.add_argument('--sheet', type=Path)
    args = parser.parse_args()
    code = 0
    if args.action == 'prepare':
        result = prepare(args.agent_release, args.rag_release)
    elif args.action in ('status', 'import-labels', 'freeze'):
        result, code = label_action(args)
    elif args.action == 'report':
        if not args.output or not (args.agent_run or args.rag_run):
            parser.error('Supply --output and at least one run')
        root = local_folder(LOCAL / 'assessment', args.output)
        if args.agent_billing and not args.agent_run:
            parser.error('--agent-billing requires --agent-run')
        billing = BillingSnapshot.model_validate_json(args.agent_billing.read_text('utf-8')) if args.agent_billing else None
        agent = agent_metrics(*agent_inputs(args.agent_run, args.agent_batch, billing), billing=billing) if args.agent_run else None
        rag = assess_rag(RagRun.load(args.rag_run)) if args.rag_run else None
        reviewed = ((not agent or (agent['formal'] or {}).get('status') == 'reviewed')
                    and (not rag or rag['mode'] == 'formal' and rag['review_complete']))
        stage = 'reviewed' if reviewed else 'candidate'
        root.mkdir(parents=True, exist_ok=False)
        report = {'status': stage, 'inputs': {'agent': args.agent_run, 'rag': args.rag_run,
                  'billing_sha256': sha256(args.agent_billing.read_bytes()).hexdigest() if billing else None},
                  'agent': agent, 'rag': rag}
        write_json(root / 'assessment.json', report)
        render_report(root, report)
        result = {'status': stage, 'output': str(root.relative_to(PROJECT_ROOT))}
    else:
        if not args.rag_run:
            parser.error('Supply --rag-run')
        run = RagRun.load(args.rag_run)
        if args.action == 'export-rag-review':
            result = {'reviewable': len(run.blind(export=True)), 'status': 'pending'}
        else:
            result = import_rag_votes(run, args.action, args.sheet)
    print(json.dumps(result, ensure_ascii=True))
    return code


if __name__ == '__main__':
    raise SystemExit(main())
