"""Administrative commands for creating login accounts without storing plaintext passwords."""
from __future__ import annotations

import argparse
from getpass import getpass

from app.db.session import SessionLocal
from app.models.domain import AuthUser, Rider
from app.models.enums import UserRole
from app.services.authentication import hash_password


def create_user(username: str, role: UserRole, rider_id: str | None) -> None:
    normalized_username = username.strip().lower()
    if not normalized_username:
        raise SystemExit("Username cannot be blank.")
    if role == UserRole.RIDER and not rider_id:
        raise SystemExit("--rider-id is required for a rider account.")
    if role == UserRole.DISPATCHER and rider_id:
        raise SystemExit("--rider-id is only valid for a rider account.")

    password = getpass("Choose password (12+ characters): ")
    confirmation = getpass("Confirm password: ")
    if password != confirmation:
        raise SystemExit("Passwords do not match.")
    if len(password) < 12:
        raise SystemExit("Password must be at least 12 characters.")

    with SessionLocal() as db:
        if db.query(AuthUser).filter(AuthUser.username == normalized_username).first():
            raise SystemExit("That username already exists; no account was changed.")
        if role == UserRole.RIDER:
            if db.get(Rider, rider_id) is None:
                raise SystemExit(f"Rider {rider_id!r} does not exist.")
            if db.query(AuthUser).filter(AuthUser.rider_id == rider_id).first():
                raise SystemExit("That rider already has a login account.")
        db.add(AuthUser(
            username=normalized_username,
            password_hash=hash_password(password),
            role=role,
            rider_id=rider_id,
            is_active=True,
        ))
        db.commit()
    print(f"Created {role.value.lower()} login for {normalized_username}.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Ops Copilot account administration")
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("create-user", help="Create a dispatcher or rider login")
    create.add_argument("--username", required=True)
    create.add_argument("--role", required=True, choices=[r.value.lower() for r in UserRole])
    create.add_argument("--rider-id")
    args = parser.parse_args()
    create_user(args.username, UserRole(args.role.upper()), args.rider_id)


if __name__ == "__main__":
    main()
