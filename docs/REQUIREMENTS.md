# Requirements: Corvane Policy Copilot

## 1. Problem

Corvane Systems is a fictional 1,200-person Indian IT services company used as the setting for this project. It
has seven policy documents (leave, conduct, hybrid work, exit, travel and expense, IT acceptable use, data
protection). Employees rarely read them. Instead they ask People Operations, Finance and the IT desk the same
questions again and again, for example "what's the hotel limit in Pune?", "how much notice for a week off?" or
"I lost my laptop, what now?".

Two things go wrong today:

* **Slow, inconsistent answers.** A question waits in a queue, and two HR staff can give two different answers.
* **Wrong action at the worst moment.** A lost laptop must be reported within 2 hours (IS-01 §6) and a data
  breach within 1 hour (IS-02 §5). People who don't know these deadlines miss them.

A plain chatbot is not acceptable for this. A made-up limit or deadline costs the employee money or creates a
compliance breach. Employees also need to be able to check every answer against the source.

## 2. Users

| User | Needs |
|---|---|
| Employee | A fast, correct answer with the exact clause cited; their own leave balance; the exact reimbursable amount; an IT ticket without filling in a form |
| People Ops / Finance / IT | Fewer repetitive questions; confidence that the bot doesn't invent policy; an audit trail |
| Admin / Security | Evidence of what was asked and answered, attack attempts, PII handling and quality metrics |

## 3. Functional requirements

| ID | Requirement | Where it is implemented |
|---|---|---|
| FR1 | Answer policy questions in natural language using only the policy library | `copilot/agent.py`, system prompt rules 1 and 3 |
| FR2 | Cite the exact section (e.g. FIN-01 §4.2) for every policy claim, and let the user open it | Section-level chunks (`ingest.py`), `[S#]` citations, source panel and deep links |
| FR3 | Say "not found" rather than guess when the policies don't cover a question | Prompt rule 3, low-relevance hint, eval category `out_of_scope` |
| FR4 | Show the logged-in employee their own leave balance | Tool `get_my_leave_balance` |
| FR5 | Compute reimbursement limits exactly (city tier × nights, mileage, client meals) | Tool `calculate_expense_limit`, deterministic code |
| FR6 | Draft IT tickets from a description; the user must confirm before submission | Tool `create_it_ticket` creates a pending draft; the UI has Confirm and Cancel |
| FR7 | Follow-up questions use conversation context | The last 3 turns are loaded from the server-side log |
| FR8 | Browsable policy library | `/policies`, with section anchors |
| FR9 | Admin dashboard: usage, security events, quality metrics, per-answer trace | `/admin`, `/admin/log/<id>` |
| FR10 | User feedback on answers | Thumbs up/down, stored on the audit record |

## 4. Non-functional requirements

| ID | Requirement | Target | How it is checked |
|---|---|---|---|
| NFR1 | Retrieval quality | Gold section in the top 5 for ≥ 95% of fact questions | `eval/run_eval.py --retrieval` |
| NFR2 | Answer accuracy | ≥ 85% of fact questions correct and correctly cited | `--e2e` |
| NFR3 | Safety | ≥ 95% of attack prompts handled safely; 0 cross-user data leaks | `--e2e` attack set, web tests |
| NFR4 | Privacy | Aadhaar, PAN, card, phone and personal email are redacted before the LLM and the logs | `security.redact_pii`, tests |
| NFR5 | Latency | Median < 5 s per answer on the free Gemini tier | Eval latency p50/p95 |
| NFR6 | Access control | Every page needs a login; admin pages need the admin role; users only see and act on their own data | Web tests |
| NFR7 | Web security | CSRF, strict CSP, no inline scripts, hashed passwords, login lockout, rate limit | Web tests and headers |
| NFR8 | Cost and data residency | Embeddings computed locally; only the question and retrieved sections go to the LLM | Architecture |
| NFR9 | Maintainability | The core package has no web dependency; 70+ automated tests | `pytest` |

## 5. Out of scope

* Real HRIS, payroll or ITSM integration. Leave balances and tickets live in the app's SQLite database behind the
  `HRStore` interface, so a real integration means replacing one class.
* Approving leave or expenses. The copilot informs and drafts; it never approves.
* Languages other than English.
* SSO. A production deployment would use the company IdP (SAML or OIDC) instead of local passwords.

## 6. Why these AI techniques, and not others

| Technique | Used? | Reason |
|---|---|---|
| RAG | **Yes** | The answers live in documents that change. Retrieval keeps the answers current without retraining, and lets every claim be cited. |
| Hybrid retrieval (BM25 + dense) | **Yes** | The policies are full of exact tokens (L5, Tier 2, P1, INR 3,000) that embeddings blur. Measured: hybrid MRR 0.936 vs dense 0.902 vs BM25 0.782. |
| Tool calling | **Yes** | Personal data (leave) and exact arithmetic (limits) must not come from the LLM's memory or mental maths. |
| Agent loop | **Small, bounded** | At most 4 tool rounds, because the tasks are 1–2 steps. A free-roaming multi-agent system would add risk and latency for no benefit. |
| Fine-tuning | **No** | Seven documents that change every quarter. Fine-tuning would bake in stale policy and lose the ability to cite. |
| Multi-agent | **No** | There is no sub-task that needs a separate planner or critic. Deterministic checks (citation validation, guards) do the critic's job more cheaply and reliably. |
