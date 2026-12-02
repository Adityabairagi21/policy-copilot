"""LLM client interface + the Gemini implementation.

The agent talks to `LLMClient`, a two-method interface. Production uses GeminiClient.
Unit tests use a scripted test double (tests/fakes.py) so the agent's control flow,
tool routing and guardrails can be tested deterministically; the *quality* of answers
is measured separately against the real model by eval/run_eval.py.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Protocol

from . import config


@dataclass
class FunctionCall:
    name: str
    args: dict


@dataclass
class LLMTurn:
    text: str = ""
    calls: list[FunctionCall] = field(default_factory=list)
    raw: Any = None              # provider-native message, replayed verbatim on the next round
    usage: dict = field(default_factory=dict)


class LLMClient(Protocol):
    name: str

    def generate(self, system: str, messages: list[dict], tools: list[dict] | None) -> LLMTurn: ...


class LLMUnavailable(RuntimeError):
    """Raised when the provider cannot be reached or is not configured."""


class GeminiClient:
    def __init__(self, api_key: str | None = None, model: str | None = None, temperature: float | None = None):
        key = api_key or config.GEMINI_API_KEY
        if not key:
            raise LLMUnavailable("GEMINI_API_KEY is not set. Put it in .env (see README).")
        from google import genai
        from google.genai import types
        self._types = types
        self._client = genai.Client(api_key=key)
        self.model = model or config.GEMINI_MODEL
        self.name = f"gemini:{self.model}"
        self.temperature = config.TEMPERATURE if temperature is None else temperature
        self._thinking_ok = True

    def _contents(self, messages: list[dict]):
        t = self._types
        out = []
        for m in messages:
            if m["role"] == "model" and m.get("raw") is not None:
                out.append(m["raw"])
            elif m["role"] == "tool":
                out.append(t.Content(role="user", parts=[
                    t.Part.from_function_response(name=r["name"], response={"result": r["response"]})
                    for r in m["responses"]]))
            else:
                out.append(t.Content(role="user" if m["role"] == "user" else "model",
                                     parts=[t.Part.from_text(text=m["text"])]))
        return out

    def generate(self, system: str, messages: list[dict], tools: list[dict] | None) -> LLMTurn:
        t = self._types
        kwargs: dict[str, Any] = dict(
            system_instruction=system, temperature=self.temperature,
            automatic_function_calling=t.AutomaticFunctionCallingConfig(disable=True),
        )
        if tools:
            kwargs["tools"] = [t.Tool(function_declarations=[t.FunctionDeclaration(**d) for d in tools])]
        if self._thinking_ok:
            kwargs["thinking_config"] = t.ThinkingConfig(thinking_budget=0)  # lower latency; flash allows 0

        last_err: Exception | None = None
        for attempt in range(3):
            try:
                resp = self._client.models.generate_content(
                    model=self.model, contents=self._contents(messages),
                    config=t.GenerateContentConfig(**kwargs))
                break
            except Exception as e:  # noqa: BLE001 - provider SDK raises many types
                msg = str(e)
                if "thinking" in msg.lower() and self._thinking_ok:
                    self._thinking_ok = False
                    kwargs.pop("thinking_config", None)
                    continue
                last_err = e
                if any(code in msg for code in ("429", "500", "503", "UNAVAILABLE", "RESOURCE_EXHAUSTED")):
                    time.sleep(2 * (attempt + 1) ** 2)
                    continue
                raise LLMUnavailable(f"Gemini error: {msg[:300]}") from e
        else:
            raise LLMUnavailable(f"Gemini error after retries: {str(last_err)[:300]}")

        cand = resp.candidates[0] if resp.candidates else None
        if cand is None or cand.content is None:
            reason = getattr(resp, "prompt_feedback", None)
            return LLMTurn(text="", usage={"blocked": str(reason)})
        calls = [FunctionCall(p.function_call.name, dict(p.function_call.args or {}))
                 for p in (cand.content.parts or []) if getattr(p, "function_call", None)]
        text = "".join(p.text for p in (cand.content.parts or [])
                       if getattr(p, "text", None) and not getattr(p, "thought", False))
        um = getattr(resp, "usage_metadata", None)
        usage = {"prompt_tokens": getattr(um, "prompt_token_count", None),
                 "output_tokens": getattr(um, "candidates_token_count", None)} if um else {}
        return LLMTurn(text=text.strip(), calls=calls, raw=cand.content, usage=usage)
