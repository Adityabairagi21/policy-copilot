from __future__ import annotations

import json
from datetime import datetime, timezone

from flask_login import UserMixin
from werkzeug.security import check_password_hash, generate_password_hash

from .extensions import db, login_manager


def now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(256), nullable=False)
    role = db.Column(db.String(16), nullable=False, default="employee")   # employee | admin
    grade = db.Column(db.String(4), nullable=False, default="L2")
    failed_logins = db.Column(db.Integer, default=0)
    locked_until = db.Column(db.DateTime, nullable=True)

    def set_password(self, pw: str) -> None:
        self.password_hash = generate_password_hash(pw)

    def check_password(self, pw: str) -> bool:
        return check_password_hash(self.password_hash, pw)

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"

    @property
    def first_name(self) -> str:
        return self.name.split()[0]


@login_manager.user_loader
def load_user(uid):
    return db.session.get(User, int(uid))


class LeaveBalance(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    leave_type = db.Column(db.String(16), nullable=False)
    days = db.Column(db.Float, nullable=False)


class Ticket(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    category = db.Column(db.String(32), nullable=False)
    summary = db.Column(db.String(300), nullable=False)
    priority = db.Column(db.String(2), nullable=False)
    status = db.Column(db.String(16), nullable=False, default="pending")   # pending | open | cancelled
    created_at = db.Column(db.DateTime, default=now)
    confirmed_at = db.Column(db.DateTime, nullable=True)
    user = db.relationship("User")

    def to_dict(self):
        return {"id": self.id, "category": self.category, "summary": self.summary,
                "priority": self.priority, "status": self.status}


class ChatLog(db.Model):
    """Audit trail. Questions are stored AFTER PII redaction."""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    conversation = db.Column(db.String(40), index=True)
    question = db.Column(db.Text, nullable=False)
    answer = db.Column(db.Text, nullable=False)
    sources_json = db.Column(db.Text, default="[]")
    tools_json = db.Column(db.Text, default="[]")
    blocked = db.Column(db.Boolean, default=False)
    guard_reasons = db.Column(db.String(200), default="")
    pii = db.Column(db.String(200), default="")
    output_issues = db.Column(db.String(200), default="")
    grounded = db.Column(db.Boolean, default=True)
    low_relevance = db.Column(db.Boolean, default=False)
    error = db.Column(db.String(300), default="")
    latency_ms = db.Column(db.Integer, default=0)
    model = db.Column(db.String(60), default="")
    feedback = db.Column(db.Integer, nullable=True)     # +1 / -1
    created_at = db.Column(db.DateTime, default=now, index=True)
    user = db.relationship("User")

    @property
    def sources(self):
        return json.loads(self.sources_json or "[]")

    @property
    def tools(self):
        return json.loads(self.tools_json or "[]")


class SQLStore:
    """HRStore backed by the app database (see copilot.tools.HRStore)."""

    def leave_balances(self, user_id: int) -> dict[str, float]:
        return {b.leave_type: b.days for b in LeaveBalance.query.filter_by(user_id=user_id).all()}

    def propose_ticket(self, user_id: int, category: str, summary: str, priority: str) -> dict:
        t = Ticket(user_id=user_id, category=category, summary=summary, priority=priority, status="pending")
        db.session.add(t)
        db.session.commit()
        return t.to_dict()
