"""Review expired basket reservations. Never reuse an expired checkout."""
from datetime import timedelta
from typing import Literal
import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app import activity, cart, inventory
from app.auth import buyer_id
from app.database import get_db
from app.models import Cart, CartItem, CartPrice, Order, OrderItem, RecoveredCart, Reservation, Product
from app.razorpay_client import client

router = APIRouter(prefix="/api/cart/recovery", tags=["cart"])


def expired(db, user):
    timestamp = inventory.now()
    return (db.query(Order).join(Reservation, Reservation.order_id == Order.id)
            .filter(Order.session_id == user, Order.status == "created",
                    Reservation.status == "held", Reservation.expires_at <= timestamp,
                    Reservation.expires_at > timestamp - timedelta(days=30),
                    Order.id.in_(db.query(OrderItem.order_id).filter(OrderItem.cart_version.isnot(None))),
                    ~Order.id.in_(db.query(RecoveredCart.order_id))))


def review(db, order, lock=False):
    lines = inventory.lines(db, order.id)
    qty = {item.product_id: item.quantity for item in lines}
    products = (inventory.locked_products(db, qty) if lock else
                db.query(Product).filter(Product.id.in_(qty)).order_by(Product.id).all())
    free = inventory.available(db, products)
    original = {item.product_id: item.price_inr for item in lines}
    return dict(order_id=order.id, version=cart.version(order.id, products, qty),
                available=bool(products) and len(products) == len(lines)
                and all(free[pid] >= amount for pid, amount in qty.items()),
                items=[dict(product_id=p.id, name=p.name, quantity=qty[p.id], price_inr=p.price_inr,
                            saved_price_inr=original[p.id], available=free[p.id]) for p in products])


@router.get("")
def recovery(db: Session = Depends(get_db), user: str = Depends(buyer_id)):
    basket = cart.view(db, user)
    orders = expired(db, user).order_by(Reservation.expires_at.desc()).limit(3).all()
    return dict(count=sum(item["quantity"] for item in basket["items"]),
                expired=[review(db, order) for order in orders])


class Choice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["restore", "dismiss"]
    version: str = Field(pattern="^[0-9a-f]{64}$")


@router.post("/{order_id}")
def recover(order_id: str, body: Choice, db: Session = Depends(get_db), user: str = Depends(buyer_id)):
    if body.action == "restore":
        order = expired(db, user).filter(Order.id == order_id).first()
        if not order:
            raise HTTPException(404, "No expired checkout to restore")
        provider = order.razorpay_order_id
        amount = order.amount_inr * 100
        db.rollback()  # do not hold a database connection during the provider call
        try:
            remote = client.order.fetch(provider)
        except Exception:
            raise HTTPException(503, "Could not verify payment status. Try again later.") from None
        if (not isinstance(remote, dict) or remote.get("id") != provider or remote.get("status") != "created"
                or remote.get("amount_paid") != 0 or remote.get("currency") != "INR" or remote.get("amount") != amount):
            raise HTTPException(409, "Check the previous payment with the merchant before retrying.")

    cart.lock_buyer(db, user)
    order = expired(db, user).filter(Order.id == order_id).with_for_update().first()
    if not order:
        raise HTTPException(404, "No expired checkout to restore")
    if body.action == "restore":
        if db.query(CartItem).filter_by(user_id=user).first():
            raise HTTPException(409, "Your current cart has items. Review them first.")
        current = review(db, order, lock=True)
        if not current["available"] or current["version"] != body.version:
            raise HTTPException(409, "Price or stock changed. Reopen your cart to review.")
        basket = db.get(Cart, user)
        if not basket:
            basket = Cart(user_id=user)
            db.add(basket)
        basket.revision = uuid.uuid4().hex
        db.flush()
        for item in current["items"]:
            pid = item["product_id"]
            db.add(CartItem(user_id=user, product_id=pid, quantity=item["quantity"]))
            db.add(CartPrice(user_id=user, product_id=pid, price_inr=item["price_inr"]))
            activity.record(db, user, "add_to_cart", pid)
    db.add(RecoveredCart(order_id=order_id, action=body.action))
    db.commit()
    return cart.view(db, user)
