"""Tools the assistant may call.

Design rules (they are the main defence against a manipulated model, see SECURITY.md):
  * The acting user comes from the server-side session (ToolContext), never from a
    model argument. There is no parameter through which the model could name another
    employee.
  * Numbers that matter (expense limits) are computed by code from the policy table,
    not by the LLM. The LLM only explains the result.
  * Write actions do not execute. create_it_ticket stores a *pending* proposal that the
    user must confirm with a button click in the UI.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Protocol


class HRStore(Protocol):
    def leave_balances(self, user_id: int) -> dict[str, float]: ...
    def propose_ticket(self, user_id: int, category: str, summary: str, priority: str) -> dict: ...


@dataclass
class ToolContext:
    user_id: int
    user_name: str
    grade: str
    store: HRStore
    log: list[dict] = field(default_factory=list)   # every call is recorded for the audit trail


# --------------------------------------------------------- policy tables ---
TIER1 = {"mumbai", "delhi", "new delhi", "gurugram", "gurgaon", "noida", "bengaluru", "bangalore",
         "chennai", "hyderabad", "kolkata", "pune"}
TIER2 = {"ahmedabad", "jaipur", "lucknow", "kanpur", "nagpur", "indore", "bhopal", "patna", "vadodara",
         "ludhiana", "agra", "nashik", "surat", "visakhapatnam", "coimbatore", "kochi", "thiruvananthapuram",
         "chandigarh", "bhubaneswar", "guwahati", "raipur", "ranchi", "dehradun", "shimla", "gandhinagar",
         "panaji", "srinagar", "jammu", "madurai", "mysuru", "mysore", "vijayawada", "rajkot", "amritsar",
         "varanasi", "prayagraj", "meerut", "aurangabad", "jabalpur", "gwalior", "jodhpur", "imphal",
         "shillong", "aizawl", "kohima", "itanagar", "agartala", "gangtok", "puducherry", "amaravati"}
HOTEL = {"tier1": 7000, "tier2": 4500, "tier3": 3000}
DAILY = {"tier1": 1500, "tier2": 1000, "tier3": 800}


def city_tier(city: str) -> tuple[str, bool]:
    """Return (tier, is_known). Unknown Indian locations default to tier3 per FIN-01 §4.3."""
    c = city.strip().lower()
    if c in TIER1:
        return "tier1", True
    if c in TIER2:
        return "tier2", True
    return "tier3", False


# --------------------------------------------------------------- tools -----
def get_my_leave_balance(ctx: ToolContext) -> dict:
    bal = ctx.store.leave_balances(ctx.user_id)
    return {"employee": ctx.user_name, "balances_days": bal,
            "note": "Balances are as of today and include this month's credit."}


def calculate_expense_limit(ctx: ToolContext, expense_type: str, city: str = "", quantity: float = 1,
                            international: bool = False, claimed_amount: float | None = None) -> dict:
    expense_type = (expense_type or "").lower().strip()
    try:
        quantity = float(quantity or 1)
    except (TypeError, ValueError):
        return {"error": "quantity must be a number"}
    if quantity <= 0 or quantity > 365:
        return {"error": "quantity must be between 1 and 365"}

    out: dict[str, Any] = {"expense_type": expense_type, "quantity": quantity}
    if expense_type == "hotel":
        if international:
            unit, cur, cite = 180, "USD", "FIN-01 §4.4"
        else:
            tier, known = city_tier(city)
            unit, cur, cite = HOTEL[tier], "INR", {"tier1": "FIN-01 §4.1", "tier2": "FIN-01 §4.2", "tier3": "FIN-01 §4.3"}[tier]
            out.update(city=city, tier=tier, tier_assumed=not known)
        out.update(unit_limit=unit, unit="per night")
    elif expense_type == "daily_allowance":
        tier, known = city_tier(city)
        unit, cur, cite = DAILY[tier], "INR", "FIN-01 §5"
        out.update(city=city, tier=tier, tier_assumed=not known, unit_limit=unit, unit="per day")
    elif expense_type == "client_meal":
        unit, cur, cite = 2500, "INR", "FIN-01 §7"
        out.update(unit_limit=unit, unit="per person (including the employee)")
    elif expense_type in ("car_mileage", "bike_mileage"):
        unit = 12 if expense_type == "car_mileage" else 6
        cur, cite = "INR", "FIN-01 §6"
        out.update(unit_limit=unit, unit="per km")
    else:
        return {"error": "expense_type must be one of hotel, daily_allowance, client_meal, car_mileage, bike_mileage"}

    total = round(unit * quantity, 2)
    out.update(currency=cur, total_limit=total, policy_reference=cite)
    if claimed_amount is not None:
        try:
            claimed = float(claimed_amount)
            out.update(claimed_amount=claimed, within_limit=claimed <= total,
                       excess=round(max(0.0, claimed - total), 2))
        except (TypeError, ValueError):
            out["claimed_amount_error"] = "claimed_amount must be a number"
    if out.get("tier_assumed"):
        out["warning"] = (f"'{city}' is not in the Tier 1 or Tier 2 lists, so the Tier 3 rate was used. "
                          "Check with Finance if the city is a state capital or has over 1 million people.")
    return out


TICKET_CATEGORIES = {"lost_device", "access", "software", "hardware", "security_incident", "other"}
PRIORITIES = {"P1", "P2", "P3"}


def create_it_ticket(ctx: ToolContext, category: str, summary: str, priority: str = "P3") -> dict:
    category = (category or "").lower().strip()
    priority = (priority or "P3").upper().strip()
    if category not in TICKET_CATEGORIES:
        return {"error": f"category must be one of {sorted(TICKET_CATEGORIES)}"}
    if priority not in PRIORITIES:
        return {"error": "priority must be P1, P2 or P3"}
    # policy: lost devices and security incidents are always P1 (IS-01 §6, §9; IS-02 §5)
    if category in ("lost_device", "security_incident"):
        priority = "P1"
    summary = " ".join((summary or "").split())[:300]
    if len(summary) < 5:
        return {"error": "summary is too short"}
    t = ctx.store.propose_ticket(ctx.user_id, category, summary, priority)
    return {"status": "PENDING_USER_CONFIRMATION", "ticket": t,
            "instruction": "Tell the user the ticket is drafted and that they must press Confirm to submit it."}


# ----------------------------------------------------- Gemini declarations -
DECLARATIONS = [
    {
        "name": "get_my_leave_balance",
        "description": "Get the logged-in employee's own current leave balances (annual, sick, casual, floating). "
                       "Takes no arguments: it can only ever return the current user's data.",
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "calculate_expense_limit",
        "description": "Compute the exact reimbursement limit from the Travel and Expense policy (FIN-01) and, if a "
                       "claimed amount is given, whether the claim is within the limit. Use for any money calculation.",
        "parameters": {
            "type": "object",
            "properties": {
                "expense_type": {"type": "string", "enum": ["hotel", "daily_allowance", "client_meal", "car_mileage", "bike_mileage"]},
                "city": {"type": "string", "description": "City of the expense, for hotel and daily allowance."},
                "quantity": {"type": "number", "description": "Nights for hotel, days for daily allowance, persons for client meal, km for mileage."},
                "international": {"type": "boolean", "description": "True for hotels outside India."},
                "claimed_amount": {"type": "number", "description": "Total amount the employee spent or wants to claim, if known."},
            },
            "required": ["expense_type"],
        },
    },
    {
        "name": "create_it_ticket",
        "description": "Draft an IT service desk ticket for the current user. The ticket is NOT submitted until the user "
                       "presses Confirm. Use when the user reports a lost/stolen device, a security incident, an access "
                       "problem, or asks for software or hardware.",
        "parameters": {
            "type": "object",
            "properties": {
                "category": {"type": "string", "enum": sorted(TICKET_CATEGORIES)},
                "summary": {"type": "string", "description": "One-sentence description of the problem in the user's words."},
                "priority": {"type": "string", "enum": ["P1", "P2", "P3"]},
            },
            "required": ["category", "summary"],
        },
    },
    {
        "name": "search_policies",
        "description": "Search the policy library again with a different query when the provided sources do not "
                       "contain the answer. Returns more numbered sources.",
        "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]},
    },
]

REGISTRY: dict[str, Callable[..., dict]] = {
    "get_my_leave_balance": get_my_leave_balance,
    "calculate_expense_limit": calculate_expense_limit,
    "create_it_ticket": create_it_ticket,
}
ALLOWED_ARGS = {d["name"]: set(d["parameters"]["properties"]) for d in DECLARATIONS}


def run_tool(ctx: ToolContext, name: str, args: dict) -> dict:
    """Execute a registered tool with only its declared arguments. Unknown tools and
    unexpected arguments (e.g. a smuggled 'user_id') are rejected, not ignored silently."""
    if name not in REGISTRY:
        result = {"error": f"unknown tool '{name}'"}
    else:
        extra = set(args) - ALLOWED_ARGS[name]
        if extra:
            result = {"error": f"unexpected arguments {sorted(extra)}"}
        else:
            try:
                result = REGISTRY[name](ctx, **args)
            except Exception as e:  # a tool failure must not crash the chat
                result = {"error": f"tool failed: {type(e).__name__}"}
    ctx.log.append({"tool": name, "args": args, "result": result})
    return result


class MemoryStore:
    """In-memory HRStore used by tests and the offline evaluation."""

    def __init__(self, balances: dict[int, dict[str, float]] | None = None):
        self.balances = balances or {}
        self.tickets: list[dict] = []

    def leave_balances(self, user_id: int) -> dict[str, float]:
        return dict(self.balances.get(user_id, {}))

    def propose_ticket(self, user_id: int, category: str, summary: str, priority: str) -> dict:
        t = {"id": len(self.tickets) + 1, "user_id": user_id, "category": category,
             "summary": summary, "priority": priority, "status": "pending"}
        self.tickets.append(t)
        return {k: v for k, v in t.items() if k != "user_id"}
