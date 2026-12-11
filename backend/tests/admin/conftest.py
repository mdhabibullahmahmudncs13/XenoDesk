"""Fixtures for the platform admin acceptance tests.

**Why the admins are made here rather than seeded.** The acceptance tests
assert on behaviour — a permission is refused, a reason is demanded, an
audit row is written — and that behaviour depends on the admin's role, its
2FA enrolment and its grants. Building the admin in the test means each test
states exactly what it is about, and a change to the seed does not quietly
change what the tests prove.

The admins are function-scoped, so a test that mutates one (deactivates it,
revokes its sessions, grants a permission) cannot leak that mutation into
the next test.
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from xenovarients.main import create_app
from xenovarients.models.platform_admin import (
    PlatformAdmin,
    PlatformRole,
    PlatformRoleGrant,
)
from xenovarients.platform.admin.security import (
    hash_admin_password,
    store_totp_secret,
    totp_code,
)

#: The password every test admin gets. Test-only, never a real account.
ADMIN_PASSWORD = "AdminPortalTest!2026"

#: A fixed TOTP secret, so a test can always compute the current code.
#:
#: The secret is a test constant on purpose: a test that needs to produce a
#: valid code has to be able to derive it, and a random secret would mean
#: reading it back out of the database on every login.
TOTP_SECRET = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"


@dataclass
class AdminSession:
    """A logged-in platform admin, and the client that acts as it."""

    client: AsyncClient
    headers: dict[str, str]
    admin: PlatformAdmin

    async def aclose(self) -> None:
        await self.client.aclose()


@pytest_asyncio.fixture
async def make_admin(admin_session: AsyncSession):
    """Create a platform admin, enrolled in 2FA, with a given role."""

    async def _factory(
        role: str = PlatformRole.super_admin.value,
        *,
        email: str | None = None,
        is_active: bool = True,
        enroll: bool = True,
        extra_permissions: tuple[str, ...] = (),
    ) -> PlatformAdmin:
        address = email or f"{role}-{uuid.uuid4().hex[:8]}@admin.example.com"
        admin = PlatformAdmin(
            email=address,
            name=address.split("@")[0].replace("-", " ").title(),
            password_hash=hash_admin_password(ADMIN_PASSWORD),
            role=role,
            is_active=is_active,
            totp_secret=store_totp_secret(TOTP_SECRET) if enroll else None,
            totp_enrolled_at=datetime.now(UTC) if enroll else None,
        )
        admin_session.add(admin)
        await admin_session.flush()

        for permission in extra_permissions:
            admin_session.add(PlatformRoleGrant(admin_id=admin.id, permission=permission))
        await admin_session.commit()
        return admin

    return _factory


@pytest_asyncio.fixture
async def login(admin_session: AsyncSession) -> Callable[..., AdminSession]:
    """Log in as a platform admin and return a client with the auth headers."""

    async def _login(
        role: str = PlatformRole.super_admin.value,
        *,
        email: str | None = None,
        extra_permissions: tuple[str, ...] = (),
        password: str = ADMIN_PASSWORD,
        totp: str | None = None,
    ) -> AdminSession:
        address = email or f"{role}-{uuid.uuid4().hex[:8]}@admin.example.com"
        admin = PlatformAdmin(
            email=address,
            name=address.split("@")[0].replace("-", " ").title(),
            password_hash=hash_admin_password(password),
            role=role,
            is_active=True,
            totp_secret=store_totp_secret(TOTP_SECRET),
            totp_enrolled_at=datetime.now(UTC),
        )
        admin_session.add(admin)
        await admin_session.flush()

        for permission in extra_permissions:
            admin_session.add(PlatformRoleGrant(admin_id=admin.id, permission=permission))
        await admin_session.commit()

        app = create_app()
        transport = ASGITransport(app=app)
        client = AsyncClient(transport=transport, base_url="http://test")
        response = await client.post(
            "/admin/api/v1/auth/login",
            json={
                "email": address,
                "password": password,
                "totp_code": totp if totp is not None else totp_code(TOTP_SECRET),
            },
        )
        assert response.status_code == 200, response.text
        headers = {"Authorization": f"Bearer {response.json()['access_token']}"}
        return AdminSession(client=client, headers=headers, admin=admin)

    return _login
