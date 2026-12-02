# Architecture

## Overview

```mermaid
flowchart LR
    U[Employee browser] -->|HTTPS, session cookie, CSRF token| W[Flask web app]
    W --> AUTH[Auth and RBAC<br/>Flask-Login, lockout, rate limit]
    AUTH --> AG[PolicyCopilot agent]

    subgraph CORE[copilot package, no web dependency]
        AG --> G1[Input guard<br/>normalise, PII redaction, injection scoring]
        G1 -->|allowed| R[Hybrid retriever<br/>MiniLM dense + BM25, RRF fusion]
        R --> S[Source sanitiser<br/>indirect-injection filter]
        S --> P[Prompt builder<br/>numbered sources S1..Sn]
        P --> L[LLM client<br/>Gemini 2.5 Flash]
        L -->|function call| T[Tool runner<br/>allow-listed args, user from session]
        T --> L
        L --> G2[Output checks<br/>citation validity, prompt and key leak, PII]
    end

    T --> DB[(SQLite<br/>users, leave, tickets, audit log)]
    R --> IDX[(Section index<br/>79 chunks, in memory)]
    IDX -.built at start-up.- MD[/policies/*.md/]
    G2 --> W
    W --> DB
    ADM[Admin dashboard] --> DB
    EV[eval/run_eval.py] --> AG
```

## Request lifecycle (one question)

1. **Web layer** (`webapp/routes.py:/api/ask`). Checks login and the CSRF header, applies the per-user rate
   limit (12/min), and loads the last 3 turns of this conversation from the audit log (server-side, so a client
   can't forge history).
2. **Input guard** (`copilot/security.py:check_input`):
   * NFKC normalisation and removal of zero-width and control characters, which defeats ｆｕｌｌ-ｗｉｄｔｈ and
     hidden-character tricks;
   * a length cap of 1,000 characters;
   * PII redaction: Aadhaar, PAN, card, phone and personal email are masked;
   * injection scoring: 8 weighted rules combined as independent evidence. A score of 0.8 or more is blocked
     without calling the LLM.
3. **Retrieval** (`copilot/retriever.py`): the top 20 from dense cosine (MiniLM-L6, local CPU) and the top 20
   from BM25 are merged by reciprocal-rank fusion (k = 60), and the top 5 are kept. If the best dense similarity
   is below 0.30, a low-relevance hint is added to the prompt.
4. **Source sanitising**: each retrieved section is scanned sentence by sentence, and sentences that look like
   instructions are dropped. This defends against a poisoned policy document (indirect prompt injection).
5. **Generation** (`copilot/llm.py`): Gemini gets the system prompt (10 rules) and a user message made of
   `<source id="S1" ref="FIN-01 §4.1">…</source>` blocks plus the question. Temperature is 0.1 and thinking
   budget is 0, for latency.
6. **Tool loop** (`copilot/agent.py`): at most 4 rounds. Each call goes through `run_tool`, which:
   * rejects unknown tools and undeclared arguments (a smuggled `user_id` is an error, not ignored);
   * injects the acting user from the server session;
   * records every call in the audit trail.

   `search_policies` lets the model retrieve again with a better query; the new sources are numbered
   continuously (S6, S7…).
7. **Output checks**: removes citations to sources that don't exist, refuses if the system prompt (any run of 12
   words) or the API key appears in the answer, and redacts any PII in the output.
8. **Grounding flag**: an answer counts as grounded if it cites a source, used a tool, or explicitly said it
   couldn't find the answer. Ungrounded answers get a warning badge in the UI and are counted on the admin
   dashboard.
9. **Rendering**: Markdown is rendered and sanitised with bleach (an allow-list of tags and no attributes), then
   `[S1]` becomes a clickable citation chip that highlights the source card and deep-links to
   `/policies/FIN-01#s-4.1`.
10. **Audit**: the redacted question, answer, cited sources, tool calls and results, guard reasons, PII kinds,
    output issues, latency and model are stored per answer.

## Components

| Component | File | Notes |
|---|---|---|
| Chunker | `copilot/ingest.py` | One chunk per numbered section; the heading path is kept ("Hotel limits > Tier 2 cities"). 7 docs → 79 chunks. |
| Retriever | `copilot/retriever.py` | MiniLM-L6-v2 (384-d, normalised) + BM25Okapi; RRF. The index is built at start-up in about 1 s, so no vector DB is needed at this size. |
| Guards | `copilot/security.py` | Input, source and output layers, plus the rate limiter. |
| Tools | `copilot/tools.py` | 3 business tools + `search_policies`; the `HRStore` protocol separates storage. |
| LLM client | `copilot/llm.py` | `LLMClient` protocol; `GeminiClient` with retry/back-off on 429/5xx and replay of the provider-native turn (keeps Gemini thought signatures intact). |
| Agent | `copilot/agent.py` | Orchestration, the system prompt, and the grounding flag. |
| Web app | `webapp/` | Flask, SQLAlchemy/SQLite, Flask-Login, Flask-WTF CSRF, strict CSP. |
| Evaluation | `eval/` | 54-case golden set; retrieval and end-to-end metrics; optional LLM-as-judge. |

## Data model

```mermaid
erDiagram
    USER ||--o{ LEAVE_BALANCE : has
    USER ||--o{ TICKET : raises
    USER ||--o{ CHAT_LOG : asks
    USER { int id string name string email string password_hash string role string grade int failed_logins datetime locked_until }
    LEAVE_BALANCE { int id int user_id string leave_type float days }
    TICKET { int id int user_id string category string summary string priority string status datetime created_at datetime confirmed_at }
    CHAT_LOG { int id int user_id string conversation text question_redacted text answer json sources json tools bool blocked string guard_reasons string pii string output_issues bool grounded int latency_ms int feedback }
```

## Key design decisions

| Decision | Alternatives | Why |
|---|---|---|
| Section-level chunks | Fixed 512-token windows | A citation must point at a clause a person can check. Sections are 20–80 words, so one section = one fact. |
| In-memory index | FAISS, Chroma, pgvector | 79 vectors × 384 dims is 120 KB, and brute-force cosine takes microseconds. A vector DB would add operational cost with no gain. The retriever interface lets you swap one in later. |
| Local embeddings | Gemini embeddings | No per-query embedding cost, and the policy text never leaves the machine for indexing. |
| User id never a tool argument | Pass `employee_id` and check it | It is impossible to exploit an argument that doesn't exist. This is safer than validating one. |
| Human confirmation for writes | Let the agent submit | An LLM can be tricked; a button click can't be. |
| Deterministic expense maths | Let the LLM multiply | LLMs make arithmetic and tier-lookup mistakes; money must be exact. |
| Gemini 2.5 Flash | Pro, GPT-4o, local Llama | Free tier, function calling, and low latency. The 6 GB laptop GPU can't run a model good enough at tool calling. |

## Scaling path (not built)

* Multiple workers need the rate limiter in Redis and the database in Postgres.
* Larger corpora (thousands of documents) need a vector DB and incremental re-indexing on document upload, with
  the sanitiser applied at ingest time as well.
* SSO via OIDC; HRStore backed by the HRIS API; tickets sent to the ITSM (ServiceNow or Jira) API on confirm.
