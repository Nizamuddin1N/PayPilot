"""Checkout rules use whole rupees and UTC order creation dates."""
import json
from datetime import datetime, timezone

from sqlalchemy import case, func
from sqlalchemy.orm import Session

from app.audit import log_audit
from app import ai_control
from app.models import ChannelLimits, Guardrail, Order, Product, PurchaseIntent, SpendingLimits

NUMERIC = ("max_txn_inr", "max_daily_spend_inr", "confirm_above_inr",
           "max_monthly_spend_inr", "max_daily_orders")


def get_guardrail_config(db: Session) -> Guardrail:
    g = db.query(Guardrail).first()
    if not g:
        raise RuntimeError("guardrail config not seeded — run app.seed")
    return g


def preferences(db, user, channel, merchant):
    row = (db.get(SpendingLimits, user) if channel == "overall"
           else db.get(ChannelLimits, (user, channel)))
    values = {key: getattr(row, key, None) for key in NUMERIC}
    values["blocked_categories"] = json.loads(row.blocked_categories) if row else []
    if channel != "overall":
        values["enabled"] = row.enabled if row else True
    if channel == "ai":
        values["enabled"] = ai_control.state(db, user)["enabled"]
        if row is None:
            values.update(max_txn_inr=3000, max_daily_spend_inr=5000)
        if values["confirm_above_inr"] is None:
            values["confirm_above_inr"] = merchant.confirm_above_inr
    return values


def policies(db, user):
    merchant = get_guardrail_config(db)
    store = json.loads(merchant.blocked_categories or "[]")
    settings = {name: preferences(db, user, name, merchant) for name in ("overall", "manual", "ai")}
    shared = settings["overall"]
    effective = {}
    for name, values in settings.items():
        rules = values.copy()
        for key in NUMERIC:
            rules[key] = min((n for n in (shared[key], values[key]) if n is not None), default=None)
        rules["blocked_categories"] = sorted(set(store + shared["blocked_categories"] + values["blocked_categories"]))
        effective[name] = rules
    return settings, effective, store


def usage(db, session_id):
    # Use the server-assigned prefix. Manual cart and pre-intent orders are manual.
    today = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=None)
    channel = case((PurchaseIntent.request_key.startswith(session_id + ":chat:", autoescape=True), "ai"),
                   else_="manual")
    rows = (db.query(channel, func.sum(Order.amount_inr),
                     func.sum(case((Order.created_at >= today, Order.amount_inr), else_=0)),
                     func.count(case((Order.created_at >= today, Order.id))))
            .select_from(Order).outerjoin(PurchaseIntent, PurchaseIntent.id == Order.id)
            .filter(Order.session_id == session_id, Order.created_at >= today.replace(day=1),
                    Order.status.in_(("creating", "created", "paid", "uncertain", "failed")))
            .group_by(channel).all())
    totals = {name: dict(monthly_inr=0, daily_inr=0, daily_orders=0) for name in ("manual", "ai")}
    for name, monthly, daily, count in rows:
        totals[name] = dict(monthly_inr=monthly, daily_inr=daily, daily_orders=count)
    totals["overall"] = {k: totals["manual"][k] + totals["ai"][k] for k in totals["ai"]}
    return totals


def check_guardrails(db: Session, product_id: str, session_id: str, *, commit=True) -> dict:
    product = db.query(Product).filter(Product.id == product_id).first()
    if not product:
        result = {"allowed": False, "reason": f"product '{product_id}' not found"}
        log_audit(db, session_id, "guardrail_check", {**result, "product_id": product_id}, commit=commit)
        return result

    return check_basket(db, session_id, [product], product.price_inr, ai=True, commit=commit)


def budget_error(limits, spent, amount):
    for period in ("daily", "monthly"):
        cap = limits[f"max_{period}_spend_inr"]
        if cap is not None and spent[f"{period}_inr"] + amount > cap:
            return f"would exceed {period} budget including open orders"
    count = limits["max_daily_orders"]
    if count is not None and spent["daily_orders"] >= count:
        return "daily order limit reached"
    return None


def basket_decision(settings, effective, spent, name, products, amount_inr):
    """Evaluate a snapshot without writing checkout audit events."""
    rules = effective[name]
    cap = rules["max_txn_inr"]
    threshold = rules["confirm_above_inr"]
    blocked = next((p.category for p in products if p.category in rules["blocked_categories"]), None)
    if not rules["enabled"]:
        result = {"allowed": False, "reason": f"{name.upper()} purchasing is disabled"}
    elif blocked:
        result = {"allowed": False, "reason": f"category '{blocked}' is blocked"}
    elif cap is not None and amount_inr > cap:
        result = {"allowed": False, "reason": f"₹{amount_inr} exceeds hard cap ₹{cap}"}
    elif error := budget_error(settings["overall"], spent["overall"], amount_inr):
        result = {"allowed": False, "reason": f"Overall budget: {error}"}
    elif error := budget_error(settings[name], spent[name], amount_inr):
        result = {"allowed": False, "reason": f"{name.upper()} budget: {error}"}
    elif threshold is not None and amount_inr > threshold:
        result = {"allowed": "needs_confirmation", "reason": f"₹{amount_inr} exceeds ₹{threshold}, human confirmation required"}
    else:
        result = {"allowed": True, "reason": "within all bounds"}

    return result


def check_basket(db, session_id, products, amount_inr, *, ai, commit=False):
    name = "ai" if ai else "manual"
    settings, effective, _ = policies(db, session_id)
    result = basket_decision(settings, effective, usage(db, session_id), name, products, amount_inr)
    log_audit(db, session_id, "guardrail_check", {**result, "channel": name, "amount_inr": amount_inr,
              "product_id": products[0].id, "product_ids": [p.id for p in products]}, commit=commit)
    return result
