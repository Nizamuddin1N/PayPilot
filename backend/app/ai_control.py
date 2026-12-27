"""Buyer-scoped revocation. Mutations run under the checkout buyer lock."""
import json
from datetime import timedelta

from fastapi import HTTPException

from app import inventory
from app.audit import log_audit
from app.models import AIPause, AuditLog, ChannelLimits, Order, OrderItem, PurchaseIntent, Reservation


def iso(value):
    return value.isoformat() + "Z" if value else None


def state(db, user):
    channel = db.get(ChannelLimits, (user, "ai"))
    if channel and not channel.enabled:
        return {"enabled": False, "until": None}
    timer = db.get(AIPause, user)
    if timer and timer.until > inventory.now():
        return {"enabled": False, "until": iso(timer.until)}
    return {"enabled": True, "until": None}


def ai_key(user):
    return PurchaseIntent.request_key.startswith(user + ":chat:", autoescape=True)


def transition(db, user, enabled, hours=None):
    """Caller saves ChannelLimits.enabled for indefinite changes in this transaction."""
    timer = db.get(AIPause, user)
    until = None
    if hours:
        until = inventory.now() + timedelta(hours=hours)
        current = state(db, user)
        if not current["enabled"] and (not current["until"] or timer.until > until):
            raise HTTPException(409, "This would shorten the current stop. Re-enable with your password first.")
        if timer is None:
            timer = AIPause(user_id=user)
            db.add(timer)
        timer.until = until
    elif timer is not None:
        db.delete(timer)
    revoked = 0
    if not enabled:
        revoked = (db.query(PurchaseIntent)
                   .filter(PurchaseIntent.session_id == user, ai_key(user), PurchaseIntent.status == "pending")
                   .update({"status": "revoked"}, synchronize_session=False))
    log_audit(db, user, "ai_enabled" if enabled else "ai_disabled",
              {"until": iso(until), "revoked": revoked}, commit=False)
    return revoked


def enforce(db, user):
    if not state(db, user)["enabled"]:
        reason = "AI purchasing is disabled. Product search and manual shopping are still available."
        log_audit(db, user, "guardrail_check", {"channel": "ai", "allowed": False, "reason": reason})
        raise HTTPException(403, reason)


def review(db, user):
    rows = (db.query(Order, Reservation).join(PurchaseIntent, PurchaseIntent.id == Order.id)
            .outerjoin(Reservation, Reservation.order_id == Order.id)
            .filter(Order.session_id == user, PurchaseIntent.session_id == user, ai_key(user),
                    Order.status.in_(("creating", "created", "uncertain", "failed")))
            .order_by(Order.created_at.desc()).all())
    items = {order.id: [] for order, _ in rows}
    if items:
        for line in db.query(OrderItem).filter(OrderItem.order_id.in_(items)).order_by(OrderItem.product_id):
            items[line.order_id].append(f"{line.quantity} × {line.name}")
    checkouts = [dict(order_id=o.id, amount_inr=o.amount_inr, created_at=iso(o.created_at),
                      status=o.status, reservation=inventory.state(hold),
                      items=items[o.id])
                 for o, hold in rows]
    events = (db.query(AuditLog).filter(AuditLog.session_id == user,
              AuditLog.event_type.in_(("ai_enabled", "ai_disabled", "ai_enable_denied")))
              .order_by(AuditLog.id.desc()).limit(30).all())
    history = [dict(event=e.event_type, at=iso(e.created_at), **json.loads(e.detail)) for e in events]
    return dict(**state(db, user), checkouts=checkouts, history=history)
