"""Buyer storefront recommendations. Only public product text enters the encoder."""
import json
import logging
from collections import Counter
from math import isfinite

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from app import activity, guardrails, inventory
from app.auth import buyer_id
from app.cart import lock_buyer
from app.database import get_db
from app.embeddings import encode
from app.models import ActivityEvent as Event, ActivityProfile, CartItem, Product
from app.search import document

router = APIRouter(prefix="/api/me/recommendations", tags=["recommendations"])
WEIGHTS = {"search": .6, "ai_search": .4, "open": 2, "add_to_cart": 6,
           "remove_from_cart": -4, "purchase": 9, "engagement": 1}
HALF_LIFE_DAYS = 7
SIZE = 3


def signals(db, user, now):
    # Keep the three newest observations per product and type. Repeated refreshes
    # cannot drown out stronger signals. Impressions never imply preference.
    rows = (db.query(Event.product_id, Event.kind, Event.seconds, Event.created_at,
                     func.row_number().over(partition_by=(Event.product_id, Event.kind),
                                            order_by=(Event.created_at.desc(), Event.event_id)).label("n"))
            .filter(Event.user_id == user, Event.created_at > now - activity.WINDOW,
                    Event.product_id.isnot(None), Event.kind.in_([*WEIGHTS, "dismiss"]))
            .subquery())
    scores = Counter()
    recent, purchased, hidden = [], set(), set()
    for pid, kind, seconds, when, n in (db.query(rows).filter(rows.c.n <= 3)
                                      .order_by(rows.c.created_at.desc(), rows.c.product_id)):
        if kind == "dismiss":
            hidden.add(pid)
            continue
        if kind == "open" and n == 1:
            recent.append(pid)
        if kind == "purchase":
            purchased.add(pid)
        weight = min(seconds / 30, 2) if kind == "engagement" else WEIGHTS[kind]
        age = (now - when).total_seconds() / 86400
        scores[pid] += weight * 2 ** (-age / HALF_LIFE_DAYS) / n
    return scores, recent, purchased, hidden


def vectors(items):
    try:
        return {p.id: encode(document(p)) for p in items}
    except Exception:
        # Optional ONNX inference can fail even after a successful model load.
        logging.getLogger(__name__).warning("Recommendations using category and tag fallback")
        return {}


def affinity(product, source, tags, embeddings):
    if product.id == source.id:
        return 1.
    left, right = tags[product.id], tags[source.id]
    overlap = len(left & right) / max(1, len(left | right))
    semantic = 0.
    if embeddings:
        cosine = sum(a*b for a, b in zip(embeddings[product.id], embeddings[source.id]))
        if isfinite(cosine):
            semantic = max(0., min(1., cosine))
    return .32 * (product.category == source.category) + .28 * overlap + .40 * semantic


def rank(candidates, seeds):
    items = {p.id: p for p in candidates + [s for s, _ in seeds]}
    tags = {pid: set(json.loads(p.tags or "[]")) for pid, p in items.items()}
    embeddings = vectors(items.values()) if candidates and seeds else {}
    ranked = []
    for p in candidates:
        contributions = [(weight * affinity(p, s, tags, embeddings), s) for s, weight in seeds]
        best, source = max(contributions, key=lambda pair: pair[0], default=(0, None))
        score = sum(value for value, _ in contributions)
        if not source or best < .12 * seeds[0][1]:
            reason = "In stock · within your limits"
        elif source.id == p.id:
            reason = "From your recent activity"
        else:
            reason = f"Related to {source.name}"
        ranked.append((score, p, reason))
    ranked.sort(key=lambda row: (-row[0], row[1].price_inr, row[1].id))
    if not seeds:
        # Show an affordable option from each category before repeating a category.
        first = {}
        for _, p, _ in ranked:
            first.setdefault(p.category, p.id)
        ranked.sort(key=lambda row: row[1].id != first[row[1].category])
    return ranked


@router.get("")
def recommend(similar_to: str | None = Query(None, min_length=1, max_length=128),
              db: Session = Depends(get_db), user: str = Depends(buyer_id)):
    profile = db.get(ActivityProfile, user)
    enabled = bool(profile and profile.enabled)
    scores, recent, purchased, hidden = signals(db, user, inventory.now()) if enabled else ({}, [], set(), set())
    products = {p.id: p for p in db.query(Product)}
    settings, effective, _ = guardrails.policies(db, user)
    spent = guardrails.usage(db, user)
    stock = inventory.available(db, products.values())
    in_cart = {pid for pid, in db.query(CartItem.product_id).filter_by(user_id=user)}
    blocked = effective["manual"]["blocked_categories"]
    eligible = {}
    for pid, p in products.items():
        if pid in hidden or stock[pid] < 1:
            continue
        decision = guardrails.basket_decision(settings, effective, spent, "manual", [p], p.price_inr)
        if decision["allowed"]:
            eligible[pid] = decision["allowed"] == "needs_confirmation"

    def card(pid, reason):
        p = products[pid]
        return dict(id=pid, name=p.name, price_inr=p.price_inr, category=p.category,
                    reason=reason, confirmation=eligible[pid])

    if similar_to:
        if similar_to not in products:
            raise HTTPException(404, "Unknown product")
        seeds = [(products[similar_to], 1.)]
    else:
        seeds = [(products[pid], weight) for pid, weight in sorted(scores.items(), key=lambda x: (-x[1], x[0]))
                 if weight > 0 and pid in products and pid not in hidden and products[pid].category not in blocked][:8]
    candidates = [products[pid] for pid in eligible
                  if pid != similar_to and pid not in purchased and pid not in in_cart]
    ranked = rank(candidates, seeds)
    if similar_to:
        ranked = [row for row in ranked if row[0] >= .25]
    return dict(mode="similar" if similar_to else "personalized" if seeds else "discover",
                revision=profile.revision if enabled else None,
                items=[card(p.id, reason) for _, p, reason in ranked[:SIZE]],
                recent=[card(pid, "Recently viewed") for pid in recent if pid in eligible][:SIZE],
                hidden=[dict(id=pid, name=products[pid].name) for pid in sorted(hidden) if pid in products])


class Feedback(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    revision: str = Field(min_length=32, max_length=32)
    product_id: str = Field(min_length=1, max_length=128)
    hidden: bool


@router.put("/feedback")
def feedback(body: Feedback, db: Session = Depends(get_db), user: str = Depends(buyer_id)):
    lock_buyer(db, user)
    profile = activity.locked(db, user)
    if not profile or not profile.enabled or profile.revision != body.revision:
        raise HTTPException(409, "Refresh your activity settings")
    if not db.get(Product, body.product_id):
        raise HTTPException(404, "Unknown product")
    events = db.query(Event).filter_by(user_id=user, product_id=body.product_id, kind="dismiss")
    if not body.hidden:
        events.delete()
    elif not events.filter(Event.created_at > inventory.now() - activity.WINDOW).first():
        activity.append(db, profile, "dismiss", body.product_id)
    db.commit()
    return {"hidden": body.hidden}
