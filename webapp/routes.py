from __future__ import annotations

import json
import re
import time
import uuid
from datetime import datetime, timedelta
from functools import wraps
from pathlib import Path

import bleach
import markdown as md
from flask import (Blueprint, abort, current_app, jsonify, redirect, render_template, request,
                   url_for)
from flask_login import current_user, login_required, login_user, logout_user
from markupsafe import Markup

from copilot import config, default_retriever
from copilot.agent import PolicyCopilot
from copilot.ingest import parse_front_matter
from copilot.llm import GeminiClient, LLMUnavailable
from copilot.tools import ToolContext

from .extensions import db, limiter
from .models import ChatLog, SQLStore, Ticket, User, now

bp = Blueprint("main", __name__)
ROOT = Path(__file__).resolve().parent.parent
ALLOWED_TAGS = ["p", "ul", "ol", "li", "strong", "em", "code", "br", "h3", "h4", "table", "thead", "tbody", "tr", "th", "td"]
_bot: PolicyCopilot | None = None


def get_bot() -> PolicyCopilot:
    global _bot
    factory = current_app.config.get("LLM_FACTORY")
    if factory is not None:                       # tests
        return PolicyCopilot(default_retriever(), factory())
    if _bot is None:
        _bot = PolicyCopilot(default_retriever(), GeminiClient())
    return _bot


def admin_required(f):
    @wraps(f)
    @login_required
    def wrapper(*a, **kw):
        if not current_user.is_admin:
            abort(403)
        return f(*a, **kw)
    return wrapper


def render_answer(text: str) -> Markup:
    html = bleach.clean(md.markdown(text, extensions=["tables"]), tags=ALLOWED_TAGS, attributes={}, strip=True)
    html = re.sub(r"\[S(\d+)\]", r'<button type="button" class="cite" data-n="\1">\1</button>', html)
    return Markup(html)


# ------------------------------------------------------------------ auth --
@bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("main.chat"))
    error = None
    if request.method == "POST":
        email = (request.form.get("email") or "").strip().lower()
        pw = request.form.get("password") or ""
        u = User.query.filter_by(email=email).first()
        if u and u.locked_until and u.locked_until > now():
            error = "Too many failed attempts. Try again in 15 minutes."
        elif u and u.check_password(pw):
            u.failed_logins, u.locked_until = 0, None
            db.session.commit()
            login_user(u)
            nxt = request.args.get("next", "")
            return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else url_for("main.chat"))
        else:
            if u:
                u.failed_logins = (u.failed_logins or 0) + 1
                if u.failed_logins >= 5:
                    u.locked_until = now() + timedelta(minutes=15)
                    u.failed_logins = 0
                db.session.commit()
            error = error or "Email or password is incorrect."
    return render_template("login.html", error=error)


@bp.post("/logout")
@login_required
def logout():
    logout_user()
    return redirect(url_for("main.login"))


# ------------------------------------------------------------------ chat --
SUGGESTIONS = [
    "How many annual leave days do I have left?",
    "What is the hotel limit per night in Pune?",
    "I lost my laptop on the train. What do I do?",
    "Can I accept a ₹2,000 gift from a vendor?",
    "Can I work from Dubai for two weeks?",
    "I stayed 3 nights in Jaipur and paid ₹15,000. Is it all covered?",
]


@bp.get("/")
@login_required
def chat():
    return render_template("chat.html", suggestions=SUGGESTIONS, conversation=uuid.uuid4().hex)


@bp.post("/api/ask")
@login_required
def ask():
    if not limiter.allow(f"u{current_user.id}", time.time()):
        return jsonify(error="You're sending questions too quickly. Wait a minute and try again."), 429
    data = request.get_json(silent=True) or {}
    question = str(data.get("question", ""))[:4000]
    conv = re.sub(r"[^a-f0-9]", "", str(data.get("conversation", "")))[:32] or uuid.uuid4().hex

    # follow-up context: this user's last 3 turns in this conversation, from the server-side log
    prev = (ChatLog.query.filter_by(user_id=current_user.id, conversation=conv, blocked=False)
            .order_by(ChatLog.id.desc()).limit(3).all())
    history = []
    for log in reversed(prev):
        history += [{"role": "user", "text": log.question}, {"role": "model", "text": log.answer}]

    ctx = ToolContext(user_id=current_user.id, user_name=current_user.name, grade=current_user.grade, store=SQLStore())
    try:
        bot = get_bot()
    except LLMUnavailable as e:
        return jsonify(error=f"The assistant isn't configured: {e}"), 503
    res = bot.ask(question, ctx, history)

    from copilot.security import redact_pii
    log = ChatLog(user_id=current_user.id, conversation=conv,
                  question=redact_pii(question[:config.MAX_QUESTION_CHARS])[0], answer=res.answer,
                  sources_json=json.dumps([s.to_dict() for s in res.cited_sources]),
                  tools_json=json.dumps(res.tool_calls, default=str), blocked=res.blocked,
                  guard_reasons=",".join(res.guard_reasons), pii=",".join(res.pii_redacted),
                  output_issues=",".join(res.output_issues), grounded=res.grounded,
                  low_relevance=res.low_relevance, error=res.error[:300], latency_ms=res.latency_ms, model=res.model)
    db.session.add(log)
    db.session.commit()

    tickets = [t["result"]["ticket"] for t in res.tool_calls
               if t["tool"] == "create_it_ticket" and isinstance(t.get("result"), dict) and "ticket" in t["result"]]
    return jsonify(
        id=log.id, conversation=conv, html=str(render_answer(res.answer)),
        sources=[s.to_dict() for s in res.cited_sources],
        tools=[{"tool": t["tool"], "args": t["args"]} for t in res.tool_calls],
        tickets=tickets, blocked=res.blocked, pii=res.pii_redacted, grounded=res.grounded,
        latency_ms=res.latency_ms, error=bool(res.error))


