"""The platform admin command line.

Usage::

    python -m xenovarients.platform.admin.cli create-admin \\
        --email root@xenodesk.com --name "Md Habibullah" \\
        --role super_admin --password 'SuperXeno!2026'

    python -m xenovarients.platform.admin.cli reset-password --email ...
    python -m xenovarients.platform.admin.cli list-admins
    python -m xenovarients.platform.admin.cli set-role --email ... --role support
    python -m xenovarients.platform.admin.cli deactivate --email ...
    python -m xenovarients.platform.admin.cli enroll-2fa --email ...

**Why this exists.** A platform admin cannot be created through the API — the
API is for admins who are already signed in, and the first one has to come from
somewhere. This command is that somewhere, and it is deliberately the only way
in.

Two-factor enrolment is left to the login flow rather than done here: an
operator who can read the secret off the command line can also confirm it, and
that defeats the point. ``enroll-2fa`` exists for the case where an admin has
lost their authenticator, and it prints the new secret because there is no
other way to recover it.
"""

import argparse
import asyncio
import getpass
import sys
from datetime import UTC, datetime

from sqlalchemy import select

from xenovarients.db.session import SessionLocal
from xenovarients.db.tenant import install_tenant_filter, reset_tenant
from xenovarients.models.platform_admin import PlatformAdmin, PlatformRole
from xenovarients.platform.admin.security import (
    hash_admin_password,
    store_totp_secret,
    totp_provisioning_uri,
)


def _role_choices() -> list[str]:
    return [role.value for role in PlatformRole]


async def create_admin(
    email: str,
    name: str,
    role: str,
    password: str,
) -> None:
    """Create a platform admin, or update the password if they already exist."""
    email = email.strip().lower()
    async with SessionLocal() as session:
        install_tenant_filter(session)
        try:
            existing = await session.scalar(
                select(PlatformAdmin).where(PlatformAdmin.email == email)
            )
            if existing is not None:
                existing.password_hash = hash_admin_password(password)
                existing.name = name
                existing.role = role
                existing.is_active = True
                existing.password_changed_at = datetime.now(UTC)
                await session.commit()
                print(f"Updated the existing admin {email} (role={role}).")
                return

            admin = PlatformAdmin(
                email=email,
                name=name,
                password_hash=hash_admin_password(password),
                role=role,
                is_active=True,
                password_changed_at=datetime.now(UTC),
            )
            session.add(admin)
            await session.commit()
            print(f"Created the {role} admin {email}.")
            print("The account must enrol two-factor authentication on first login.")
        finally:
            reset_tenant()


async def reset_password(email: str, password: str) -> None:
    """Set a new password for an admin."""
    email = email.strip().lower()
    async with SessionLocal() as session:
        install_tenant_filter(session)
        try:
            admin = await session.scalar(
                select(PlatformAdmin).where(PlatformAdmin.email == email)
            )
            if admin is None:
                print(f"No admin with email {email}.", file=sys.stderr)
                raise SystemExit(1)
            admin.password_hash = hash_admin_password(password)
            admin.password_changed_at = datetime.now(UTC)
            # Force the account to enrol a fresh factor: whoever asked for the
            # reset may not be the person who holds the authenticator.
            admin.totp_secret = None
            admin.totp_enrolled_at = None
            admin.failed_login_count = 0
            admin.locked_until = None
            await session.commit()
            print(f"Reset the password for {email} and cleared two-factor enrolment.")
        finally:
            reset_tenant()


async def set_role(email: str, role: str) -> None:
    """Change an admin's role."""
    email = email.strip().lower()
    async with SessionLocal() as session:
        install_tenant_filter(session)
        try:
            admin = await session.scalar(
                select(PlatformAdmin).where(PlatformAdmin.email == email)
            )
            if admin is None:
                print(f"No admin with email {email}.", file=sys.stderr)
                raise SystemExit(1)
            before = admin.role
            admin.role = role
            await session.commit()
            print(f"Changed {email} from {before} to {role}.")
        finally:
            reset_tenant()


