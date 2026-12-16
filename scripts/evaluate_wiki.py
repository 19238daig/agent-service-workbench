"""Offline LLM Wiki seed evaluation (A lexical baseline / B alias expansion / C wiki evidence).

This script never calls a chat model or the vector database. It validates the
independent frozen manifest/quotes and compares deterministic lexical
candidates. Results are only a small pilot decision aid, not production metrics.
"""
import argparse
import json
from pathlib import Path

from smart_cs.evaluation.wiki import ROOT, CORPUS, evaluate
from smart_cs.settings import PROJECT_ROOT


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', default='.local/wiki/evaluation.json')
    parser.add_argument('--top-k', type=int, default=10)
    args = parser.parse_args()
    if not 3 <= args.top_k <= 50:
        parser.error('--top-k must be between 3 and 50')
    output = (PROJECT_ROOT / args.output).resolve()
    if not output.is_relative_to((PROJECT_ROOT / '.local/wiki').resolve()):
        parser.error('Choose an output path beneath .local/wiki/')
    if output.exists():
        parser.error('Choose a NEW report path so previous reports stay auditable')
    try:
        report = evaluate(ROOT, CORPUS, top_k=args.top_k)
    except Exception as error:
        print(json.dumps({'passed': False, 'error_type': type(error).__name__}, ensure_ascii=False))
        return 1
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    summary = {
        'passed': report['passed'],
        'kind': report['kind'],
        'human_reviewed': report['human_reviewed'],
        'gold_standard': report['gold_standard'],
        'denominators': report['denominators'],
        'metrics': {name: {key: value for key, value in metric.items()
                           if key in {'answerable_cases', 'evidence_group_recall_at_k',
                                      'evidence_group_recall_at_3', 'case_complete_rate_at_k',
                                      'forbidden_source_citations'}}
                    for name, metric in report['metrics'].items()},
        'output': str(output.relative_to(PROJECT_ROOT).as_posix()),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
