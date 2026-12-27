"""Local-only provisioning. No privileged role can be requested at registration."""
import argparse
from getpass import getpass

from fastapi import HTTPException
from pydantic import ValidationError

from app.auth import Credentials, create_user
from app.database import Base, SessionLocal, engine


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
