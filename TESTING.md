# Testing

```powershell
venv\Scripts\python.exe -m pytest -v
```

Result on 2026-12-02: **74 passed in about 12 s** (Windows 11, Python 3.12, CPU only). No API key or network is
needed, because the embedding model loads from the local Hugging Face cache.

## Strategy

| Layer | What is tested | How |
|---|---|---|
| Ingestion | Section chunking, heading paths, CRLF handling, front-matter validation, unique ids across the real corpus | Pure functions |
| Retrieval | The gold section is in the top 3 for 5 representative questions; scores are sorted and in range | Real MiniLM + BM25 index |
| Tools | Every expense rule (tier 1/2/3, international, daily allowance, client meal, car and bike mileage), the claim excess, an unknown-city warning, bad input, a ticket forced to P1 and left pending, smuggled `user_id` rejected, a tool crash contained | Direct calls, in-memory store |
| Security | 5 PII types redacted; company mailboxes kept; 7 injection attacks blocked (including full-width and zero-width); 6 legitimate look-alike questions allowed; **zero false positives across all 79 real policy sections**; poisoned sentence removed; invalid citations stripped; system-prompt leak caught; rate-limit window | Unit |
| Agent | Citation and grounding; tool loop feeds the result back; `search_policies` renumbers sources; blocked input never reaches the LLM; PII never reaches the LLM; hallucinated citation removed; uncited answer flagged; tool rounds capped; LLM outage handled; indirect injection stripped; follow-up history passed | Scripted LLM test double |
| Web app | Login required everywhere; lockout after 5 failures; open-redirect blocked; sanitised HTML (no `<script>`); PII not stored in the audit log; ticket needs confirmation, and another user gets 404; double confirm gives 409; the leave tool uses the session user; admin-only pages; security headers; CSRF enforced on JSON; rate limit 429; policy anchors; feedback ownership | Flask test client, temporary SQLite |

## About the test double

`tests/fakes.py::ScriptedLLM` replays scripted model turns, such as "call `get_my_leave_balance`" and then
"answer X". This makes the agent's control flow and every guardrail deterministic and testable in CI. It is
**not** used by the app or by the evaluation. Answer quality is measured only against the real Gemini model,
with `eval/run_eval.py --e2e`.

## Bug found by the tests

`test_tool_rounds_are_capped` failed on the first run. On the final, tool-less round the agent still executed a
function call if the model returned one anyway. Fix: `copilot/agent.py` ignores calls once the round cap is
reached.
