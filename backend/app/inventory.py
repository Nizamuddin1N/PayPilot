"""Physical stock changes only on verified capture. Expiry is effective on every read."""
from datetime import datetime, timedelta, timezone

from sqlalchemy import func

from app.audit import log_audit
from app.models import OrderItem, Product, Reservation


def now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def lines(db, order_id):
    return db.query(OrderItem).filter_by(order_id=order_id).order_by(OrderItem.product_id).all()


def available(db, products, exclude=None):
    stock = {p.id: p.stock for p in products}
    query = (db.query(OrderItem.product_id, func.sum(OrderItem.quantity))
             .join(Reservation, Reservation.order_id == OrderItem.order_id)
             .filter(OrderItem.product_id.in_(stock), Reservation.status == "held",
                     Reservation.expires_at > now()))
    if exclude:
        query = query.filter(Reservation.order_id != exclude)
    for pid, held in query.group_by(OrderItem.product_id):
        stock[pid] = max(0, stock[pid] - held)
    return stock


def locked_products(db, quantities):
    # Every checkout and capture locks the same rows in the same order.
    return (db.query(Product).filter(Product.id.in_(quantities)).order_by(Product.id)
            .populate_existing().with_for_update().all())


def reserve(db, order, quantities):
    db.flush()
    hold = Reservation(order_id=order.id, expires_at=now() + timedelta(minutes=10), status="held")
    db.add(hold)
    log_audit(db, order.session_id, "inventory_reserved",
              {"order_id": order.id, "quantities": quantities, "expires_at": hold.expires_at.isoformat()+"Z"},
              commit=False)
    return hold


def state(hold):
    if hold and hold.status == "held" and hold.expires_at <= now():
        return "expired"
    return hold.status if hold else None


def release(db, order):
    hold = db.get(Reservation, order.id)
    if hold and hold.status == "held":
        hold.status = "released"
        db.flush()
        log_audit(db, order.session_id, "inventory_released", {"order_id": order.id}, commit=False)


def capture(db, order):
    # The caller won a conditional paid transition. Never take another order's units.
    hold = db.get(Reservation, order.id)
    quantities = {line.product_id: line.quantity for line in lines(db, order.id)}
    if not quantities:  # Orders created before Phase 4
        quantities = {order.product_id: 1}
    products = locked_products(db, quantities)
    free = available(db, products, exclude=order.id)
    shortage = [pid for pid, qty in quantities.items() if free.get(pid, 0) < qty]
    if shortage:
        if hold:
            hold.status = "review"
        log_audit(db, order.session_id, "inventory_review_required",
                  {"order_id": order.id, "shortage": shortage}, commit=False)
        return
    for product in products:
        product.stock -= quantities[product.id]
    if hold:
        hold.status = "consumed"
    log_audit(db, order.session_id, "inventory_consumed",
              {"order_id": order.id, "quantities": quantities}, commit=False)
