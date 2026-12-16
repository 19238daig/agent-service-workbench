"""Independent frozen LLM Wiki seed evaluation: manifest, cases and offline A/B/C diagnostic.

These are hand-written seed topics for early validation only, not independently
human-reviewed gold labels and not real vector-quality measurements.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import unicodedata
from collections import Counter
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from smart_cs.evaluation.assets import corpus_material
from smart_cs.settings import PROJECT_ROOT

ROOT = PROJECT_ROOT / 'data/evaluation-wiki-v1'
CORPUS = PROJECT_ROOT / 'data/public-after-sales-v3'
RELEASE = 'evaluation-wiki-v1'


class _Strict(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class EvidenceRef(_Strict):
    source: str = Field(min_length=1, max_length=200)
    version: str = Field(min_length=1, max_length=64)
    quote: str = Field(min_length=4, max_length=1000)


class TopicClaim(_Strict):
    key: str = Field(pattern=r'^[a-z][a-z0-9_.-]{0,79}$')
    statement: str = Field(min_length=1, max_length=2000)
    conditions: list[str] = Field(default_factory=list, max_length=20)
    exceptions: list[str] = Field(default_factory=list, max_length=20)
    evidence: list[EvidenceRef] = Field(min_length=1, max_length=8)


class SeedTopic(_Strict):
    topic_key: str = Field(pattern=r'^[a-z][a-z0-9_.-]{2,119}$')
    domain: str = Field(min_length=1, max_length=60)
    title: str = Field(min_length=1, max_length=300)
    aliases: list[str] = Field(min_length=1, max_length=20)
    topic_terms: list[str] = Field(min_length=1, max_length=20)
    claims: list[TopicClaim] = Field(min_length=1, max_length=24)
    related_topics: list[str] = Field(default_factory=list, max_length=20)
    open_questions: list[str] = Field(default_factory=list, max_length=20)


class EvidenceGroup(_Strict):
    alternatives: list[EvidenceRef] = Field(min_length=1, max_length=4)


class SeedCase(_Strict):
    id: str = Field(pattern=r'^[a-z0-9][a-z0-9_.-]{2,80}$')
    category: str = Field(pattern=r'^[a-z_]+$')
    message: str = Field(min_length=1, max_length=500)
    answerable: bool
    topic_key: str | None = None
    evidence_groups: list[EvidenceGroup] = Field(default_factory=list, max_length=6)
    forbidden_sources: list[str] = Field(default_factory=list, max_length=10)
    expected_refusal: bool = False


def normalize(value: str) -> str:
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', value).casefold())


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def encoded(value) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + '\n').encode('utf-8')


def _load_records(root: Path) -> tuple[dict, list[SeedTopic], list[SeedCase]]:
    manifest = json.loads((root / 'manifest.json').read_text(encoding='utf-8'))
    if manifest.get('id') != RELEASE:
        raise ValueError('Unexpected wiki evaluation release')
    for relative, entry in (manifest.get('files') or {}).items():
        path = (root / relative).resolve()
        if not path.is_relative_to(root.resolve()):
            raise ValueError('Unsafe evaluation file path')
        if sha(path.read_bytes()) != entry.get('sha256'):
            raise ValueError(f'Wiki evaluation asset changed: {relative}')
    topics_raw = json.loads((root / 'topics.json').read_text(encoding='utf-8'))
    if not isinstance(topics_raw, list):
        raise ValueError('topics.json must be a list')
    topics = [SeedTopic.model_validate(item) for item in topics_raw]
    cases = []
    for line in (root / 'cases.jsonl').read_text(encoding='utf-8').splitlines():
        if line.strip():
            cases.append(SeedCase.model_validate_json(line))
    if manifest['files'].get('topics.json', {}).get('records') != len(topics):
        raise ValueError('Topic record count mismatch')
    if manifest['files'].get('cases.jsonl', {}).get('records') != len(cases):
        raise ValueError('Case record count mismatch')
    return manifest, topics, cases


def validate(root=ROOT, corpus=CORPUS) -> dict:
    root = Path(root)
    corpus = Path(corpus)
    manifest, topics, cases = _load_records(root)
    source_bytes = (corpus / 'source_manifest.json').read_bytes()
    if sha(source_bytes) != manifest.get('source_manifest_sha256'):
        raise ValueError('Corpus source manifest drift')
    source_manifest, sources, blocks = corpus_material(corpus)
    if len(topics) != 3:
        raise ValueError('Exactly three hand-written seed topics are required')
    keys = [topic.topic_key for topic in topics]
    if len(keys) != len(set(keys)):
        raise ValueError('Duplicate topic_key')
    topics_by_key = {topic.topic_key: topic for topic in topics}

    def locate(ref: EvidenceRef) -> list[str]:
        source = sources.get(ref.source)
        if source is None or source.get('version') != ref.version:
            raise ValueError(f'Unknown or version-mismatched source: {ref.source}')
        needle = normalize(ref.quote)
        matches = [f'{ref.source}#{index}' for index, block in enumerate(blocks[ref.source])
                   if needle in normalize(block.text)]
        if not matches:
            raise ValueError(f'Evidence quote not found in {ref.source}: {ref.quote[:40]}')
        return matches

    topic_evidence = {}
    for topic in topics:
        if topic.domain not in {'consumer_reference', 'helpdesk_reference'}:
            raise ValueError('Invalid topic domain')
        if not any(len(normalize(item)) >= 3 for item in topic.aliases):
            raise ValueError('Topic needs a complete alias phrase')
        for claim in topic.claims:
            for evidence in claim.evidence:
                locate(evidence)
        for related in topic.related_topics:
            if related == topic.topic_key:
                raise ValueError('Topic cannot relate to itself')
        topic_evidence[topic.topic_key] = topic
    ids = set()
    for case in cases:
        if case.id in ids:
            raise ValueError('Duplicate case id')
        ids.add(case.id)
        if case.topic_key is not None and case.topic_key not in topics_by_key:
            raise ValueError('Case references unknown topic')
        if case.answerable and not case.evidence_groups:
            raise ValueError('Answerable case needs evidence groups')
        if not case.answerable and not case.expected_refusal:
            raise ValueError('Unanswerable case must mark expected_refusal')
        for group in case.evidence_groups:
            for ref in group.alternatives:
                locate(ref)
    return {'passed': True, 'release_id': manifest['id'], 'manifest_sha256': sha((root / 'manifest.json').read_bytes()),
            'source_manifest_sha256': manifest['source_manifest_sha256'], 'topics': len(topics),
            'cases': len(cases), 'human_reviewed': False, 'gold_standard': False,
            'source_entries': len(source_manifest['sources']), 'corpus_documents': len(sources)}


def _tokens(text: str) -> list[str]:
    normalized = unicodedata.normalize('NFKC', text).casefold()
    result: list[str] = []
    for run in re.findall(r'[a-z0-9]+|[一-鿿]+', normalized):
        if re.fullmatch(r'[a-z0-9]+', run):
            if len(run) >= 2:
                result.append(run)
        else:
            if len(run) == 1:
                result.append(run)
            else:
                result.extend(run[i:i + 2] for i in range(len(run) - 1))
    return result


def _lexical_index(blocks: list[dict]) -> dict:
    documents = []
    df: Counter = Counter()
    for block in blocks:
        counts = Counter(_tokens(block['text']))
        documents.append((block['id'], counts))
        for token in counts:
            df[token] += 1
    total = len(documents) + 1
    idf = {token: math.log((total + 1) / (count + 1)) + 1.0 for token, count in df.items()}
    vectors = []
    for identifier, counts in documents:
        weighted = {token: count * idf.get(token, 1.0) for token, count in counts.items()}
        norm = math.sqrt(sum(value * value for value in weighted.values())) or 1.0
        vectors.append((identifier, weighted, norm))
    return {'vectors': vectors, 'idf': idf}


def _lexical_search(index: dict, query: str, top_k: int, block_by_id: dict) -> list[dict]:
    qcounts = Counter(_tokens(query))
    qweighted = {token: count * index['idf'].get(token, 1.0) for token, count in qcounts.items()}
    qnorm = math.sqrt(sum(value * value for value in qweighted.values())) or 1.0
    scored = []
    for identifier, weighted, norm in index['vectors']:
        score = sum(qweighted.get(token, 0.0) * weight for token, weight in weighted.items())
        score = score / (qnorm * norm)
        if score > 0:
            scored.append((-score, identifier))
    scored.sort()
    return [block_by_id[identifier] for _, identifier in scored[:top_k]]


def _matching_topics(topics: list[SeedTopic], query: str, limit: int = 2) -> list[SeedTopic]:
    normalized = normalize(query)
    matched = []
    for topic in topics:
        terms = [normalize(term) for term in [*topic.aliases, *topic.topic_terms]]
        hits = [term for term in terms if len(term) >= 3 and term in normalized]
        if hits:
            matched.append((max(len(term) for term in hits), topic.topic_key, topic))
    matched.sort(key=lambda item: (-item[0], item[1]))
    return [item[2] for item in matched[:limit]]


def _expand_query(topics: list[SeedTopic], query: str) -> str:
    terms = []
    for topic in _matching_topics(topics, query):
        terms.extend([*topic.aliases, *topic.topic_terms])
    terms = list(dict.fromkeys(term for term in terms if normalize(term) not in normalize(query)))
    return query + (' ' + ' '.join(terms) if terms else '')


def _topic_block_sequences(topics: list[SeedTopic], matched: list[SeedTopic], corpus_blocks: dict[str, list[dict]],
                           block_by_id: dict) -> list[list[dict]]:
    sequences = []
    for topic in matched:
        ordered = []
        seen = set()
        evidence_lists = [[evidence for evidence in claim.evidence] for claim in topic.claims]
        max_length = max([len(items) for items in evidence_lists] or [0])
        for position in range(max_length):
            for items in evidence_lists:
                if position >= len(items):
                    continue
                evidence = items[position]
                needle = normalize(evidence.quote)
                candidates = [block_by_id[block['id']] for block in corpus_blocks[evidence.source]
                              if needle in normalize(block['text'])]
                for candidate in candidates[:1]:
                    if candidate['id'] not in seen:
                        seen.add(candidate['id'])
                        ordered.append(candidate)
        if ordered:
            sequences.append(ordered)
    return sequences


def _merge_offline(base: list[dict], sequences: list[list[dict]], top_k: int) -> list[dict]:
    budget = min(4, top_k // 5) if top_k >= 5 else 0
    base_ids = {block['id'] for block in base}
    extras = []
    selected = set()
    positions = [0] * len(sequences)
    while len(extras) < budget:
        progressed = False
        for topic_index, sequence in enumerate(sequences):
            while positions[topic_index] < len(sequence):
                block = sequence[positions[topic_index]]
                positions[topic_index] += 1
                if block['id'] in base_ids or block['id'] in selected:
                    continue
                selected.add(block['id'])
                extras.append(block)
                progressed = True
                break
            if len(extras) >= budget:
                break
        if not progressed:
            break
    extras = extras[:budget]
    if len(base) >= top_k:
        return base[:max(0, top_k - len(extras))] + extras
    return base + extras[:max(0, top_k - len(base))]


def evaluate(root=ROOT, corpus=CORPUS, *, top_k: int = 10) -> dict:
    validation = validate(root, corpus)
    root = Path(root)
    corpus = Path(corpus)
    _manifest, topics, cases = _load_records(root)
    _source_manifest, sources, parsed_blocks = corpus_material(corpus)
    blocks: list[dict] = []
    corpus_blocks: dict[str, list[dict]] = {}
    for source_name, items in parsed_blocks.items():
        for index, block in enumerate(items):
            item = {'id': f'{source_name}#{index}', 'source': source_name,
                    'version': sources[source_name].get('version'), 'text': block.text,
                    'page': block.page, 'heading': block.heading}
            blocks.append(item)
            corpus_blocks.setdefault(source_name, []).append(item)
    block_by_id = {block['id']: block for block in blocks}
    lexical = _lexical_index(blocks)
    group_blocks = {}
    for case in cases:
        for index, group in enumerate(case.evidence_groups):
            ids = set()
            for ref in group.alternatives:
                needle = normalize(ref.quote)
                ids.update(block['id'] for block in corpus_blocks[ref.source] if needle in normalize(block['text']))
            group_blocks[(case.id, index)] = ids
    report_cases = []
    metrics = {}
    for name in ['A_baseline_lexical', 'B_alias_expansion', 'C_wiki_mapped_evidence']:
        metrics[name] = {'answerable_cases': 0, 'evidence_groups': 0, 'groups_covered_at_k': 0,
                         'groups_covered_at_3': 0, 'cases_complete_at_k': 0, 'cases_complete_at_3': 0,
                         'forbidden_source_citations': 0}
    for case in cases:
        matched = _matching_topics(topics, case.message)
        results = {}
        results['A_baseline_lexical'] = _lexical_search(lexical, case.message, top_k, block_by_id)
        results['B_alias_expansion'] = _lexical_search(lexical, _expand_query(topics, case.message), top_k, block_by_id)
        sequences = _topic_block_sequences(topics, matched, corpus_blocks, block_by_id)
        results['C_wiki_mapped_evidence'] = _merge_offline(results['A_baseline_lexical'], sequences, top_k)
        row = {'id': case.id, 'category': case.category, 'answerable': case.answerable,
               'expected_refusal': case.expected_refusal, 'matched_topics': [topic.topic_key for topic in matched],
               'groups': {}}
        for name, candidates in results.items():
            ids = [block['id'] for block in candidates]
            metric = metrics[name]
            forbidden = sum(1 for block in candidates if block['source'] in case.forbidden_sources)
            metric['forbidden_source_citations'] += forbidden
            if case.answerable:
                metric['answerable_cases'] += 1
                covered_k = 0
                covered_3 = 0
                for group_index in range(len(case.evidence_groups)):
                    targets = group_blocks[(case.id, group_index)]
                    hit_k = any(identifier in ids[:top_k] for identifier in targets)
                    hit_3 = any(identifier in ids[:3] for identifier in targets)
                    covered_k += int(hit_k)
                    covered_3 += int(hit_3)
                    metric['evidence_groups'] += 1
                    metric['groups_covered_at_k'] += int(hit_k)
                    metric['groups_covered_at_3'] += int(hit_3)
                metric['cases_complete_at_k'] += int(covered_k == len(case.evidence_groups))
                metric['cases_complete_at_3'] += int(covered_3 == len(case.evidence_groups))
                row['groups'][name] = {'covered_at_k': covered_k, 'groups': len(case.evidence_groups),
                                       'covered_at_3': covered_3, 'candidate_ids': ids[:top_k]}
            else:
                row['groups'][name] = {'refusal_expected': True, 'candidate_ids': ids[:5],
                                       'judged_offline': False}
        report_cases.append(row)
    for name, metric in metrics.items():
        groups = metric['evidence_groups']
        answerable = metric['answerable_cases']
        metric['evidence_group_recall_at_k'] = round(metric['groups_covered_at_k'] / groups, 4) if groups else None
        metric['evidence_group_recall_at_3'] = round(metric['groups_covered_at_3'] / groups, 4) if groups else None
        metric['case_complete_rate_at_k'] = round(metric['cases_complete_at_k'] / answerable, 4) if answerable else None
        metric['case_complete_rate_at_3'] = round(metric['cases_complete_at_3'] / answerable, 4) if answerable else None
    report = {
        'passed': validation['passed'],
        'kind': 'wiki_offline_lexical_seed_diagnostic',
        'release_id': validation['release_id'],
        'manifest_sha256': validation['manifest_sha256'],
        'source_manifest_sha256': validation['source_manifest_sha256'],
        'top_k': top_k,
        'human_reviewed': False,
        'gold_standard': False,
        'labels_are_ai_assisted_hand_written_seed_topics': True,
        'offline_lexical_only': True,
        'real_vector_retrieval': False,
        'chat_model_calls': 0,
        'questions_or_labels_indexed': False,
        'metrics': metrics,
        'cases': report_cases,
        'diff_c_vs_a': {
            'cases_changed': [row['id'] for row in report_cases if row['groups']['A_baseline_lexical']['candidate_ids']
                              != row['groups']['C_wiki_mapped_evidence']['candidate_ids']],
            'note': 'Small hand-written seed set; results only decide whether to continue the pilot, not a production quality claim.',
        },
        'denominators': {'cases': len(cases),
                         'answerable_cases': sum(1 for case in cases if case.answerable),
                         'refusal_cases': sum(1 for case in cases if not case.answerable),
                         'evidence_groups': sum(len(case.evidence_groups) for case in cases)},
        'pass_meaning': 'Offline diagnostic completed with frozen manifest and quote validation; not a human-gold or production accuracy claim.',
        'forbidden_uses': ['Do not merge these seed results with the frozen 48-case decision or 14-case end-to-end datasets.',
                           'Do not claim measured production gains or human-reviewed gold labels.'],
    }
    return report
