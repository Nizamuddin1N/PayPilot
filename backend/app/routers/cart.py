import uuid

from fastapi import APIRouter, Depends, Header
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app import ai_control, cart, inventory
from app.auth import buyer_id
from app.database import get_db
from app.models import Order, PurchaseIntent, Reservation
from app.purchases import checkout_data, item_data, start_purchase
from app.schemas import ApprovalOut, ChatOrder

router = APIRouter(prefix="/api/cart", tags=["cart"])


class Quantity(BaseModel):
    model_config = ConfigDict(extra="forbid")
    quantity: int = Field(strict=True, ge=1, le=99)


class Addition(Quantity):
    product_id: str = Field(min_length=1, max_length=128)


class Checkout(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: str = Field(pattern="^[0-9a-f]{64}$")


@router.get("")
def view(db: Session = Depends(get_db), user: str = Depends(buyer_id)):
    return cart.view(db, user)


@router.get("/open-checkouts", response_model=list[ChatOrder])
def open_checkouts(db: Session = Depends(get_db), user: str = Depends(buyer_id)):
    pairs = (db.query(Order, Reservation).join(Reservation, Reservation.order_id == Order.id)
             .filter(Order.session_id == user, Order.status == "created",
                     Reservation.status == "held", Reservation.expires_at > inventory.now())
             .order_by(Reservation.expires_at))
    if not ai_control.state(db, user)["enabled"]:
        pairs = pairs.filter(~Order.id.in_(db.query(PurchaseIntent.id).filter(
            PurchaseIntent.session_id == user, ai_control.ai_key(user))))
    return [checkout_data(order, item_data(inventory.lines(db, order.id)), hold)
            for order, hold in pairs]


@router.post("/items")
def add(body: Addition, db: Session = Depends(get_db), user: str = Depends(buyer_id),
        idempotency_key: str | None = Header(None, max_length=128)):
    return cart.change(db, user, "add_to_cart", body.product_id, body.quantity, idempotency_key)


@router.patch("/items/{product_id}")
def update(product_id: str, body: Quantity, db: Session = Depends(get_db), user: str = Depends(buyer_id)):
    return cart.change(db, user, "update_quantity", product_id, body.quantity)


@router.delete("/items/{product_id}")
def remove(product_id: str, db: Session = Depends(get_db), user: str = Depends(buyer_id)):
    return cart.change(db, user, "remove_from_cart", product_id)


@router.delete("")
def clear(db: Session = Depends(get_db), user: str = Depends(buyer_id)):
    return cart.change(db, user, "clear")


@router.post("/checkout", response_model=ChatOrder | ApprovalOut)
def checkout(body: Checkout, db: Session = Depends(get_db), user: str = Depends(buyer_id),
             idempotency_key: str | None = Header(None, max_length=128)):
    return start_purchase(db, user, "", "cart:" + (idempotency_key or str(uuid.uuid4())),
                          cart_version=body.version, ai=False)
