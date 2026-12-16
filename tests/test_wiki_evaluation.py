"""Independent LLM Wiki seed evaluation manifest, quotes and offline A/B/C diagnostic."""
from __future__ import annotations

import copy
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from smart_cs.evaluation.wiki import CORPUS, ROOT, evaluate, validate


class WikiEvaluationTests(unittest.TestCase):
    def test_frozen_seed_manifest_quotes_and_three_topics_validate(self):
        report = validate(ROOT, CORPUS)
        self.assertTrue(report['passed'])
        self.assertEqual(report['release_id'], 'evaluation-wiki-v1')
        self.assertEqual(report['topics'], 3)
        self.assertEqual(report['cases'], 6)
        self.assertFalse(report['human_reviewed'])
        self.assertFalse(report['gold_standard'])
        manifest = json.loads((ROOT / 'manifest.json').read_text(encoding='utf-8'))
        self.assertEqual(set(manifest['files']), {'topics.json', 'cases.jsonl', 'README.md'})
        self.assertTrue(all(len(entry['sha256']) == 64 for entry in manifest['files'].values()))

    def test_offline_abc_diagnostic_is_deterministic_with_denominators_and_no_model_calls(self):
        first = evaluate(ROOT, CORPUS, top_k=10)
        second = evaluate(ROOT, CORPUS, top_k=10)
        self.assertEqual(first['metrics'], second['metrics'])
        self.assertTrue(first['passed'])
        self.assertEqual(first['kind'], 'wiki_offline_lexical_seed_diagnostic')
        self.assertFalse(first['human_reviewed'])
        self.assertFalse(first['gold_standard'])
        self.assertTrue(first['offline_lexical_only'])
        self.assertFalse(first['real_vector_retrieval'])
        self.assertEqual(first['chat_model_calls'], 0)
        self.assertEqual(first['denominators'], {'cases': 6, 'answerable_cases': 4, 'refusal_cases': 2,
                                                 'evidence_groups': 8})
        self.assertEqual(set(first['metrics']), {'A_baseline_lexical', 'B_alias_expansion', 'C_wiki_mapped_evidence'})
        for name, metric in first['metrics'].items():
            self.assertEqual(metric['answerable_cases'], 4)
            self.assertEqual(metric['evidence_groups'], 8)
            self.assertIsNotNone(metric['evidence_group_recall_at_k'])
            self.assertIsNotNone(metric['case_complete_rate_at_3'])
            self.assertGreaterEqual(metric['forbidden_source_citations'], 0)
        self.assertTrue(any(case['answerable'] is False and case['expected_refusal']
                            for case in first['cases']))
        # The diagnostic must not mutate frozen files.
        self.assertTrue(validate(ROOT, CORPUS)['passed'])

    def test_changed_manifest_or_quote_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / 'wiki-eval'
            shutil.copytree(ROOT, root)
            manifest = json.loads((root / 'manifest.json').read_text(encoding='utf-8'))
            manifest['files']['topics.json']['records'] = 99
            (root / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False) + '\n', encoding='utf-8')
            with self.assertRaises(ValueError):
                validate(root, CORPUS)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / 'wiki-eval'
            shutil.copytree(ROOT, root)
            cases = [json.loads(line) for line in (root / 'cases.jsonl').read_text(encoding='utf-8').splitlines() if line]
            falsified = copy.deepcopy(cases)
            falsified[0]['evidence_groups'][0]['alternatives'][0]['quote'] = '这句话不在任何公开原件中'
            data = ''.join(json.dumps(item, ensure_ascii=False, sort_keys=True) + '\n' for item in falsified).encode('utf-8')
            (root / 'cases.jsonl').write_bytes(data)
            manifest = json.loads((root / 'manifest.json').read_text(encoding='utf-8'))
            import hashlib
            manifest['files']['cases.jsonl']['sha256'] = hashlib.sha256(data).hexdigest()
            (root / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False) + '\n', encoding='utf-8')
            with self.assertRaises(ValueError):
                validate(root, CORPUS)