async def set_active(email: str, active: bool) -> None:
    """Activate or deactivate an admin."""
    email = email.strip().lower()
    async with SessionLocal() as session:
        install_tenant_filter(session)
        try:
            admin = await session.scalar(
                select(PlatformAdmin).where(PlatformAdmin.email == email)
            )
            if admin is None:
                print(f"No admin with email {email}.", file=sys.stderr)
                raise SystemExit(1)
            admin.is_active = active
            admin.session_revoked_at = datetime.now(UTC)
            await session.commit()
            state = "activated" if active else "deactivated"
            print(f"{state.capitalize()} {email} and revoked its sessions.")
        finally:
            reset_tenant()


async def list_admins() -> None:
    """List every platform admin."""
    async with SessionLocal() as session:
        install_tenant_filter(session)
        try:
            admins = (
                await session.scalars(select(PlatformAdmin).order_by(PlatformAdmin.created_at))
            ).all()
            if not admins:
                print("No platform admins exist yet.")
                return
            print(f"{'EMAIL':38} {'ROLE':14} {'ACTIVE':7} 2FA")
            for admin in admins:
                print(
                    f"{admin.email:38} {admin.role:14} "
                    f"{'yes' if admin.is_active else 'no':7} "
                    f"{'enrolled' if admin.totp_secret else 'not enrolled'}"
                )
        finally:
            reset_tenant()


async def enroll_2fa(email: str) -> None:
    """Generate a fresh TOTP secret for an admin who has lost their authenticator."""
    email = email.strip().lower()
    async with SessionLocal() as session:
        install_tenant_filter(session)
        try:
            admin = await session.scalar(
                select(PlatformAdmin).where(PlatformAdmin.email == email)
            )
            if admin is None:
                print(f"No admin with email {email}.", file=sys.stderr)
                raise SystemExit(1)
            from xenovarients.platform.admin.security import generate_totp_secret

            secret = generate_totp_secret()
            admin.totp_secret = store_totp_secret(secret)
            admin.totp_enrolled_at = datetime.now(UTC)
            await session.commit()
            print(f"New two-factor secret for {email}:")
            print(f"  secret: {secret}")
            print(f"  uri:    {totp_provisioning_uri(secret, email)}")
            print("Add it to the authenticator app, then confirm the enrolment in the portal.")
        finally:
            reset_tenant()


def _read_password(provided: str | None) -> str:
    """Take the password from the argument, or prompt for it."""
    if provided:
        return provided
    return getpass.getpass("Password: ")


def build_parser() -> argparse.ArgumentParser:
    """The command-line interface."""
    parser = argparse.ArgumentParser(
        prog="xenovarients.platform.admin.cli",
        description="Manage platform admin accounts.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    create = sub.add_parser("create-admin", help="Create a platform admin.")
    create.add_argument("--email", required=True)
    create.add_argument("--name", required=True)
    create.add_argument("--role", default=PlatformRole.super_admin.value, choices=_role_choices())
    create.add_argument("--password", default=None, help="Prompted for if omitted.")

    reset = sub.add_parser("reset-password", help="Reset an admin's password.")
    reset.add_argument("--email", required=True)
    reset.add_argument("--password", default=None, help="Prompted for if omitted.")

    role = sub.add_parser("set-role", help="Change an admin's role.")
    role.add_argument("--email", required=True)
    role.add_argument("--role", required=True, choices=_role_choices())

    sub.add_parser("list-admins", help="List every platform admin.")

    deactivate = sub.add_parser("deactivate", help="Deactivate an admin.")
    deactivate.add_argument("--email", required=True)

    activate = sub.add_parser("activate", help="Reactivate an admin.")
    activate.add_argument("--email", required=True)

    enrol = sub.add_parser("enroll-2fa", help="Generate a fresh TOTP secret.")
    enrol.add_argument("--email", required=True)

    return parser


async def _run(args: argparse.Namespace) -> None:
    """Dispatch the parsed command."""
    if args.command == "create-admin":
        await create_admin(args.email, args.name, args.role, _read_password(args.password))
    elif args.command == "reset-password":
        await reset_password(args.email, _read_password(args.password))
    elif args.command == "set-role":
        await set_role(args.email, args.role)
    elif args.command == "list-admins":
        await list_admins()
    elif args.command == "deactivate":
        await set_active(args.email, False)
    elif args.command == "activate":
        await set_active(args.email, True)
    elif args.command == "enroll-2fa":
        await enroll_2fa(args.email)


def main(argv: list[str] | None = None) -> None:
    """The entry point."""
    args = build_parser().parse_args(argv)
    asyncio.run(_run(args))


if __name__ == "__main__":
    main()
