import json

from fastapi import APIRouter, Header, HTTPException, Request

import razorpay
from app.config import RAZORPAY_WEBHOOK_SECRET
from app.database import SessionLocal
from app.models import Order
from app.razorpay_client import client as rzp_client
from app.routers.orders import _mark_failed, _mark_paid, validate_amount

router = APIRouter(tags=["webhooks"])


@router.post("/api/webhooks/razorpay")
async def razorpay_webhook(request: Request, x_razorpay_signature: str = Header(None)):
    if not RAZORPAY_WEBHOOK_SECRET:
        raise HTTPException(503, "Webhook secret not configured")
    raw_body = await request.body()
    if not x_razorpay_signature:
        raise HTTPException(status_code=400, detail="missing signature header")

    try:
        rzp_client.utility.verify_webhook_signature(
            raw_body.decode("utf-8"), x_razorpay_signature, RAZORPAY_WEBHOOK_SECRET
        )
    except (razorpay.errors.SignatureVerificationError, UnicodeDecodeError):
        raise HTTPException(status_code=400, detail="invalid webhook signature")

    try:
        payload = json.loads(raw_body)
        event = payload["event"]
        if event not in {"payment.captured", "payment.failed", "order.paid"}:
            return {"status": "ok"}
        data = payload["payload"]
        payment = data.get("payment", {}).get("entity", {})
        if event == "order.paid":
            entity = data["order"]["entity"]
            provider_id = entity["id"]
            if payment and payment["order_id"] != provider_id:
                raise HTTPException(400, "Mismatched event IDs")
        else:
            entity = payment
            provider_id = payment["order_id"]
            if not payment["id"]:
                raise ValueError
        if event == "order.paid" and entity.get("status") != "paid":
            raise ValueError
        if payment:
            expected = "failed" if event == "payment.failed" else "captured"
            if payment.get("status") != expected or not isinstance(payment["id"], str) or not payment["id"]:
                raise ValueError
        if not isinstance(provider_id, str) or not provider_id:
            raise ValueError
    except (KeyError, ValueError, TypeError, AttributeError) as exc:
        raise HTTPException(400, "Malformed payment event") from exc

    with SessionLocal() as db:
        order = db.query(Order).filter_by(razorpay_order_id=provider_id).first()
        if not order:
            # An event can arrive before creation commits. Ask for redelivery.
            raise HTTPException(503, "Order not available yet")
        validate_amount(order, entity)
        if payment:
            validate_amount(order, payment)
        if event == "payment.failed":
            _mark_failed(db, order, source="webhook")
        else:
            _mark_paid(db, order, payment.get("id"), source="webhook")
    return {"status": "ok"}
