"""Opt-in activity journal. Each profile doubles as a durable, coalescing work item."""
import asyncio
import json
import logging
import uuid
from datetime import timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, UUID4, model_validator
from sqlalchemy import func, text
from sqlalchemy.orm import Session

from app.auth import buyer_id
from app.database import SessionLocal, get_db
from app.inventory import now
from app.models import ActivityEvent as Event, ActivityProfile as Profile, Product

router = APIRouter(prefix="/api/me/activity", tags=["activity"])
WINDOW = timedelta(days=30)


def locked(db, user):
    return db.query(Profile).filter_by(user_id=user).populate_existing().with_for_update().first()


def append(db, profile, kind, pid=None, seconds=None, key=None):
    timestamp = now()
    db.add(Event(user_id=profile.user_id, event_id=key or uuid.uuid4().hex,
                 kind=kind, product_id=pid, seconds=seconds, created_at=timestamp))
    if not profile.due_at or profile.due_at > timestamp:
        profile.due_at = timestamp


def record(db, user, kind, pid=None):
    # Called inside the transaction that owns the cart change or verified payment.
    profile = locked(db, user)
    if profile and profile.enabled:
        append(db, profile, kind, pid)
        db.flush()


def process_one():
    with SessionLocal.begin() as db:
        if db.get_bind().dialect.name == "sqlite":
            db.execute(text("BEGIN IMMEDIATE"))
        timestamp = now()
        profile = (db.query(Profile).filter(Profile.due_at <= timestamp)
                   .order_by(Profile.due_at).with_for_update(skip_locked=True).first())
        if not profile:
            return False
        events = db.query(Event).filter_by(user_id=profile.user_id)
        events.filter(Event.created_at <= timestamp - WINDOW).delete(synchronize_session=False)
        # Rebuild from the retained journal so a retry never increments counts twice.
        counts = dict(events.with_entities(Event.kind, func.count()).group_by(Event.kind).all())
        oldest, duration = events.with_entities(func.min(Event.created_at), func.sum(Event.seconds)).one()
        interests = (events.join(Product, Product.id == Event.product_id)
                     .filter(Event.kind.in_(("open", "add_to_cart", "purchase")))
                     .with_entities(Product.category, func.count())
                     .group_by(Product.category).order_by(func.count().desc(), Product.category)
                     .limit(3).all())
        profile.summary = json.dumps(dict(counts=counts, seconds=duration or 0,
                                          categories=[tuple(row) for row in interests])) if oldest else None
        profile.expires_at = oldest + WINDOW if oldest else None
        profile.due_at = profile.expires_at
        return True


async def worker(stop):
    while not stop.is_set():
        try:
            if await asyncio.to_thread(process_one):
                continue
        except Exception:
            logging.getLogger(__name__).exception("Activity refresh failed, retrying")
        try:
            await asyncio.wait_for(stop.wait(), timeout=5)
        except asyncio.TimeoutError:
            pass


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    enabled: bool
    revision: str | None = Field(max_length=32)


@router.put("")
def settings(body: Settings, db: Session = Depends(get_db), user: str = Depends(buyer_id)):
    from app.cart import lock_buyer
    lock_buyer(db, user)
    profile = locked(db, user)
    if body.revision != (profile.revision if profile else None):
        raise HTTPException(409, "Settings changed. Refresh this page.")
    if not profile:
        profile = Profile(user_id=user)
        db.add(profile)
    profile.enabled = body.enabled
    profile.revision = uuid.uuid4().hex
    db.commit()
    return {"enabled": body.enabled}


@router.delete("")
def clear(revision: str, db: Session = Depends(get_db), user: str = Depends(buyer_id)):
    from app.cart import lock_buyer
    lock_buyer(db, user)
    profile = locked(db, user)
    if not profile or profile.revision != revision:
        raise HTTPException(409, "Settings changed. Refresh this page.")
    db.query(Event).filter_by(user_id=user).delete()
    profile.summary = profile.expires_at = profile.due_at = None
    profile.revision = uuid.uuid4().hex
    db.commit()
    return {"cleared": True}


class Interaction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: UUID4
    kind: Literal["impression", "open", "engagement", "search"]
    product_id: str | None = Field(None, min_length=1, max_length=128)
    seconds: int | None = Field(None, strict=True, ge=1, le=300)

    @model_validator(mode="after")
    def validate_event(self):
        if self.kind != "search" and not self.product_id:
            raise ValueError("Product required")
        if (self.kind == "engagement") != (self.seconds is not None):
            raise ValueError("Only engagement requires duration")
        return self


class Batch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: str = Field(max_length=32)
    events: list[Interaction] = Field(min_length=1, max_length=40)


@router.post("/events")
def ingest(body: Batch, db: Session = Depends(get_db), user: str = Depends(buyer_id)):
    from app.cart import lock_buyer
    lock_buyer(db, user)
    profile = locked(db, user)
    if not profile or not profile.enabled or profile.revision != body.revision:
        raise HTTPException(409, "Activity settings changed")
    batch = {e.id.hex: e for e in body.events}
    prior = db.query(Event.event_id).filter(Event.user_id == user, Event.event_id.in_(batch))
    for key, in prior.all():
        del batch[key]
    ids = {e.product_id for e in batch.values() if e.product_id}
    if ids and db.query(Product).filter(Product.id.in_(ids)).count() != len(ids):
        raise HTTPException(422, "Unknown product")
    for key, event in batch.items():
        append(db, profile, event.kind, event.product_id, event.seconds, key)
    db.commit()
    return {"accepted": len(batch)}


@router.get("/settings")
def preferences(db: Session = Depends(get_db), user: str = Depends(buyer_id)):
    profile = db.get(Profile, user)
    return {"enabled": bool(profile and profile.enabled), "revision": profile.revision if profile else None}


@router.get("")
def timeline(db: Session = Depends(get_db), user: str = Depends(buyer_id)):
    profile = db.get(Profile, user)
    timestamp = now()
    rows = (db.query(Event, Product.name).outerjoin(Product, Product.id == Event.product_id)
            .filter(Event.user_id == user, Event.created_at > timestamp - WINDOW)
            .order_by(Event.created_at.desc(), Event.event_id.desc()).limit(50).all())
    summary = None
    if profile and profile.summary and profile.expires_at and profile.expires_at > timestamp:
        summary = json.loads(profile.summary)
    return dict(enabled=bool(profile and profile.enabled), revision=profile.revision if profile else None,
                pending=bool(profile and profile.due_at and profile.due_at <= timestamp),
                summary=summary, events=[dict(kind=e.kind, product=name, seconds=e.seconds,
                                             time=e.created_at.isoformat()+"Z") for e, name in rows])
