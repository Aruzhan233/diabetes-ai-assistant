"""Operator bootstrap for admin accounts. There is no HTTP route for this.

Run from ``backend/`` (or inside the backend container):

    python -m app.core.create_admin --email admin@example.org

The password is read from an interactive prompt (entered twice), or from the
ADMIN_BOOTSTRAP_PASSWORD environment variable for non-interactive runs. It is
never accepted as a command-line argument, so it stays out of shell history
and process listings. The command refuses to run when an admin already exists
unless --allow-additional-admin is given.
"""

import argparse
import getpass
import os
import sys

from app.core.database import SessionLocal
from app.services.admin import (
    AdminAlreadyExistsError,
    BootstrapEmailInUseError,
    bootstrap_admin,
    validate_admin_password,
)
from pydantic import EmailStr, TypeAdapter, ValidationError

PASSWORD_ENV = "ADMIN_BOOTSTRAP_PASSWORD"


def _read_password() -> str:
    from_env = os.environ.get(PASSWORD_ENV)
    if from_env:
        return from_env
    if not sys.stdin.isatty():
        raise ValueError(
            f"No terminal for a password prompt; set {PASSWORD_ENV} instead"
        )
    first = getpass.getpass("Admin password: ")
    if getpass.getpass("Repeat password: ") != first:
        raise ValueError("Passwords do not match")
    return first


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--email", required=True)
    parser.add_argument("--allow-additional-admin", action="store_true")
    args = parser.parse_args()

    try:
        email = str(TypeAdapter(EmailStr).validate_python(args.email))
    except ValidationError:
        print("Invalid email address")
        return 2

    try:
        password = _read_password()
        validate_admin_password(password)
    except ValueError as exc:
        print(str(exc))
        return 2

    with SessionLocal() as db:
        try:
            admin = bootstrap_admin(
                db,
                email,
                password,
                allow_additional=args.allow_additional_admin,
            )
        except AdminAlreadyExistsError:
            print("An admin already exists; pass --allow-additional-admin to add one")
            return 1
        except BootstrapEmailInUseError:
            print("An account with this email already exists")
            return 1
    print(f"Admin account created: id={admin.id}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
