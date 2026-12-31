"""Buyer-only preferences. An omitted field is unchanged, null removes a numeric cap."""
import json
from typing import Annotated, Literal

from argon2.exceptions import VerifyMismatchError

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import agent_monitor, ai_control, security as checkout_security
from app.audit import log_audit
from app.auth import buyer_id, hasher
from app.database import get_db
from app.guardrails import NUMERIC, get_guardrail_config, policies, preferences, usage
from app.models import ChannelLimits, Product, SpendingLimits, User
from app.cart import lock_buyer

router = APIRouter(prefix="/api/me/limits", tags=["buyer limits"])
Cap = Annotated[int, Field(strict=True, ge=0, le=2147483647)]


class Changes(BaseModel):
    model_config = ConfigDict(extra="forbid")
    max_txn_inr: Cap | None = None
    max_daily_spend_inr: Cap | None = None
    max_monthly_spend_inr: Cap | None = None
    max_daily_orders: Cap | None = None
    confirm_above_inr: Cap | None = None
    blocked_categories: list[str] = Field(default_factory=list, max_length=100)


def categories(db):
    return list(db.scalars(select(Product.category).distinct().order_by(Product.category)))


class ChannelChanges(Changes):
    enabled: bool = Field(default=True, strict=True)
    password: SecretStr | None = Field(default=None, max_length=128)


class Stop(BaseModel):
    model_config = ConfigDict(extra="forbid")
    duration: Literal["indefinite", "1h", "24h"] = "indefinite"


@router.get("/ai/status")
def status(db: Session = Depends(get_db), user: str = Depends(buyer_id)):
    return ai_control.state(db, user)


@router.get("/ai/security")
def security(db: Session = Depends(get_db), user: str = Depends(buyer_id)):
    return {**ai_control.review(db, user), "monitor": agent_monitor.review(db, user)}


def channel_row(db, user, channel, before):
    row = db.get(ChannelLimits, (user, channel))
    if row is None:
        # A timer must not turn into a permanent stop when editing spending caps.
        row = ChannelLimits(user_id=user, channel=channel, enabled=True)
        for key in NUMERIC:
            setattr(row, key, before[key])
        row.blocked_categories = json.dumps(before["blocked_categories"])
    return row


@router.post("/ai/stop")
def stop(body: Stop, db: Session = Depends(get_db), user: str = Depends(buyer_id)):
    lock_buyer(db, user)
    hours = {"indefinite": None, "1h": 1, "24h": 24}[body.duration]
    revoked = ai_control.transition(db, user, False, hours)
    if hours is None:
        before = preferences(db, user, "ai", get_guardrail_config(db))
        row = channel_row(db, user, "ai", before)
        row.enabled = False
        db.add(row)
    db.commit()
    return dict(**ai_control.state(db, user), revoked=revoked)


@router.get("")
def read_limits(db: Session = Depends(get_db), user: str = Depends(buyer_id)):
    settings, effective, store = policies(db, user)
    spent = usage(db, user)
    # Preserve the original shared preferences endpoint for existing clients.
    return dict(personal=settings["overall"],
                effective={**effective["overall"], "ai_confirm_above_inr": effective["ai"]["confirm_above_inr"]},
                usage=spent["overall"], categories=categories(db), store_categories=store,
                channels={key: dict(personal=settings[key], effective=effective[key], usage=spent[key])
                          for key in ("manual", "ai")})


def validate(fields, db):
    if not fields:
        raise HTTPException(422, "Supply at least one preference")
    if "blocked_categories" in fields:
        if set(fields["blocked_categories"]).difference(categories(db)):
            raise HTTPException(422, "Choose categories from the catalog")
        fields["blocked_categories"] = sorted(set(fields["blocked_categories"]))


def save(db, user, row, fields, channel, before=None):
    before = before or preferences(db, user, channel, get_guardrail_config(db))
    before.setdefault("enabled", True)
    after = {**before, **fields}
    if channel == "ai" and after["confirm_above_inr"] is None:
        after["confirm_above_inr"] = get_guardrail_config(db).confirm_above_inr
    if loosens(before, after):
        checkout_security.signal(db, user, channel, "limits_relaxed", "Spending permissions increased")
    for name, value in fields.items():
        setattr(row, name, json.dumps(value) if name == "blocked_categories" else value)
    db.add(row)
    log_audit(db, user, "limits_updated", {"channel": channel, "fields": sorted(fields)})
    return read_limits(db, user)


@router.patch("")
def change_limits(changes: Changes, db: Session = Depends(get_db), user: str = Depends(buyer_id)):
    lock_buyer(db, user)
    fields = changes.model_dump(exclude_unset=True)
    validate(fields, db)
    row = db.get(SpendingLimits, user) or SpendingLimits(user_id=user)
    return save(db, user, row, fields, "overall")


def loosens(before, after):
    return ((not before["enabled"] and after["enabled"])
            or bool(set(before["blocked_categories"]) - set(after["blocked_categories"]))
            or any(before[k] is not None and (after[k] is None or after[k] > before[k])
                   for k in NUMERIC))


@router.patch("/{channel}")
def change_channel(channel: Literal["manual", "ai"], changes: ChannelChanges,
                   db: Session = Depends(get_db), user: str = Depends(buyer_id)):
    lock_buyer(db, user)
    fields = changes.model_dump(exclude_unset=True, exclude={"password"})
    validate(fields, db)
    merchant = get_guardrail_config(db)
    before = preferences(db, user, channel, merchant)
    after = {**before, **fields}
    if channel == "ai":
        if after["confirm_above_inr"] is None:
            after["confirm_above_inr"] = merchant.confirm_above_inr
        if loosens(before, after):
            if not changes.password:
                raise HTTPException(403, "Confirm your password to increase AI permissions.")
            checkout_security.check_retries(db, user)
            try:
                hasher.verify(db.get(User, user).password_hash, changes.password.get_secret_value())
            except VerifyMismatchError:
                checkout_security.signal(db, user, "ai", "verification_failed", "AI permission verification failed")
                if fields.get("enabled") and not before["enabled"]:
                    log_audit(db, user, "ai_enable_denied", {}, commit=False)
                db.commit()
                raise HTTPException(403, "Incorrect password.") from None
        if "enabled" in fields and (not fields["enabled"] or not before["enabled"]):
            ai_control.transition(db, user, fields["enabled"])
    row = channel_row(db, user, channel, before)
    return save(db, user, row, fields, channel, before)
