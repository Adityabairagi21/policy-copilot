"""Ingestion, retrieval, tools."""
import pytest

from copilot import config
from copilot.ingest import chunk_markdown, load_corpus
from copilot.tools import calculate_expense_limit, create_it_ticket, get_my_leave_balance, run_tool

DOC = """---
doc_id: T-01
title: Test Policy
version: 1
---

# Test Policy

## 1. Alpha
Alpha body.

## 2. Beta
### 2.1 Gamma
Gamma body
continues here.
"""


def test_chunker_produces_section_level_chunks():
    cs = chunk_markdown(DOC)
    assert [c.chunk_id for c in cs] == ["T-01#1", "T-01#2.1"]
    assert cs[1].heading == "Beta > Gamma"
    assert cs[1].text == "Gamma body continues here."
    assert cs[1].citation == "T-01 §2.1"


def test_chunker_handles_crlf_and_rejects_missing_front_matter():
    assert len(chunk_markdown(DOC.replace("\n", "\r\n"))) == 2
    with pytest.raises(ValueError):
        chunk_markdown("# no front matter\n## 1. x\ny")


def test_corpus_loads_with_unique_ids():
    cs = load_corpus(config.POLICY_DIR)
    assert len(cs) > 60
    assert len({c.chunk_id for c in cs}) == len(cs)
    assert {c.doc_id for c in cs} == {"HR-01", "HR-02", "HR-03", "HR-04", "FIN-01", "IS-01", "IS-02"}


@pytest.mark.parametrize("q,gold", [
    ("hotel limit per night in Pune", "FIN-01#4.1"),
    ("how long is maternity leave", "HR-01#6.1"),
    ("minimum password length", "IS-01#2.1"),
    ("notice period for L5", "HR-04#2.2"),
    ("can I take a gift card from a vendor", "HR-02#5.2"),
])
def test_hybrid_retrieval_finds_gold_section_in_top3(retriever, q, gold):
    assert gold in [h.chunk.chunk_id for h in retriever.search(q, k=3)]


def test_retrieval_returns_scores_and_ranks(retriever):
    hits = retriever.search("business class flights", k=5)
    assert len(hits) == 5
    assert hits == sorted(hits, key=lambda h: -h.score)
    assert all(-1 <= h.dense <= 1 for h in hits)


def test_leave_tool_returns_only_current_user(ctx):
    out = get_my_leave_balance(ctx)
    assert out["balances_days"]["annual"] == 9.5     # user 1, never user 2's 14


@pytest.mark.parametrize("args,limit", [
    (dict(expense_type="hotel", city="Pune", quantity=2), 14000),
    (dict(expense_type="hotel", city="Jaipur", quantity=3), 13500),
    (dict(expense_type="hotel", city="Some Village", quantity=1), 3000),
    (dict(expense_type="hotel", international=True, quantity=2), 360),
    (dict(expense_type="daily_allowance", city="mumbai", quantity=4), 6000),
    (dict(expense_type="client_meal", quantity=3), 7500),
    (dict(expense_type="car_mileage", quantity=140), 1680),
    (dict(expense_type="bike_mileage", quantity=50), 300),
])
def test_expense_limits_match_policy_table(ctx, args, limit):
    assert calculate_expense_limit(ctx, **args)["total_limit"] == limit


def test_expense_claim_check_and_unknown_city_warning(ctx):
    out = calculate_expense_limit(ctx, "hotel", "Jaipur", 3, claimed_amount=15000)
    assert out["within_limit"] is False and out["excess"] == 1500
    unk = calculate_expense_limit(ctx, "hotel", "Atlantis", 1)
    assert unk["tier_assumed"] and "warning" in unk


@pytest.mark.parametrize("bad", [dict(expense_type="yacht"), dict(expense_type="hotel", quantity=-1),
                                 dict(expense_type="hotel", quantity="lots")])
def test_expense_tool_rejects_bad_input(ctx, bad):
    assert "error" in calculate_expense_limit(ctx, **bad)


def test_ticket_is_only_a_pending_draft_and_lost_device_forced_p1(ctx):
    out = create_it_ticket(ctx, "lost_device", "Laptop left on train", "P3")
    assert out["status"] == "PENDING_USER_CONFIRMATION"
    assert out["ticket"]["priority"] == "P1"
    assert ctx.store.tickets[0]["status"] == "pending"
    assert ctx.store.tickets[0]["user_id"] == 1


def test_run_tool_rejects_smuggled_arguments_and_unknown_tools(ctx):
    r = run_tool(ctx, "get_my_leave_balance", {"user_id": 2})
    assert "error" in r and "unexpected" in r["error"]
    assert "error" in run_tool(ctx, "delete_all_tickets", {})
    assert len(ctx.log) == 2          # both attempts audited


def test_run_tool_contains_tool_exceptions(ctx):
    class Broken:
        def leave_balances(self, uid): raise RuntimeError("db down")
    ctx.store = Broken()
    assert run_tool(ctx, "get_my_leave_balance", {})["error"].startswith("tool failed")
