"""Operator-only provisioning. No privileged role can be requested at registration."""
import argparse
from getpass import getpass

from argon2.exceptions import VerifyMismatchError
from fastapi import HTTPException
from pydantic import ValidationError

from app.auth import Credentials, create_user, hasher
from app.database import Base, SessionLocal, engine
from app.models import Login, User


def check_merchant(db, email, password, *, reset=False):
    """Compare the deployment settings privately, without issuing a login."""
    try:
        config = Credentials(email=email, password=password)
    except ValidationError:
        # Pydantic's full error includes the submitted values.
        if db.query(User).filter_by(email=email.casefold(), role="merchant").first():
            return "invalid configuration; existing account unchanged"
        raise RuntimeError("Invalid merchant email or password length") from None
    user = db.query(User).filter_by(email=config.email.casefold()).with_for_update().first()
    if user is None:
        if reset:
            raise RuntimeError("Cannot reset a missing merchant")
        create_user(db, config, "merchant")
        return "created"
    if user.role != "merchant":
        raise RuntimeError("Merchant email already in use")
    try:
        hasher.verify(user.password_hash, password)
    except VerifyMismatchError:
        if not reset:
            return "password mismatch; existing account unchanged"
        user.password_hash = hasher.hash(password)
        db.query(Login).filter_by(user_id=user.id).delete()
        db.flush()
        db.refresh(user)
        hasher.verify(user.password_hash, password)
        return "password mismatch; reset verified and prior sessions revoked"
    return "credentials match"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("role", choices=["merchant", "admin"])
    parser.add_argument("email")
    args = parser.parse_args()
    password = getpass("Password (12–128 characters): ")
    if password != getpass("Repeat password: "):
        raise SystemExit("Passwords did not match.")
    Base.metadata.create_all(engine)
    try:
        with SessionLocal.begin() as db:
            create_user(db, Credentials(email=args.email, password=password), args.role)
    except ValidationError:
        raise SystemExit("Enter a valid email and a password of 12–128 characters.") from None
    except HTTPException as exc:
        raise SystemExit(exc.detail) from None
    print("Staff account created.")


if __name__ == "__main__":
    main()
