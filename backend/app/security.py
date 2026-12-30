"""Explainable checkout risk. Only server-owned purchase and security state is used."""
from datetime import timedelta
import json
from math import log1p
from statistics import median
import uuid

from argon2.exceptions import VerifyMismatchError
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app import inventory
from app.auth import buyer_id, hasher, staff
from app.audit import log_audit
from app.database import get_db
from app.models import Order, PurchaseIntent, SecurityEvent as Event, User

router = APIRouter(tags=["security"])
CHALLENGE = 60
WINDOW = timedelta(minutes=10)
MAX_FAILURES = 3


def signal(db, user, channel, kind, reason, amount=None):
    db.add(Event(id=str(uuid.uuid4()), user_id=user, channel=channel, kind=kind,
                 amount_inr=amount, score=0, evidence=json.dumps({"reasons":[reason]}),
                 created_at=inventory.now()))


def unusual(amount, history):
    """One-dimensional 3-nearest-neighbor novelty, calibrated by leave-one-out distances."""
    if len(history) < 8:
        return False
    values = [log1p(value) for value in history]

    def distance(x, others):
        return sorted(abs(x-y) for y in others)[2]

    distances = sorted(distance(x, values[:i]+values[i+1:]) for i, x in enumerate(values))
    # Floor avoids treating tiny changes in a nearly constant basket as unusual.
    return distance(log1p(amount), values) > max(.40, distances[int(.9*(len(values)-1))])


def evaluate(db, intent, channel, now):
    user, amount = intent.session_id, intent.amount_inr
    history = [value for value, in db.query(Order.amount_inr).filter(
        Order.session_id == user, Order.status == "paid", Order.amount_inr > 0,
        Order.created_at >= now - timedelta(days=90), Order.created_at <= now
    ).order_by(Order.created_at.desc(), Order.id).limit(80)]
    events = db.query(Event).filter(Event.user_id == user, Event.created_at >= now-WINDOW)
    attempts = 1 + events.filter(Event.kind == "checkout", Event.id != intent.id,
                                 Event.created_at >= now-timedelta(minutes=2)).count()
    failures = events.filter(Event.kind == "payment_failed").count()
    changed = events.filter(Event.kind == "limits_relaxed", Event.channel.in_(("overall",channel))).first()
    typical = median(history) if len(history) >= 5 else None
    score, reasons = 0, []
    if typical and amount >= 1.75 * typical and amount - typical >= 500:
        score += 65 if amount >= 3 * typical and amount - typical >= 1000 else 30
        reasons.append(f"This amount is above the recent median of ₹{typical:,.0f}")
        if unusual(amount, history):
            score += 30
            reasons.append("Few past purchases were close to this amount")
    if attempts >= 4:
        score += 65 if attempts >= 6 else 35
        reasons.append(f"{attempts} checkout attempts in two minutes")
    if failures >= 2:
        score += 65 if failures >= 3 else 35
        reasons.append(f"{failures} confirmed payment failures in ten minutes")
    if changed:
        score += 25
        reasons.append("Spending permissions recently increased")
    evidence = dict(reasons=reasons, paid_samples=len(history), median_inr=typical,
                    attempts_2m=attempts, failed_payments_10m=failures)
    return min(100, score), evidence


def assess(db, intent, ai, now):
    # Caller holds the buyer lock. One row per intent, even on retry or approval.
    channel = "ai" if ai else "manual"
    check = db.get(Event, intent.id)
    score, evidence = evaluate(db, intent, channel, now)
    if not check:
        check = Event(id=intent.id, kind="checkout", user_id=intent.session_id, channel=channel,
                      amount_inr=intent.amount_inr, created_at=now, score=-1)
        db.add(check)
    # Escalate on new signals but never downgrade an existing challenge.
    if score > check.score:
        check.score = score
        check.evidence = json.dumps(evidence)
        if score:
            log_audit(db, intent.session_id, "checkout_risk", dict(
                intent_id=intent.id, score=score, reasons=evidence["reasons"],
                verification_required=score >= CHALLENGE), commit=False)
    return check


def check_retries(db, user):
    if db.query(Event).filter(Event.user_id == user, Event.kind == "verification_failed",
                              Event.created_at >= inventory.now()-WINDOW).count() >= MAX_FAILURES:
        db.commit()
        raise HTTPException(429, "Verification paused. Wait ten minutes before trying again.")


def verify(db, check, password):
    if check.score < CHALLENGE:
        return
    user = check.user_id
    check_retries(db, user)
    if not password:
        db.commit()
        raise HTTPException(403, "Confirm your account password to approve this purchase.")
    try:
        hasher.verify(db.get(User, user).password_hash, password.get_secret_value())
    except VerifyMismatchError:
        signal(db, user, check.channel, "verification_failed", "Purchase password check failed", check.amount_inr)
        log_audit(db, user, "purchase_verification_failed", {"intent_id":check.id})
        raise HTTPException(403, "Incorrect account password.") from None
    check.verified_at = inventory.now()
    log_audit(db, user, "purchase_verified", {"intent_id":check.id}, commit=False)


def alerts(db, user=None):
    query = (db.query(Event, PurchaseIntent.status).outerjoin(PurchaseIntent, Event.id == PurchaseIntent.id)
             .filter(Event.created_at >= inventory.now()-timedelta(days=30),
                     (Event.kind != "checkout") | (Event.score > 0)))
    if user is not None:
        query = query.filter(Event.user_id == user)
    result = []
    for event, status in query.order_by(Event.created_at.desc(), Event.id).limit(50):
        row = dict(kind=event.kind, channel=event.channel, amount_inr=event.amount_inr,
                   time=event.created_at.isoformat()+"Z", score=event.score,
                   verification_required=event.score >= CHALLENGE, verified=bool(event.verified_at),
                   status=status, **json.loads(event.evidence))
        if user is None:
            row.update(buyer=event.user_id, reference=event.id)
        result.append(row)
    return result


@router.get("/api/me/security")
def mine(db: Session = Depends(get_db), user: str = Depends(buyer_id)):
    return alerts(db, user)


@router.get("/api/analytics/security", dependencies=[Depends(staff)])
def investigate(db: Session = Depends(get_db)):
    return alerts(db)
