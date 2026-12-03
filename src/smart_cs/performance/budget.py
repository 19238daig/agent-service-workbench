"""Estimate provider input and serialize spend for a durable chat turn."""
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import tempfile

from sqlalchemy import func, select, update

from smart_cs.db.models import ChatTurn, ModelBudgetAttempt, utcnow
from smart_cs.schemas.errors import ApplicationError


VOCABULARY_HASHES = {
    'cl100k_base': '223921b76ee99bde995b7ff738513eef100fb51d18c93597a113bcffe865b2a7',
    'o200k_base': '446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d',
}


@lru_cache(maxsize=4)
def cached_tokenizer(encoding):
    """Only load verified local vocabularies. Requests must not fetch tokenizer files."""
    import tiktoken
    from tiktoken.registry import ENCODINGS

    if encoding in ENCODINGS:
        return ENCODINGS[encoding]
    expected = VOCABULARY_HASHES.get(encoding)
    cache = os.getenv('TIKTOKEN_CACHE_DIR', os.getenv('DATA_GYM_CACHE_DIR', str(Path(tempfile.gettempdir()) / 'data-gym-cache')))
    if not cache or not expected:
        return None
    url = f'https://openaipublic.blob.core.windows.net/encodings/{encoding}.tiktoken'
    path = Path(cache) / hashlib.sha1(url.encode()).hexdigest()
    try:
        if hashlib.sha256(path.read_bytes()).hexdigest() == expected:
            return tiktoken.get_encoding(encoding)
    except OSError:
        pass
    return None


def estimate_input(model, messages, options):
    from langchain_openai import ChatOpenAI

    if isinstance(model, ChatOpenAI):
        payload = model._get_request_payload(messages, **options)
        # These values are supplied by the deployment, rather than tokenized as input.
        content = {key: payload[key] for key in ('messages', 'input', 'instructions', 'tools', 'tool_choice',
                   'functions', 'function_call', 'response_format', 'text', 'stop') if key in payload}
    else:
        from langchain_core.messages import BaseMessage, message_to_dict

        def message_json(message):
            return message_to_dict(message) if isinstance(message, BaseMessage) else str(message)

        content = {'messages': messages, 'options': options}
        serialized = json.dumps(content, ensure_ascii=False, default=message_json)
        return len(serialized.encode('utf-8')) + 32, 'utf8_json_envelope'

    serialized = json.dumps(content, ensure_ascii=False, default=str)
    try:
        import tiktoken
        tokenizer = cached_tokenizer(tiktoken.encoding_name_for_model(model.tiktoken_model_name or model.model_name))
        if tokenizer is not None:
            return len(tokenizer.encode_ordinary(serialized)) + 32, 'known_tokenizer_envelope'
    except (KeyError, ImportError, ValueError):
        pass
    return len(serialized.encode('utf-8')) + 32, 'utf8_json_envelope'


async def reserve_attempt(session, control, call):
    estimate = call['budget']
    turn = await session.scalar(select(ChatTurn).where(ChatTurn.id == control.turn_id).with_for_update())
    if turn is None or turn.current_run_id != control.run_id:
        raise ApplicationError('RUN_SUPERSEDED', '运行执行权已变化。', 409)
    attempts, charged, overage = (await session.execute(select(
        func.count(), func.coalesce(func.sum(ModelBudgetAttempt.charged_tokens), 0),
        func.coalesce(func.max(ModelBudgetAttempt.overage_tokens), 0),
    ).where(ModelBudgetAttempt.turn_id == turn.id, ModelBudgetAttempt.state != 'released'))).one()
    if attempts >= estimate['attempt_limit']:
        raise ApplicationError('MODEL_CALL_BUDGET_EXCEEDED', '本轮已达到模型调用预算。', 429)
    reserved = estimate['estimated_input'] + estimate['output_limit']
    if overage or charged + reserved > estimate['token_limit']:
        raise ApplicationError('MODEL_TOKEN_BUDGET_EXCEEDED', '本轮模型额度不足，未发出这次调用。', 429)
    session.add(ModelBudgetAttempt(id=call['id'], turn_id=turn.id, run_id=control.run_id, state='reserved',
        estimate_basis=estimate['basis'], estimated_input=estimate['estimated_input'], output_limit=estimate['output_limit'],
        charged_tokens=reserved))


def settle_attempt(attempt, usage):
    if attempt.state != 'dispatched':
        return
    attempted_tokens = attempt.estimated_input + attempt.output_limit
    attempt.reported_input = usage['input_tokens']
    attempt.reported_output = usage['output_tokens']
    attempt.reported_total = usage['total_tokens']
    if usage['status'] == 'available':
        charged = max(attempt.reported_total, attempt.reported_input + attempt.reported_output)
        attempt.state = 'settled'
    else:
        input_tokens = attempt.reported_input if attempt.reported_input is not None else attempt.estimated_input
        output_tokens = attempt.reported_output if attempt.reported_output is not None else attempt.output_limit
        charged = max(attempted_tokens, attempt.reported_total or 0, input_tokens + output_tokens)
        attempt.state = 'unverified'
    attempt.charged_tokens = charged
    attempt.overage_tokens = max(0, charged - attempted_tokens)
    attempt.updated_at = utcnow()


async def finish_run_attempts(session, run_id):
    await session.execute(update(ModelBudgetAttempt).where(
        ModelBudgetAttempt.run_id == run_id, ModelBudgetAttempt.state == 'reserved',
    ).values(state='released', charged_tokens=0, updated_at=utcnow()))
    await session.execute(update(ModelBudgetAttempt).where(
        ModelBudgetAttempt.run_id == run_id, ModelBudgetAttempt.state == 'dispatched',
    ).values(state='unverified', updated_at=utcnow()))