@bp.post("/api/feedback/<int:log_id>")
@login_required
def feedback(log_id):
    log = db.session.get(ChatLog, log_id)
    if not log or log.user_id != current_user.id:
        abort(404)
    v = (request.get_json(silent=True) or {}).get("value")
    if v not in (1, -1):
        abort(400)
    log.feedback = v
    db.session.commit()
    return jsonify(ok=True)


# --------------------------------------------------------------- tickets --
def _own_ticket(tid: int) -> Ticket:
    t = db.session.get(Ticket, tid)
    if not t or t.user_id != current_user.id:   # 404 rather than 403: don't reveal other users' ticket ids
        abort(404)
    return t


@bp.post("/api/tickets/<int:tid>/confirm")
@login_required
def confirm_ticket(tid):
    t = _own_ticket(tid)
    if t.status != "pending":
        return jsonify(error="This ticket is no longer pending."), 409
    t.status, t.confirmed_at = "open", now()
    db.session.commit()
    return jsonify(ticket=t.to_dict())


@bp.post("/api/tickets/<int:tid>/cancel")
@login_required
def cancel_ticket(tid):
    t = _own_ticket(tid)
    if t.status != "pending":
        return jsonify(error="This ticket is no longer pending."), 409
    t.status = "cancelled"
    db.session.commit()
    return jsonify(ticket=t.to_dict())


@bp.get("/tickets")
@login_required
def tickets():
    rows = Ticket.query.filter_by(user_id=current_user.id).order_by(Ticket.id.desc()).all()
    return render_template("tickets.html", tickets=rows)


# -------------------------------------------------------------- policies --
def _policy_files():
    docs = []
    for f in sorted(config.POLICY_DIR.glob("*.md")):
        meta, body = parse_front_matter(f.read_text(encoding="utf-8").replace("\r\n", "\n"))
        docs.append((meta, body))
    return docs


@bp.get("/policies")
@login_required
def policies():
    return render_template("policies.html", docs=[m for m, _ in _policy_files()])


@bp.get("/policies/<doc_id>")
@login_required
def policy_doc(doc_id):
    for meta, body in _policy_files():
        if meta["doc_id"] == doc_id:
            # give every numbered heading an anchor so citations can deep-link (#s-4.2)
            html = md.markdown(body)
            html = bleach.clean(html, tags=ALLOWED_TAGS + ["h1", "h2"], strip=True)
            html = re.sub(r"<h([1-4])>(\d+(?:\.\d+)*)\.?\s",
                          lambda m: f'<h{m.group(1)} id="s-{m.group(2)}">{m.group(2)} ', html)
            return render_template("policy_doc.html", meta=meta, html=Markup(html))
    abort(404)


# ----------------------------------------------------------------- admin --
@bp.get("/admin")
@admin_required
def admin():
    logs = ChatLog.query
    total = logs.count()
    since = now() - timedelta(days=7)
    stats = {
        "questions": total,
        "week": logs.filter(ChatLog.created_at >= since).count(),
        "blocked": logs.filter_by(blocked=True).count(),
        "pii": logs.filter(ChatLog.pii != "").count(),
        "ungrounded": logs.filter_by(grounded=False, blocked=False).count(),
        "errors": logs.filter(ChatLog.error != "").count(),
        "thumbs_up": logs.filter_by(feedback=1).count(),
        "thumbs_down": logs.filter_by(feedback=-1).count(),
        "tickets": Ticket.query.filter_by(status="open").count(),
    }
    lat = [l.latency_ms for l in logs.filter_by(blocked=False).filter(ChatLog.error == "").all()]
    stats["p50"] = sorted(lat)[len(lat) // 2] if lat else None
    recent = ChatLog.query.order_by(ChatLog.id.desc()).limit(40).all()
    events = (ChatLog.query.filter((ChatLog.blocked == True) | (ChatLog.pii != "") | (ChatLog.output_issues != ""))  # noqa: E712
              .order_by(ChatLog.id.desc()).limit(20).all())
    ev = ROOT / "reports" / "eval"
    e2e = json.loads((ev / "e2e.json").read_text(encoding="utf-8"))["summary"] if (ev / "e2e.json").exists() else None
    retr = json.loads((ev / "retrieval.json").read_text(encoding="utf-8")) if (ev / "retrieval.json").exists() else None
    return render_template("admin.html", stats=stats, recent=recent, events=events, e2e=e2e, retr=retr,
                           model=config.GEMINI_MODEL, n_chunks=len(default_retriever().chunks))


@bp.get("/admin/log/<int:log_id>")
@admin_required
def admin_log(log_id):
    log = db.session.get(ChatLog, log_id) or abort(404)
    return render_template("admin_log.html", log=log, html=render_answer(log.answer))


@bp.app_template_filter("ago")
def ago(dt: datetime) -> str:
    s = int((now() - dt).total_seconds())
    if s < 60:
        return "just now"
    if s < 3600:
        return f"{s // 60} min ago"
    if s < 86400:
        return f"{s // 3600} h ago"
    return dt.strftime("%d %b")
