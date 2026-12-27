"""Failure handling (plan section 7). Runs whenever a payment fails, regardless
of source (webhook or client-side decline) — checks whether the product is ALSO
out of stock right now (a real race: stock can drop between order creation and
payment completion) and gives a smarter recovery message than a bare retry
prompt when it is."""

import json

from sqlalchemy.orm import Session

from app.audit import log_audit
from app.models import Order, Product
from app.inventory import available, lines


def find_alternative(db: Session, category: str, price_inr: int, exclude_product_id: str, tolerance: float = 0.15) -> Product | None:
    low = price_inr * (1 - tolerance)
    high = price_inr * (1 + tolerance)
    candidates = (
        db.query(Product)
        .filter(
            Product.category == category,
            Product.id != exclude_product_id,
            Product.stock > 0,
            Product.price_inr >= low,
            Product.price_inr <= high,
        )
        .order_by(Product.price_inr)
        .all()
    )
    stock = available(db, candidates)
    return next((p for p in candidates if stock[p.id] > 0), None)


def _product_summary(db, p: Product) -> dict:
    return {"id": p.id, "name": p.name, "price_inr": p.price_inr, "stock": available(db, [p])[p.id], "tags": json.loads(p.tags) if p.tags else []}


def handle_payment_failure(db: Session, order: Order, *, record: bool = True) -> dict:
    quantities = {i.product_id: i.quantity for i in lines(db, order.id)} or {order.product_id: 1}
    products = db.query(Product).filter(Product.id.in_(quantities)).all()
    stock = available(db, products, exclude=order.id)
    product = next((p for p in products if stock[p.id] < quantities[p.id]), None)
    if product:
        alt = find_alternative(db, product.category, product.price_inr, exclude_product_id=product.id)
        if record:
            log_audit(db, order.session_id, "failure_handled", {
                "order_id": order.id,
                "cause": "out_of_stock",
                "action": "suggested_alternative" if alt else "no_alternative_available",
                "alternative_id": alt.id if alt else None,
            })
        if alt:
            message = f"That item is out of stock — here's a similar option near the original price: {alt.name} (₹{alt.price_inr})."
        else:
            message = "That item is out of stock and no close alternative was found."
        return {"message": message, "alternative": _product_summary(db, alt) if alt else None}

    if record:
        log_audit(db, order.session_id, "failure_handled", {
            "order_id": order.id, "cause": "payment_declined", "action": "retry_prompt",
        })
    return {"message": "Payment didn't go through — want to try a different card or method?", "alternative": None}
