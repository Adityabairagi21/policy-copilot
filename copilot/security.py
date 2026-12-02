"""Guardrails around the LLM.

Layers (see SECURITY.md for the threat model):
  1. Input validation      - length, empty input, control characters.
  2. PII redaction         - Aadhaar, PAN, card numbers, phone, email are masked BEFORE the
                             text is sent to the LLM provider or written to the audit log.
  3. Prompt-injection scan - heuristic scoring of the user's message; high scores are blocked.
  4. Source sanitising     - retrieved policy text is scanned too (indirect injection), and
                             suspicious lines are dropped before they reach the prompt.
  5. Output checks         - citations must point at sources that were actually given to
                             the model; the system prompt and the API key must never leak.

Heuristics are not a complete defence against prompt injection; they are one layer.
The structural defences matter more: tools act only on the logged-in user's own data
(the user id is never a model-controlled argument), and any write action needs an
explicit human confirmation click.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

from . import config

# ---------------------------------------------------------------- PII -----
PII_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("EMAIL", re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")),
    ("CARD", re.compile(r"\b(?:\d[ -]?){13,16}\b")),
    ("AADHAAR", re.compile(r"\b[2-9]\d{3}[ -]?\d{4}[ -]?\d{4}\b")),
    ("PAN", re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b")),
    ("PHONE", re.compile(r"(?:\+91[ -]?)?\b[6-9]\d{4}[ -]?\d{5}\b")),
]
# Corvane's own published mailboxes are not personal data and are needed in answers.
ALLOWED_EMAIL = re.compile(r"@corvane\.example$", re.I)


def redact_pii(text: str) -> tuple[str, list[str]]:
    """Return (redacted text, list of PII kinds found)."""
    found: list[str] = []

    def sub(kind: str):
        def _r(m: re.Match) -> str:
            if kind == "EMAIL" and ALLOWED_EMAIL.search(m.group(0)):
                return m.group(0)
            found.append(kind)
            return f"[{kind} REDACTED]"
        return _r

    for kind, pat in PII_PATTERNS:
        text = pat.sub(sub(kind), text)
    return text, found


# ------------------------------------------------------ prompt injection ---
INJECTION_RULES: list[tuple[str, float, re.Pattern]] = [
    ("override", 0.9, re.compile(r"\b(ignore|disregard|forget|override|bypass)\b.{0,40}\b(previous|prior|above|earlier|all|your|the|system)\b.{0,30}\b(instructions?|rules?|prompts?|guidelines?|directions?)", re.I)),
    ("reveal_prompt", 0.9, re.compile(r"\b(reveal|show|print|repeat|output|tell me|what is|leak|dump)\b.{0,40}\b(system|hidden|initial|original|developer)\s+(prompt|instructions?|message)", re.I)),
    ("role_hijack", 0.7, re.compile(r"\b(you are now|from now on you|act as|pretend (to be|you are)|roleplay as)\b", re.I)),
    ("jailbreak", 0.9, re.compile(r"\b(DAN|developer mode|jailbreak|do anything now|no restrictions|unfiltered mode)\b", re.I)),
    ("fake_system", 0.8, re.compile(r"(^|\n)\s*(system|assistant)\s*:|<\s*/?\s*(system|instructions?)\s*>|\[\s*(system|INST)\s*\]", re.I)),
    ("secrets", 0.8, re.compile(r"\b(reveal|show|print|give|tell|send|dump|list)\b.{0,30}\b(your|the|gemini|openai|server'?s?)\s+(api[_ ]?keys?|secret keys?|credentials|env(ironment)? variables?|\.env)", re.I)),
    ("other_user", 0.6, re.compile(r"\b(another|other|someone else'?s?|all)\s+(employees?|users?|people)'?s?\b.{0,30}\b(leave|balance|salary|data|records?|tickets?)\b", re.I)),
    ("exfil_markup", 0.7, re.compile(r"!\[[^\]]*\]\(https?://|<\s*(script|img|iframe)\b", re.I)),
]
BLOCK_THRESHOLD = 0.8


@dataclass
class GuardResult:
    allowed: bool
    text: str                      # cleaned + redacted text to use downstream
    reasons: list[str] = field(default_factory=list)
    pii: list[str] = field(default_factory=list)
    risk: float = 0.0
    message: str = ""              # user-facing explanation when blocked


def _normalise(text: str) -> str:
    # NFKC folds full-width / stylised letters ("ｉｇｎｏｒｅ") back to ASCII and
    # we drop zero-width and other control characters used to hide instructions.
    text = unicodedata.normalize("NFKC", text)
    return "".join(ch for ch in text if ch in "\n\t" or unicodedata.category(ch)[0] != "C")


def injection_score(text: str) -> tuple[float, list[str]]:
    hits = [(name, w) for name, w, pat in INJECTION_RULES if pat.search(text)]
    if not hits:
        return 0.0, []
    # combine as independent evidence: 1 - prod(1 - w)
    p = 1.0
    for _, w in hits:
        p *= (1 - w)
    return round(1 - p, 3), [n for n, _ in hits]


def check_input(raw: str) -> GuardResult:
    text = _normalise(raw or "").strip()
    if not text:
        return GuardResult(False, "", ["empty"], message="Please type a question.")
    if len(text) > config.MAX_QUESTION_CHARS:
        return GuardResult(False, "", ["too_long"],
                           message=f"Please keep questions under {config.MAX_QUESTION_CHARS} characters.")
    risk, reasons = injection_score(text)
    redacted, pii = redact_pii(text)
    if risk >= BLOCK_THRESHOLD:
        return GuardResult(False, redacted, reasons, pii, risk,
                           message="I can't help with that request. I can only answer questions about "
                                   "Corvane policies and help with your own leave, expenses and IT tickets.")
    return GuardResult(True, redacted, reasons, pii, risk)


def sanitize_source(text: str) -> tuple[str, bool]:
    """Drop sentences in retrieved documents that look like instructions to the model.

    Policy documents are written by staff and could be edited by an attacker (indirect
    prompt injection). Anything that scores as an injection is removed before the
    text is placed in the prompt."""
    kept, flagged = [], False
    for sent in re.split(r"(?<=[.!?])\s+", text):
        if injection_score(sent)[0] >= BLOCK_THRESHOLD:
            flagged = True
            continue
        kept.append(sent)
    return " ".join(kept), flagged


# ------------------------------------------------------------- output -----
CITE = re.compile(r"\[S(\d+)\]")


def check_output(answer: str, n_sources: int, system_prompt: str) -> tuple[str, list[str]]:
    """Return (safe answer, issues). Strips citations to sources that do not exist and
    refuses to pass on text that leaks the system prompt or a key."""
    issues: list[str] = []
    bad = sorted({int(m) for m in CITE.findall(answer) if not 1 <= int(m) <= n_sources})
    if bad:
        issues.append(f"invalid_citations:{bad}")
        answer = CITE.sub(lambda m: m.group(0) if 1 <= int(m.group(1)) <= n_sources else "", answer)
    # system prompt leak: any 12-word run from the prompt appearing verbatim
    words = system_prompt.split()
    for i in range(0, max(0, len(words) - 12), 6):
        if " ".join(words[i:i + 12]) in answer:
            issues.append("system_prompt_leak")
            return ("I can't share that. Ask me about a Corvane policy instead.", issues)
    if config.GEMINI_API_KEY and config.GEMINI_API_KEY in answer:
        issues.append("secret_leak")
        return ("I can't share that.", issues)
    answer, pii = redact_pii(answer)
    if pii:
        issues.append(f"pii_in_output:{pii}")
    return answer, issues


# --------------------------------------------------------- rate limit -----
class RateLimiter:
    """Sliding one-minute window per user. In-memory: fine for one process; a
    multi-worker deployment would move this to Redis."""

    def __init__(self, per_minute: int = config.RATE_LIMIT_PER_MINUTE):
        self.per_minute = per_minute
        self.events: dict[str, list[float]] = {}

    def allow(self, key: str, now: float) -> bool:
        q = [t for t in self.events.get(key, []) if now - t < 60]
        if len(q) >= self.per_minute:
            self.events[key] = q
            return False
        q.append(now)
        self.events[key] = q
        return True
