import uuid

from fastapi import APIRouter, Depends, Header, HTTPException
from sqlalchemy.orm import Session

from app import inventory, security
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from app.activity import record
from app.audit import log_audit
from app.database import get_db
from app.failure_handling import handle_payment_failure
from app.models import Order, Reservation, PurchaseIntent
from app.auth import buyer_id
from app.purchases import item_data, reject_purchase, start_purchase
from app.razorpay_client import amount_in_paise, client, verify_payment_signature
from app.schemas import (ApprovalOut, ApprovedOrder, ChatOrder, CreateOrderRequest, DeclineResponse,
                         OrderOut, VerifyPaymentRequest)
from app.upsell import suggest_upsell

router = APIRouter(tags=["orders"])


def _mark_paid(db: Session, order: Order, payment_id: str | None, source: str):
    # A conditional write claims the transition even when two handlers race.
    updates = {"status": "paid"}
    if payment_id:
        updates["razorpay_payment_id"] = payment_id
    won = db.query(Order).filter(Order.id == order.id, Order.status != "paid").update(
        updates, synchronize_session=False)
    if won:
        inventory.capture(db, order)
        products = [line.product_id for line in inventory.lines(db, order.id)]
        for pid in products or [order.product_id]:
            record(db, order.session_id, "purchase", pid)
        log_audit(db, order.session_id, "payment_result", {
            "order_id": order.id, "status": "captured", "amount_inr": order.amount_inr, "source": source,
        }, commit=False)
    elif payment_id:
        db.query(Order).filter_by(id=order.id, razorpay_payment_id=None).update(
            {"razorpay_payment_id": payment_id}, synchronize_session=False)
    db.commit()


def _mark_failed(db: Session, order: Order, source: str):
    changed = db.query(Order).filter_by(id=order.id, status="created").update(
        {"status": "failed"}, synchronize_session=False)
    if not changed:
        db.rollback()
        return
    log_audit(db, order.session_id, "payment_result", {
        "order_id": order.id, "status": "failed", "amount_inr": order.amount_inr, "source": source,
    }, commit=False)
    intent = db.get(PurchaseIntent, order.id)
    ai = intent and intent.request_key.startswith(order.session_id + ":chat:")
    security.signal(db, order.session_id, "ai" if ai else "manual", "payment_failed",
                    "Payment failure confirmed by the provider", order.amount_inr)
    inventory.release(db, order)
    handle_payment_failure(db, order)  # Commits recovery and status together.


def _lookup(db, order_id, session_id):
    order = db.query(Order).filter_by(id=order_id, session_id=session_id).first()
    if not order:
        raise HTTPException(404, "Order not found")
    return order


def _out(db, order):
    hold = db.get(Reservation, order.id)
    return OrderOut(items=item_data(inventory.lines(db, order.id)), reservation_status=inventory.state(hold),
                    reserved_until=hold.expires_at.isoformat()+"Z" if hold else None, order_id=order.id, razorpay_order_id=order.razorpay_order_id,
                    razorpay_payment_id=order.razorpay_payment_id, product_id=order.product_id,
                    amount_inr=order.amount_inr, status=order.status)


def validate_amount(order, entity):
    if entity.get("amount") != amount_in_paise(order.amount_inr) or entity.get("currency") != "INR":
        raise HTTPException(400, "Payment amount or currency mismatch")


@router.post("/api/orders", response_model=ChatOrder | ApprovalOut)
def create_order(req: CreateOrderRequest, db: Session = Depends(get_db),
                 session_id: str = Depends(buyer_id),
                 idempotency_key: str | None = Header(None, max_length=128)):
    return start_purchase(db, session_id, req.product_id, "direct:" + (idempotency_key or str(uuid.uuid4())),
                          ai=False)


class Verification(BaseModel):
    model_config = ConfigDict(extra="forbid")
    password: SecretStr | None = Field(default=None, max_length=128)


@router.post("/api/approvals/{approval_id}/approve", response_model=ApprovedOrder)
def approve(approval_id: str, body: Verification | None = None, db: Session = Depends(get_db),
            session_id: str = Depends(buyer_id)):
    data = start_purchase(db, session_id, "", "", approval_id=approval_id,
                          password=body.password if body else None)
    intent = db.get(PurchaseIntent, approval_id)
    if intent.request_key.startswith(f"{session_id}:chat:"):
        data["upsell"] = suggest_upsell(db, session_id, intent.product_id)
    return data


@router.post("/api/approvals/{approval_id}/reject")
def reject(approval_id: str, db: Session = Depends(get_db), session_id: str = Depends(buyer_id)):
    return reject_purchase(db, session_id, approval_id)


@router.post("/api/orders/{order_id}/verify", response_model=OrderOut)
def verify_order(order_id: str, req: VerifyPaymentRequest, db: Session = Depends(get_db),
                 session_id: str = Depends(buyer_id)):
    order = _lookup(db, order_id, session_id)
    if req.order_id != order.id or order.razorpay_order_id != req.razorpay_order_id:
        raise HTTPException(400, "Order mismatch")
    if not verify_payment_signature(order.razorpay_order_id, req.razorpay_payment_id, req.razorpay_signature):
        raise HTTPException(400, "Signature verification failed")
    if order.status != "paid":
        try:
            payment = client.payment.fetch(req.razorpay_payment_id)
        except Exception as exc:
            raise HTTPException(503, "Capture confirmation pending") from exc
        if not isinstance(payment, dict):
            raise HTTPException(503, "Capture confirmation pending")
        if payment.get("id") != req.razorpay_payment_id or payment.get("order_id") != order.razorpay_order_id:
            raise HTTPException(400, "Payment mismatch")
        validate_amount(order, payment)
        if payment.get("status") == "captured":
            _mark_paid(db, order, payment["id"], source="client_verify")
        elif payment.get("status") == "failed":
            _mark_failed(db, order, source="client_verify")
        db.refresh(order)
    return _out(db, order)


@router.post("/api/orders/{order_id}/decline", response_model=DeclineResponse)
def decline_order(order_id: str, db: Session = Depends(get_db), session_id: str = Depends(buyer_id)):
    order = _lookup(db, order_id, session_id)
    if order.status == "paid":
        return DeclineResponse(message="This order is already paid.")
    # Browser failure signals only provide guidance. Signed events determine status.
    return DeclineResponse(**handle_payment_failure(db, order, record=False))


@router.get("/api/orders/{order_id}", response_model=OrderOut)
def get_order(order_id: str, db: Session = Depends(get_db), session_id: str = Depends(buyer_id)):
    return _out(db, _lookup(db, order_id, session_id))
