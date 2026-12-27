"""Razorpay order creation, amount conversion and signature verification."""

import razorpay

from app.config import RAZORPAY_KEY_ID, RAZORPAY_KEY_SECRET

client = razorpay.Client(auth=(RAZORPAY_KEY_ID, RAZORPAY_KEY_SECRET))


def amount_in_paise(amount_inr: int) -> int:
    return amount_inr * 100


def create_razorpay_order(amount_inr: int, product_id: str, session_id: str, local_id: str) -> dict:
    amount_paise = amount_in_paise(amount_inr)
    return client.order.create(
        {
            "amount": amount_paise,
            "currency": "INR",
            "receipt": local_id,
            "notes": {"product_id": product_id, "session_id": session_id},
        }
    )


def verify_payment_signature(
    razorpay_order_id: str, razorpay_payment_id: str, razorpay_signature: str
) -> bool:
    try:
        client.utility.verify_payment_signature(
            {
                "razorpay_order_id": razorpay_order_id,
                "razorpay_payment_id": razorpay_payment_id,
                "razorpay_signature": razorpay_signature,
            }
        )
        return True
    except razorpay.errors.SignatureVerificationError:
        return False
