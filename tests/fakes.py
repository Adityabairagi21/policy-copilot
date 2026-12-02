"""Test double for the LLM. Used ONLY by unit tests to drive the agent's control flow
deterministically. Answer quality is measured against the real model in eval/."""
from __future__ import annotations

from copilot.llm import FunctionCall, LLMTurn, LLMUnavailable


class ScriptedLLM:
    """Plays back a list of turns. A turn is either a string (final text) or a list of
    (tool_name, args) tuples (function calls). Records everything it was sent."""

    name = "scripted-test-double"

    def __init__(self, turns: list, fail: bool = False):
        self.turns = turns  # shared on purpose: the web tests build one double per request
        self.fail = fail
        self.calls: list[dict] = []

    def generate(self, system, messages, tools):
        self.calls.append({"system": system, "messages": [dict(m) for m in messages], "tools": tools})
        if self.fail:
            raise LLMUnavailable("simulated outage")
        turn = self.turns.pop(0) if self.turns else "I couldn't find this in Corvane's policies."
        if isinstance(turn, str):
            return LLMTurn(text=turn)
        return LLMTurn(calls=[FunctionCall(n, a) for n, a in turn])

    @property
    def last_user_text(self) -> str:
        return [m for m in self.calls[-1]["messages"] if m["role"] == "user"][-1]["text"]
