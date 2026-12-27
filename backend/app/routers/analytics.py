"""Merchant reporting. Orders are grouped by creation day in UTC and current state."""
import csv
import io
import json
from datetime import date, datetime, time, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse
from sqlalchemy import case, func, or_
from sqlalchemy.orm import Session

from app import inventory, live
from app.auth import staff
from app.database import get_db
from app.models import AuditLog, Order, Product, PurchaseIntent, Reservation, SearchHit

router = APIRouter(prefix="/api/analytics", tags=["merchant analytics"])


@router.get("/stream")
def stream(request: Request):
    live.authorize(request)
    return StreamingResponse(live.updates(request), media_type="text/event-stream",
                             headers={"X-Accel-Buffering": "no"})


def window(start: date | None = None, end: date | None = None):
    end = end or inventory.now().date()
    if end == date.max or end < date(1970, 1, 1):
        raise HTTPException(422, "Invalid end date")
    start = start or end - timedelta(days=29)
    if not 0 <= (end - start).days < 366:
        raise HTTPException(422, "Select 1 to 366 consecutive days")
    return datetime.combine(start, time.min), datetime.combine(end + timedelta(days=1), time.min)


def period(column, bounds):
    return (column >= bounds[0]) & (column < bounds[1])


def source():
    return case((PurchaseIntent.request_key.like(Order.session_id + ":chat:%"), "AI"),
                (PurchaseIntent.request_key.like(Order.session_id + ":cart:%"), "Cart"),
                (PurchaseIntent.id.is_(None), "Legacy"), else_="Direct")


def transactions(db, bounds, order_id):
    q = (db.query(Order, source().label("source"), Reservation.status.label("hold"))
         .outerjoin(PurchaseIntent, Order.id == PurchaseIntent.id)
         .outerjoin(Reservation, Order.id == Reservation.order_id)
         .filter(period(Order.created_at, bounds)))
    key = order_id.strip()
    if key:
        q = q.filter(or_(*(column.contains(key, autoescape=True) for column in
                           (Order.id, Order.razorpay_order_id, Order.razorpay_payment_id))))
    return q.order_by(Order.created_at.desc(), Order.id.desc())


def transaction(row):
    order, origin, hold = row
    return dict(id=order.id, provider_id=order.razorpay_order_id, payment_id=order.razorpay_payment_id,
                created=order.created_at.isoformat()+"Z", amount=order.amount_inr, status=order.status,
                source=origin, review=hold == "review", session=order.session_id)


def sales(db, bounds):
    series = {(bounds[0] + timedelta(days=i)).date().isoformat(): 0
              for i in range((bounds[1] - bounds[0]).days)}
    ai_count = func.sum(case((source() == "AI", 1), else_=0))
    rows = (db.query(func.date(Order.created_at), Order.status, ai_count, func.count(Order.id),
                     func.sum(Order.amount_inr)).outerjoin(PurchaseIntent, Order.id == PurchaseIntent.id)
            .filter(period(Order.created_at, bounds))
            .group_by(func.date(Order.created_at), Order.status))
    total = paid = failed = ai = 0
    for day, status, via_agent, count, amount in rows:
        total += count
        ai += via_agent
        if status == "paid":
            paid += count
            series[str(day)] += amount
        elif status == "failed":
            failed += count
    revenue = sum(series.values())
    return dict(revenue=revenue, orders=total, paid=paid, failed=failed, ai=ai,
                conversion=round(100 * paid / total, 1) if total else None,
                average=round(revenue / paid, 2) if paid else None,
                days=[dict(day=k, revenue=v) for k, v in series.items()])


@router.get("", dependencies=[Depends(staff)])
def overview(bounds=Depends(window), order_id: str = Query("", max_length=128),
             page: int = Query(1, ge=1, le=1000000), db: Session = Depends(get_db)):
    result = sales(db, bounds)
    # A rejection counts once per evaluated check, including repeat checks.
    checks = db.query(AuditLog.detail).filter(AuditLog.event_type == "guardrail_check",
                                              period(AuditLog.created_at, bounds))
    blocked = 0
    for detail, in checks.yield_per(500):
        try:
            blocked += json.loads(detail).get("allowed") is False
        except (ValueError, AttributeError):
            continue
    hits = (db.query(SearchHit.product_id, func.count(SearchHit.id)).filter(period(SearchHit.created_at, bounds))
            .group_by(SearchHit.product_id).order_by(func.count(SearchHit.id).desc(), SearchHit.product_id).limit(5))
    products = db.query(Product).all()
    names = {p.id:p.name for p in products}
    top = [dict(id=pid, name=names.get(pid, pid), count=n) for pid, n in hits]
    now = inventory.now()
    expiry = db.query(func.min(Reservation.expires_at)).filter(
        Reservation.status == "held", Reservation.expires_at > now).scalar()
    stock = inventory.available(db, products)
    low = [dict(id=pid, name=names[pid], available=qty)
           for pid, qty in sorted(stock.items(), key=lambda pair:(pair[1], pair[0])) if qty <= 5]
    q = transactions(db, bounds, order_id)
    count = q.order_by(None).count()
    size = 10
    page = min(page, max(1, (count + size - 1)//size))
    return dict(**result, blocked=blocked, top=top, low=low, matches=count, page=page,
                next_expiry_ms=int((expiry-now).total_seconds()*1000) if expiry else None,
                transactions=[transaction(row) for row in q.offset((page-1)*size).limit(size)])


def cell(value):
    # Prevent spreadsheet software interpreting identifiers as formulas.
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


@router.get("/export", dependencies=[Depends(staff)])
def export(bounds=Depends(window), order_id: str = Query("", max_length=128), db: Session = Depends(get_db)):
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(["Order ID","Razorpay order ID","Payment ID","Created UTC","Amount INR",
                     "Status","Source","Inventory review"])
    for row in transactions(db, bounds, order_id).yield_per(500):
        item = transaction(row)
        writer.writerow([cell(item[key]) for key in
                         ("id","provider_id","payment_id","created","amount","status","source","review")])
    return Response(output.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="trustrail-transactions.csv"'})
