"""Serialize budget checks and purchase claims for each authenticated buyer."""
import json
import uuid
from datetime import timedelta, timezone

from fastapi import HTTPException
from app import agent_monitor, ai_control, cart, inventory, security
from app.cart import lock_buyer
from sqlalchemy.orm import Session

from app.audit import log_audit
from app.config import RAZORPAY_KEY_ID
from app.guardrails import check_basket
from app.models import Order, OrderItem, PurchaseIntent, Cart, CartItem, Reservation
from app.razorpay_client import create_razorpay_order


def item_data(lines):
    return [dict(product_id=l.product_id, name=l.name, price_inr=l.price_inr, quantity=l.quantity)
            for l in lines]


def summary(items):
    return ", ".join(f"{i['quantity']} × {i['name']}" if i["quantity"] > 1 else i["name"] for i in items)


def checkout_data(order, items, hold):
    return dict(order_id=order.id, razorpay_order_id=order.razorpay_order_id,
                razorpay_key_id=RAZORPAY_KEY_ID, amount_inr=order.amount_inr,
                product_name=summary(items), status=order.status, items=items,
                reserved_until=hold.expires_at.isoformat()+"Z" if hold else None)


def start_purchase(db: Session, session_id: str, product_id: str, request_key: str,
                   *, approval_id: str | None = None, cart_version: str | None = None,
                   ai: bool = True, password=None) -> dict:
    lock_buyer(db, session_id)
    if ai and not approval_id and not request_key.startswith("chat:"):
        request_key = "chat:" + request_key
    key = f"{session_id}:{request_key}"
    intent = (db.get(PurchaseIntent, approval_id, with_for_update=True) if approval_id else
              db.query(PurchaseIntent).filter_by(request_key=key).first())
    if approval_id and (not intent or intent.session_id != session_id):
        raise HTTPException(404, "Approval not found")
    if approval_id:
        ai = intent.request_key.startswith(f"{session_id}:chat:")
    if ai:
        ai_control.enforce(db, session_id)
    if intent:
        saved = inventory.lines(db, intent.id)
        previous = saved[0].cart_version if saved else None
        if not approval_id and (cart_version != previous or (not previous and intent.product_id != product_id)):
            raise HTTPException(409, "Request key already used for a different purchase")
        cart_version, product_id = previous, intent.product_id
        if intent.status == "created":
            order = db.get(Order, intent.id)
            hold = db.get(Reservation, intent.id)
            if order.status == "paid" or (hold and inventory.state(hold) != "held"):
                raise HTTPException(409, "Checkout already paid or reservation ended")
            items = item_data(saved) or [dict(product_id=product_id, name=product_id,
                                              price_inr=order.amount_inr, quantity=1)]
            return checkout_data(order, items, hold)
        if intent.status != "pending":
            raise HTTPException(409, f"Purchase is {intent.status}")

    if cart_version is not None:
        basket = db.get(Cart, session_id)
        quantities = {i.product_id: i.quantity for i in db.query(CartItem).filter_by(user_id=session_id)}
        if not quantities:
            raise HTTPException(409, "Cart is empty. Review your cart.")
    else:
        quantities = {product_id: 1}
    products = inventory.locked_products(db, quantities)
    if len(products) != len(quantities):
        raise HTTPException(404, "Product not found")
    if cart_version is not None and cart.version(basket.revision, products, quantities) != cart_version:
        raise HTTPException(409, "Cart or prices changed. Review your cart again.")
    product_id = products[0].id
    total = sum(p.price_inr * quantities[p.id] for p in products)
    now = inventory.now()
    if intent and (intent.expires_at <= now or intent.amount_inr != total):
        intent.status = "expired" if intent.expires_at <= now else "price_changed"
        log_audit(db, session_id, "approval_invalidated", {"reason": intent.status, "product_id": product_id})
        raise HTTPException(409, "Approval expired or price changed. Start a new purchase.")
    free = inventory.available(db, products)
    if any(free[pid] < qty for pid, qty in quantities.items()):
        raise HTTPException(409, "Out of stock or insufficient available quantity")

    decision = check_basket(db, session_id, products, total, ai=ai)
    if decision["allowed"] is False:
        paused = ai and not approval_id and agent_monitor.report_locked(db, session_id, request_key, "policy")
        db.commit()
        raise HTTPException(403, decision["reason"] + (" AI paused for one hour. Open AI security for details." if paused else ""))
    if not intent:
        intent = PurchaseIntent(id=str(uuid.uuid4()), session_id=session_id, request_key=key,
                                product_id=product_id, amount_inr=total,
                                status="pending", expires_at=now + timedelta(minutes=5))
        db.add(intent)
        db.flush()
        saved = []
    if not saved:
        saved = [OrderItem(order_id=intent.id, product_id=p.id, name=p.name, price_inr=p.price_inr,
                           quantity=quantities[p.id], cart_version=cart_version) for p in products]
        db.add_all(saved)
    items = item_data(saved)
    check = security.assess(db, intent, ai, now)
    challenge = check.score >= security.CHALLENGE
    if (decision["allowed"] == "needs_confirmation" or challenge) and not approval_id:
        data = dict(approval_id=intent.id, product_name=summary(items), items=items, amount_inr=total,
                    verification_required=challenge,
                    security_reasons=json.loads(check.evidence)["reasons"] if challenge else [],
                    expires_at=intent.expires_at.replace(tzinfo=timezone.utc).isoformat(),
                    status="needs_confirmation")
        log_audit(db, session_id, "confirmation_requested", {"items": items, "amount_inr": total})
        return data

    if RAZORPAY_KEY_ID == "rzp_test_disabled":
        raise HTTPException(503, "Test checkout is disabled until the merchant connects Razorpay.")
    local_id, amount = intent.id, total
    if approval_id:
        security.verify(db, check, password)
        log_audit(db, session_id, "approval_granted", {"product_id": product_id, "amount_inr": amount}, commit=False)
    intent.status = "creating"
    order = Order(id=local_id, session_id=session_id, product_id=product_id,
                  amount_inr=amount, status="creating")
    db.add(order)
    hold = inventory.reserve(db, order, quantities)
    if cart_version:
        cart.empty(db, basket)
    db.commit()  # Reserve budget and consume approval before releasing the write lock.
    try:
        provider = create_razorpay_order(amount, "cart" if cart_version else product_id, session_id, local_id)
        provider_id = provider["id"]
    except Exception as exc:
        # A timeout may have occurred after Razorpay accepted the order.
        intent.status = order.status = "uncertain"
        log_audit(db, session_id, "order_uncertain", {"order_id": local_id, "error": type(exc).__name__})
        raise HTTPException(503, "Order creation is unconfirmed. Check with the merchant before retrying.") from exc
    order.razorpay_order_id = provider_id
    intent.status = order.status = "created"
    log_audit(db, session_id, "payment_initiated", {"order_id": local_id, "razorpay_order_id": provider_id,
                                                  "product_id": product_id, "amount_inr": amount})
    if ai:
        # A stop can commit during the provider call. Keep the order for
        # reconciliation but do not hand a new checkout to the buyer.
        ai_control.enforce(db, session_id)
    return checkout_data(order, items, hold)


def reject_purchase(db: Session, session_id: str, approval_id: str):
    changed = db.query(PurchaseIntent).filter_by(id=approval_id, session_id=session_id, status="pending").update(
        {"status": "rejected"}, synchronize_session=False)
    if not changed:
        raise HTTPException(409, "Approval unavailable or already resolved")
    log_audit(db, session_id, "approval_rejected", {"approval_id": approval_id})
    return {"status": "rejected"}
