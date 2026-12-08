"""Fetch, verify and evaluate external research data entirely offline after download."""

import argparse
from collections import Counter
import csv
from hashlib import file_digest, sha256
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

import httpx

from smart_cs.settings import PROJECT_ROOT


ROOT = PROJECT_ROOT / '.local' / 'real-data-v1'
MANIFEST = PROJECT_ROOT / 'data' / 'offline-csds-uci-v1' / 'manifest.json'
KNOWLEDGE = PROJECT_ROOT / 'data' / 'public-after-sales-v3'
EVIDENCE_FIELDS = ('QueSummUttIDs', 'AnsSummShortUttIDs', 'AnsSummLongUttIDs')
CHINESE_SPACING = re.compile(r'(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])')


def checked_file(root, asset):
    path = root / asset['file']
    if not path.is_file():
        raise ValueError(f"Missing {path.name}. Run the download command first.")
    if path.stat().st_size != asset['bytes']:
        raise ValueError(f'Unexpected size for {path.name}')
    with path.open('rb') as stream:
        if file_digest(stream, 'sha256').hexdigest() != asset['sha256']:
            raise ValueError(f'Unexpected SHA-256 for {path.name}')
    return path


def download_file(root, asset, *, trust_env=True):
    path = root / asset['file']
    if path.exists():
        return checked_file(root, asset)
    root.mkdir(parents=True, exist_ok=True)
    digest = sha256()
    size = 0
    with NamedTemporaryFile(dir=root, suffix='.part', delete=False) as target:
        temp = Path(target.name)
    try:
        with httpx.stream('GET', asset['url'], follow_redirects=True, timeout=90, trust_env=trust_env) as response, temp.open('wb') as target:
            response.raise_for_status()
            for chunk in response.iter_bytes(1024 * 1024):
                size += len(chunk)
                if size > asset['bytes']:
                    raise ValueError(f'Download exceeds expected size for {path.name}')
                digest.update(chunk)
                target.write(chunk)
        if size != asset['bytes'] or digest.hexdigest() != asset['sha256']:
            raise ValueError(f'Download does not match the recorded version of {path.name}')
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)
    return path


def csds_rows(path, asset):
    with path.open(encoding='utf-8') as source:
        rows = json.load(source)
    if not isinstance(rows, list) or len(rows) != asset['records']:
        raise ValueError(f'Unexpected dialogue count in {path.name}')
    return rows


def audit_csds(root, files):
    prior_sessions = set()
    result = {}
    for split, asset in files.items():
        rows = csds_rows(checked_file(root, asset), asset)
        sessions = {row['Session_id'] for row in rows}
        if len(sessions) != len(rows) or sessions & prior_sessions:
            raise ValueError(f'Duplicate or overlapping CSDS sessions in {split}')
        prior_sessions.update(sessions)
        turns = questions = 0
        topics = Counter()
        for row in rows:
            turn_ids = {turn['turn'] for turn in row['Dialogue']}
            if len(turn_ids) != len(row['Dialogue']):
                raise ValueError(f'Duplicate CSDS turn IDs in {split}')
            turns += len(turn_ids)
            for qa in row['QA']:
                if any(not set(qa[field]) <= turn_ids for field in EVIDENCE_FIELDS):
                    raise ValueError(f'Unbound CSDS evidence IDs in {split}')
                questions += bool(qa['QueSumm'].strip() and qa['QueSummUttIDs'])
                if qa['intent']:
                    topics[qa['intent']] += 1
        result[split] = {'sessions': len(rows), 'turns': turns, 'human_question_summaries': questions,
                         'upstream_topic_labels': len(topics)}
    return result


def audit_retail(path, asset):
    invoices = set()
    line_items = cancellations = without_customer = 0
    with path.open(encoding='utf-8-sig', newline='') as source:
        for row in csv.DictReader(source):
            invoice = row['InvoiceNo']
            invoices.add(invoice)
            line_items += 1
            cancellations += invoice.upper().startswith('C')
            without_customer += not row['CustomerID'].strip()
    if line_items != asset['records']:
        raise ValueError('Unexpected UCI Online Retail line count')
    return {'line_items': line_items, 'invoice_ids': len(invoices), 'cancellation_lines': cancellations,
            'cancellation_invoice_ids': sum(x.upper().startswith('C') for x in invoices),
            'lines_without_customer_id': without_customer, 'currency': 'GBP'}


def evaluate_csds(rows):
    """Rank source turns for each human-written question summary using project BM25."""
    from smart_cs.retrieval.lexical import LexicalSnapshot

    cases = found = total_evidence = found_evidence = 0
    for row in rows:
        if not row['Dialogue']:
            continue
        snapshot = LexicalSnapshot([
            {'id': turn['turn'], 'content': CHINESE_SPACING.sub('', turn['utterance']), 'metadata': {}}
            for turn in row['Dialogue']
        ])
        for qa in row['QA']:
            expected = set(qa['QueSummUttIDs'])
            query = CHINESE_SPACING.sub('', qa['QueSumm']).strip()
            if not expected or not query:
                continue
            actual = {result['id'] for result in snapshot.search(query, limit=5)}
            matching = len(actual & expected)
            cases += 1
            found += bool(matching)
            total_evidence += len(expected)
            found_evidence += matching
    if not cases:
        raise ValueError('No evaluable CSDS questions')
    return {'sessions': len(rows), 'questions': cases, 'questions_with_evidence_at_5': found,
            'evidence_turns_at_5': found_evidence, 'total_labeled_evidence_turns': total_evidence,
            'hit_at_5': round(found / cases, 4), 'micro_recall_at_5': round(found_evidence / total_evidence, 4)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['download', 'download-knowledge', 'audit', 'evaluate-csds'])
    parser.add_argument('--split', choices=['validation', 'test'], default='test')
    args = parser.parse_args()
    if args.action == 'download-knowledge':
        source_manifest = json.loads((KNOWLEDGE / 'source_manifest.json').read_bytes())
        for asset in source_manifest['sources']:
            print(download_file(KNOWLEDGE / 'sources', asset, trust_env=False).name, flush=True)
        return
    manifest = json.loads(MANIFEST.read_bytes())
    files = manifest['csds']['files']
    retail = manifest['online_retail']
    raw = ROOT / 'raw'
    if args.action == 'download':
        for asset in [*files.values(), retail]:
            print(download_file(raw, asset).name, flush=True)
        return
    if args.action == 'audit':
        report = {'release': manifest['id'], 'csds': audit_csds(raw, files),
                  'online_retail': audit_retail(checked_file(raw, retail), retail)}
        name = 'audit.json'
    else:
        asset = files[args.split]
        rows = csds_rows(checked_file(raw, asset), asset)
        report = {'release': manifest['id'], 'split': args.split, **evaluate_csds(rows)}
        name = f'csds-{args.split}-bm25.json'
    encoded = json.dumps(report, ensure_ascii=False, indent=2) + '\n'
    (ROOT / name).write_text(encoded, encoding='utf-8')
    print(encoded, end='')


if __name__ == '__main__':
    main()
