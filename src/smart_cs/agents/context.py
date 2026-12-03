"""Shared context and execution-path helpers for graph nodes."""
from typing import Any

from langchain_core.messages import BaseMessage, HumanMessage

HISTORY_BUDGET_BYTES = 4096
CONTEXT_BUDGET_BYTES = 32768
OUTPUT_RESERVE_BYTES = 4096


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
