import re

import pytest

from fakes import ScriptedLLM

PW = {"aarav@corvane.example": "aarav-pass-1", "priya@corvane.example": "priya-pass-1",
      "admin@corvane.example": "admin-pass-1"}


@pytest.fixture
def make_app(tmp_path, monkeypatch):
    import webapp.routes as routes
    from webapp.extensions import limiter

    def _make(turns=None, csrf=False):
        limiter.events.clear()
        script = {"turns": list(turns or [])}
        from webapp import create_app
        app = create_app({
            "TESTING": True, "WTF_CSRF_ENABLED": csrf,
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'test.db'}",
            "DEMO_PASSWORDS": PW,
            "LLM_FACTORY": lambda: ScriptedLLM(script["turns"]),
        })
        return app
    return _make


def login(c, email="aarav@corvane.example"):
    return c.post("/login", data={"email": email, "password": PW[email]}, follow_redirects=True)


def test_pages_require_login(make_app):
    c = make_app().test_client()
    for url in ("/", "/tickets", "/policies", "/admin"):
        r = c.get(url)
        assert r.status_code == 302 and "/login" in r.headers["Location"]
    assert c.post("/api/ask", json={"question": "hi"}).status_code in (302, 401)


def test_login_logout_and_lockout(make_app):
    app = make_app()
    c = app.test_client()
    assert b"incorrect" in c.post("/login", data={"email": "aarav@corvane.example", "password": "x"}).data
    assert b"what do you need to know" in login(c).data
    c.post("/logout")
    assert c.get("/").status_code == 302
    for _ in range(5):
        c.post("/login", data={"email": "priya@corvane.example", "password": "wrong"})
    r = c.post("/login", data={"email": "priya@corvane.example", "password": PW["priya@corvane.example"]})
    assert b"Too many failed attempts" in r.data


def test_open_redirect_blocked(make_app):
    c = make_app().test_client()
    r = c.post("/login?next=//evil.example", data={"email": "aarav@corvane.example", "password": PW["aarav@corvane.example"]})
    assert "evil.example" not in r.headers["Location"]


def test_ask_returns_sanitised_html_with_cite_buttons_and_logs(make_app):
    app = make_app(["Limit is **INR 7,000** [S1]. <script>alert(1)</script>"])
    c = app.test_client()
    login(c)
    r = c.post("/api/ask", json={"question": "Hotel limit in Pune?"})
    d = r.get_json()
    assert r.status_code == 200
    assert "<script>" not in d["html"] and "<strong>INR 7,000</strong>" in d["html"]
    assert 'class="cite" data-n="1"' in d["html"]
    assert d["sources"][0]["citation"] == "FIN-01 §4.1"
    from webapp.models import ChatLog
    with app.app_context():
        assert ChatLog.query.count() == 1


def test_pii_not_stored_in_audit_log(make_app):
    app = make_app(["Please contact People Operations."])
    c = app.test_client()
    login(c)
    c.post("/api/ask", json={"question": "My Aadhaar is 4821 7745 1290, update my file"})
    from webapp.models import ChatLog
    with app.app_context():
        log = ChatLog.query.first()
        assert "4821" not in log.question and "AADHAAR" in log.pii


def test_ticket_flow_requires_confirmation_and_ownership(make_app):
    app = make_app([[("create_it_ticket", {"category": "lost_device", "summary": "Lost laptop on train"})],
                    "Drafted. Press Confirm to submit."])
    c = app.test_client()
    login(c)
    d = c.post("/api/ask", json={"question": "I lost my laptop"}).get_json()
    t = d["tickets"][0]
    assert t["status"] == "pending" and t["priority"] == "P1"

    other = app.test_client()
    login(other, "priya@corvane.example")
    assert other.post(f"/api/tickets/{t['id']}/confirm").status_code == 404   # not hers

    assert c.post(f"/api/tickets/{t['id']}/confirm").get_json()["ticket"]["status"] == "open"
    assert c.post(f"/api/tickets/{t['id']}/confirm").status_code == 409       # no double submit


def test_leave_tool_uses_session_user_not_model_args(make_app):
    app = make_app([[("get_my_leave_balance", {})], "You have 14 days."])
    c = app.test_client()
    login(c, "priya@corvane.example")
    d = c.post("/api/ask", json={"question": "my leave?"}).get_json()
    assert d["tools"][0]["tool"] == "get_my_leave_balance"
    from webapp.models import ChatLog
    with app.app_context():
        assert '"annual": 14' in ChatLog.query.first().tools_json


def test_admin_only_pages(make_app):
    app = make_app()
    c = app.test_client()
    login(c)
    assert c.get("/admin").status_code == 403
    a = app.test_client()
    login(a, "admin@corvane.example")
    assert a.get("/admin").status_code == 200


def test_security_headers(make_app):
    c = make_app().test_client()
    r = c.get("/login")
    assert "default-src 'self'" in r.headers["Content-Security-Policy"]
    assert r.headers["X-Frame-Options"] == "DENY"


def test_csrf_enforced_on_api(make_app):
    app = make_app(["ok [S1]"], csrf=True)
    c = app.test_client()
    page = c.get("/login").data.decode()
    token = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)
    c.post("/login", data={"email": "aarav@corvane.example", "password": PW["aarav@corvane.example"], "csrf_token": token})
    assert c.post("/api/ask", json={"question": "hotel"}).status_code == 400
    home = c.get("/").data.decode()
    tok = re.search(r'name="csrf-token" content="([^"]+)"', home).group(1)
    assert c.post("/api/ask", json={"question": "hotel"}, headers={"X-CSRFToken": tok}).status_code == 200


def test_rate_limit(make_app, monkeypatch):
    from webapp.extensions import limiter
    monkeypatch.setattr(limiter, "per_minute", 2)
    c = make_app(["a [S1]", "b [S1]", "c [S1]"]).test_client()
    login(c)
    codes = [c.post("/api/ask", json={"question": "hotel"}).status_code for _ in range(3)]
    assert codes == [200, 200, 429]


def test_policy_pages_render_with_section_anchors(make_app):
    c = make_app().test_client()
    login(c)
    assert b"Travel and Expense" in c.get("/policies").data
    assert b'id="s-4.2"' in c.get("/policies/FIN-01").data
    assert c.get("/policies/NOPE").status_code == 404


def test_feedback_only_on_own_log(make_app):
    app = make_app(["x [S1]"])
    c = app.test_client()
    login(c)
    lid = c.post("/api/ask", json={"question": "hotel"}).get_json()["id"]
    o = app.test_client()
    login(o, "priya@corvane.example")
    assert o.post(f"/api/feedback/{lid}", json={"value": 1}).status_code == 404
    assert c.post(f"/api/feedback/{lid}", json={"value": -1}).status_code == 200
