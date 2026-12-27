"""Opaque, revocable logins. Keep staff and buyer cookies separate for local demos."""
import hashlib
import secrets
import uuid
from datetime import datetime, timedelta, timezone

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, EmailStr, SecretStr, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Login, User

router = APIRouter(prefix="/api/auth", tags=["accounts"])
hasher = PasswordHasher()
dummy = hasher.hash(secrets.token_urlsafe(32))
lifetime = timedelta(hours=12)


class Credentials(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: EmailStr
    password: SecretStr = Field(min_length=12, max_length=128)


def now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def create_user(db, credentials, role):
    user = User(id=str(uuid.uuid4()), email=credentials.email.casefold(), role=role,
                password_hash=hasher.hash(credentials.password.get_secret_value()))
    db.add(user)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "This email is already registered.") from exc
    return user


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def profile(user):
    return {"email": user.email, "role": user.role}


def revoke(db, request, cookie):
    token = request.cookies.get(cookie)
    if token:
        db.query(Login).filter_by(token_hash=digest(token)).delete()


def issue(db, request, response, user):
    cookie = "buyer" if user.role == "customer" else "staff"
    revoke(db, request, cookie)
    token = secrets.token_urlsafe(32)
    db.add(Login(user_id=user.id, token_hash=digest(token), expires_at=now() + lifetime))
    db.commit()
    response.set_cookie(cookie, token, httponly=True, secure=request.url.scheme == "https",
                        max_age=int(lifetime.total_seconds()), samesite="strict")
    return profile(user)


def require(cookie, roles):
    def resolve(request: Request, db: Session = Depends(get_db)):
        token = request.cookies.get(cookie)
        login = db.get(Login, digest(token)) if token else None
        if not login or login.expires_at <= now():
            raise HTTPException(401, "Please sign in.")
        user = db.get(User, login.user_id)
        if not user or user.role not in roles:
            raise HTTPException(403, "Access denied.")
        return user
    return resolve


buyer = require("buyer", {"customer"})
staff = require("staff", {"merchant", "admin"})
admin = require("staff", {"admin"})


def buyer_id(user: User = Depends(buyer)):
    # Existing session_id columns now partition purchases and budgets by account.
    # Old anonymous IDs never become login credentials.
    return user.id


@router.post("/register", status_code=201)
def register(data: Credentials, request: Request, response: Response, db: Session = Depends(get_db)):
    return issue(db, request, response, create_user(db, data, "customer"))


@router.post("/login")
@router.post("/staff/login")
def login(data: Credentials, request: Request, response: Response, db: Session = Depends(get_db)):
    user = db.query(User).filter_by(email=data.email.casefold()).first()
    try:
        hasher.verify(user.password_hash if user else dummy, data.password.get_secret_value())
    except VerifyMismatchError:
        raise HTTPException(401, "Incorrect email or password.") from None
    if not user or ("/staff/" in request.url.path) != (user.role in ("merchant", "admin")):
        raise HTTPException(403, "Use the sign-in page for your account type.")
    return issue(db, request, response, user)


@router.get("/me")
def me(user: User = Depends(buyer)):
    return profile(user)


@router.get("/staff/me")
def staff_me(user: User = Depends(staff)):
    return profile(user)


@router.post("/logout")
@router.post("/staff/logout")
def logout(request: Request, response: Response, db: Session = Depends(get_db)):
    cookie = "staff" if "/staff/" in request.url.path else "buyer"
    revoke(db, request, cookie)
    db.commit()
    response.delete_cookie(cookie)
    return {"signed_out": True}


@router.get("/admin/users", dependencies=[Depends(admin)])
def users(db: Session = Depends(get_db)):
    return [profile(user) for user in db.query(User).order_by(User.email).all()]
