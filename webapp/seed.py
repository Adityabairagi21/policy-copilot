"""Demo accounts. Passwords come from env vars or are generated once and written to
instance/demo_credentials.txt (git-ignored), never hard-coded in the repo."""
from __future__ import annotations

import os
import secrets
from pathlib import Path

from flask import current_app

from .extensions import db
from .models import LeaveBalance, User

DEMO = [
    # name, email, role, grade, balances
    ("Aarav Mehta", "aarav@corvane.example", "employee", "L3", {"annual": 9.5, "sick": 7, "casual": 4, "floating": 1}),
    ("Priya Nair", "priya@corvane.example", "employee", "L5", {"annual": 14, "sick": 10, "casual": 6, "floating": 2}),
    ("Kabir Rao", "admin@corvane.example", "admin", "L6", {"annual": 12, "sick": 9, "casual": 5, "floating": 2}),
]


def seed_demo() -> None:
    if User.query.first():
        return
    testing = current_app.config.get("TESTING")
    lines = []
    for name, email, role, grade, bal in DEMO:
        env = f"DEMO_PASSWORD_{email.split('@')[0].upper()}"
        pw = current_app.config.get("DEMO_PASSWORDS", {}).get(email) or os.getenv(env) or secrets.token_urlsafe(9)
        u = User(name=name, email=email, role=role, grade=grade)
        u.set_password(pw)
        db.session.add(u)
        db.session.flush()
        for k, v in bal.items():
            db.session.add(LeaveBalance(user_id=u.id, leave_type=k, days=v))
        lines.append(f"{role:9} {email:28} {pw}")
    db.session.commit()
    if not testing:
        p = Path(current_app.instance_path) / "demo_credentials.txt"
        p.write_text("Demo accounts (local only, git-ignored)\n" + "\n".join(lines) + "\n", encoding="utf-8")
