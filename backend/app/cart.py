"""One persistent cart per buyer. Browser and agent mutations share this code."""
import hashlib
import json
import uuid

from fastapi import HTTPException
from sqlalchemy import text

from app import ai_control
from app.inventory import available
from app.activity import record
from app.models import Cart, CartChange, CartItem, CartPrice, Product, User


def lock_buyer(db, user):
    db.rollback()
    if db.get_bind().dialect.name == "sqlite":
        db.execute(text("BEGIN IMMEDIATE"))
    if not db.query(User).filter_by(id=user, role="customer").with_for_update().first():
        raise HTTPException(403, "Customer account required")


def version(revision, products, quantities):
    snapshot = [(p.id, p.price_inr, quantities[p.id]) for p in products]
    return hashlib.sha256(json.dumps([revision, snapshot]).encode()).hexdigest()


def view(db, user):
    rows = (db.query(Cart, CartItem, Product).join(CartItem, Cart.user_id == CartItem.user_id)
            .join(Product, Product.id == CartItem.product_id).filter(Cart.user_id == user)
            .order_by(Product.id).all())
    products = [p for _, _, p in rows]
    quantities = {p.id: line.quantity for _, line, p in rows}
    stock = available(db, products)
    prices = dict(db.query(CartPrice.product_id, CartPrice.price_inr).filter_by(user_id=user).all())
    items = [dict(product_id=p.id, name=p.name, quantity=qty, price_inr=p.price_inr,
                  saved_price_inr=prices.get(p.id),
                  subtotal_inr=p.price_inr * qty, available=stock[p.id])
             for p in products for qty in [quantities[p.id]]]
    return dict(items=items, total_inr=sum(i["subtotal_inr"] for i in items),
                version=version(rows[0][0].revision, products, quantities) if rows else None)


def empty(db, cart):
    db.query(CartPrice).filter_by(user_id=cart.user_id).delete()
    db.query(CartItem).filter_by(user_id=cart.user_id).delete()
    cart.revision = uuid.uuid4().hex


def change(db, user, action, pid=None, quantity=1, key=None, *, ai=False):
    lock_buyer(db, user)
    if ai:
        ai_control.enforce(db, user)
    operation = json.dumps([action, pid, quantity])
    if key:
        prior = db.get(CartChange, (user, key))
        if prior:
            if prior.operation != operation:
                raise HTTPException(409, "Cart request key already used")
            return view(db, user)
    cart = db.get(Cart, user)
    if not cart:
        cart = Cart(user_id=user, revision=uuid.uuid4().hex)
        db.add(cart)
        db.flush()
    if action == "clear":
        empty(db, cart)
    else:
        if not isinstance(pid, str) or not pid:
            raise HTTPException(422, "Choose a product")
        product = db.get(Product, pid)
        if not product:
            raise HTTPException(404, "Product not found")
        line = db.get(CartItem, (user, pid))
        if action in ("remove_from_cart", "update_quantity") and not line:
            raise HTTPException(404, "Item is not in your cart")
        if action == "remove_from_cart":
            db.delete(line)
            db.query(CartPrice).filter_by(user_id=user, product_id=pid).delete()
        else:
            if type(quantity) is not int or not 1 <= quantity <= 99:
                raise HTTPException(422, "Quantity must be a whole number from 1 to 99")
            if action == "add_to_cart" and line:
                quantity += line.quantity
            if quantity > 99 or quantity > available(db, [product])[pid]:
                raise HTTPException(409, "Requested quantity unavailable")
            if not line:
                line = CartItem(user_id=user, product_id=pid)
                db.add(line)
            if not db.get(CartPrice, (user, pid)):
                db.add(CartPrice(user_id=user, product_id=pid, price_inr=product.price_inr))
            line.quantity = quantity
        cart.revision = uuid.uuid4().hex
    if key:
        db.add(CartChange(user_id=user, request_key=key, operation=operation))
    record(db, user, action, pid)
    db.flush()
    result = view(db, user)
    db.commit()
    return result
