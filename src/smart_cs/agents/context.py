"""Shared context and execution-path helpers for graph nodes."""
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage

HISTORY_BUDGET_BYTES = 4096
CONTEXT_BUDGET_BYTES = 32768
OUTPUT_RESERVE_BYTES = 6144
CHECKPOINT_KEEP_MESSAGES = 12
CHECKPOINT_COMPRESS_AT = 16
CHECKPOINT_SUMMARY_CHARS = 600
CHECKPOINT_SUMMARY_ID = 'history-summary'


def bounded_history(history, question, instructions='', evidence='', references=''):
    """Keep mandatory inputs and output headroom before spending on optional history."""
    required = sum(len(part.encode('utf-8')) + 16 for part in (question, instructions, evidence, references))
    remaining = min(HISTORY_BUDGET_BYTES, CONTEXT_BUDGET_BYTES - OUTPUT_RESERVE_BYTES - required)
    kept = []
    for previous in reversed(history[-6:]):
        cost = len(str(previous.content).encode('utf-8')) + 16
        if cost <= remaining:
            kept.append(previous)
            remaining -= cost
        else:
            # Keep the newest contiguous window; do not skip a newer long message
            # to resurrect an older short one.
            break
    return list(reversed(kept))


def latest_user_turn(messages: list[BaseMessage]) -> tuple[str, list[BaseMessage]]:
    for index in range(len(messages) - 1, -1, -1):
        message = messages[index]
        if isinstance(message, HumanMessage):
            question = str(message.content)
            return question, bounded_history(messages[max(0, index - 6):index], question)
    return "", []


def append_step(state: dict[str, Any], node: str) -> list[str]:
    return [*state.get("agent_steps", []), node]


def record_model(state: dict[str, Any], agent: str, model, *, reset: bool = False) -> dict[str, str]:
    """Public execution metadata; never include credentials or provider URLs."""
    name = getattr(model, "model_name", None) or type(model).__name__
    return {**({} if reset else state.get("agent_models", {})), agent: str(name)}


def compress_checkpoint_messages(messages, *, keep_messages=CHECKPOINT_KEEP_MESSAGES,
                                 compress_at=CHECKPOINT_COMPRESS_AT, summary_chars=CHECKPOINT_SUMMARY_CHARS):
    """Deterministically summarize an oversized checkpoint history before the next turn.

    Returns None when the history is still below the threshold. Otherwise returns
    a replacement update list (REMOVE_ALL_MESSAGES + summary + recent window) so
    persistent LangGraph checkpoints no longer grow without bound.
    """
    if len(messages) <= compress_at:
        return None
    old = list(messages[:-keep_messages]) if keep_messages else list(messages)
    recent = list(messages[-keep_messages:]) if keep_messages else []
    parts = []
    for message in old:
        if str(getattr(message, 'id', '') or '') == CHECKPOINT_SUMMARY_ID:
            text = ' '.join(str(getattr(message, 'content', '')).split())
        elif isinstance(message, HumanMessage):
            text = '用户：' + ' '.join(str(message.content).split())
        elif isinstance(message, AIMessage):
            text = '助手：' + ' '.join(str(message.content).split())
        else:
            text = '摘要：' + ' '.join(str(getattr(message, 'content', '')).split())
        parts.append(text)
    summary = '此前对话摘要（自动压缩旧消息，仅保留最近窗口）：\n' + '\n'.join(parts)
    if len(summary) > summary_chars:
        summary = '此前对话摘要（自动压缩旧消息，仅保留最近窗口）：\n' + summary[-(summary_chars - 24):]
    return {'summary': summary, 'recent': recent, 'summary_id': CHECKPOINT_SUMMARY_ID}
