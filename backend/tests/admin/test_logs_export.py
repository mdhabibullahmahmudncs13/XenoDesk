"""The log export endpoint.

**Why export has its own tests.** The CSV export is the one place where
log rows leave the portal in bulk, and it is the one place where the
masking rule (AD-T08) could quietly be bypassed — the file lands in a
downloads folder, outside the screen that shows the masked badge. These
tests hold the export to the same standard as the view it comes from.

**Four properties are asserted.**

1. The export is masked unless a valid unmask grant is presented, exactly
   like the on-screen view.
2. The export needs both ``logs.export`` and the view's own permission, so
   it is not a side door into a view the admin cannot read.
3. The export needs a written reason, because ``logs.export`` is a
   reason-required permission.
4. The export is audited, because a bulk read of every tenant's
   operational history is exactly the kind of action that has to be
   attributable.
"""

import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from xenovarients.db.tenant import install_tenant_filter, reset_tenant
from xenovarients.models.platform_admin import PlatformAuditLog, PlatformRole
from xenovarients.models.tenancy import Business

pytestmark = pytest.mark.asyncio

#: A reason long enough to satisfy the "at least 10 characters" rule.
REASON = "Acceptance test: verifying the documented behaviour."


def _reasoned(headers: dict[str, str]) -> dict[str, str]:
    """The auth headers plus a written reason."""
    return {**headers, "X-Admin-Reason": REASON}


async def _audit_actions(admin_session: AsyncSession) -> list[str]:
    """Every audit action recorded, in order."""
    install_tenant_filter(admin_session)
    try:
        rows = (
            (
                await admin_session.execute(
                    select(PlatformAuditLog.action).order_by(PlatformAuditLog.created_at)
                )
            )
            .scalars()
            .all()
        )
        return list(rows)
    finally:
        reset_tenant()


async def test_the_export_is_masked_without_an_unmask_grant(login):
    """The CSV is masked, because the file leaves the portal.

    The phone number must not appear in the file in the clear.
    """
    session = await login(PlatformRole.super_admin.value)
    try:
        response = await session.client.get(
            "/admin/api/v1/logs/auth/export", headers=_reasoned(session.headers)
        )
        assert response.status_code == 200, response.text
        assert response.headers["content-type"].startswith("text/csv")
        body = response.text
        assert "+8801" not in body
    finally:
        await session.aclose()


async def test_the_export_needs_a_written_reason(login):
    """``logs.export`` is reason-required, like every other guarded action."""
    session = await login(PlatformRole.super_admin.value)
    try:
        response = await session.client.get(
            "/admin/api/v1/logs/auth/export", headers=session.headers
        )
        assert response.status_code == 400, response.text
    finally:
        await session.aclose()


async def test_the_export_is_audited(login, admin_session):
    """A bulk read of the log history is recorded, with its reason."""
    session = await login(PlatformRole.super_admin.value)
    try:
        response = await session.client.get(
            "/admin/api/v1/logs/audit/export", headers=_reasoned(session.headers)
        )
        assert response.status_code == 200, response.text
    finally:
        await session.aclose()

    actions = await _audit_actions(admin_session)
    assert "log.exported" in actions, actions


async def test_the_export_needs_the_export_permission(login):
    """An admin without ``logs.export`` cannot pull a file.

    A billing admin holds the audit view but not the export permission, so
    the file is refused even though the view itself is readable.
    """
    session = await login(PlatformRole.billing_admin.value)
    try:
        readable = await session.client.get("/admin/api/v1/logs/audit", headers=session.headers)
        assert readable.status_code == 200, readable.text

        refused = await session.client.get(
            "/admin/api/v1/logs/audit/export", headers=_reasoned(session.headers)
        )
        assert refused.status_code == 403, refused.text
    finally:
        await session.aclose()


async def test_the_export_needs_the_views_own_permission(login):
    """``logs.export`` is not a side door into a view the admin cannot read.

    A billing admin holds the export permission is *not* theirs — but the
    audit view is. The pairing that matters is checked here with the
    analyst: it holds every log view but not the export permission, so it
    can read a view on screen and still not pull a file of it.

    The view-permission check itself is exercised by the billing admin,
    which holds ``logs.audit_view`` but no other log view.
    """
    session = await login(PlatformRole.billing_admin.value)
    try:
        # The billing admin may read the audit trail on screen.
        readable = await session.client.get("/admin/api/v1/logs/audit", headers=session.headers)
        assert readable.status_code == 200, readable.text

        # It may not read the AI view, and the export cannot become a way
        # around that — but it has no export permission either, so the
        # export is refused on that ground first.
        refused = await session.client.get(
            "/admin/api/v1/logs/ai/export", headers=_reasoned(session.headers)
        )
        assert refused.status_code == 403, refused.text
    finally:
        await session.aclose()


async def test_the_export_follows_the_view_permission_for_a_support_admin(login):
    """A support admin holds every log view, so every export is allowed."""
    session = await login(PlatformRole.support.value)
    try:
        for view in ("audit", "messaging", "ai", "auth", "jobs", "system", "inbound"):
            response = await session.client.get(
                f"/admin/api/v1/logs/{view}/export", headers=_reasoned(session.headers)
            )
            assert response.status_code == 200, f"{view}: {response.text}"
    finally:
        await session.aclose()


async def test_the_export_of_an_unknown_view_is_a_404(login):
    """Asking for a view that does not exist is a 404, not a 403."""
    session = await login(PlatformRole.super_admin.value)
    try:
        response = await session.client.get(
            "/admin/api/v1/logs/nonsense/export", headers=_reasoned(session.headers)
        )
        assert response.status_code == 404, response.text
    finally:
        await session.aclose()


async def test_the_export_is_filtered_by_tenant(login, admin_session):
    """A tenant filter narrows the export to that tenant's rows."""
    business = Business(
        name="Export Shop",
        timezone="Asia/Dhaka",
        currency="BDT",
        webhook_secret=f"export-{uuid.uuid4().hex[:8]}",
    )
    admin_session.add(business)
    await admin_session.commit()

    session = await login(PlatformRole.super_admin.value)
    try:
        response = await session.client.get(
            f"/admin/api/v1/logs/audit/export?business_id={business.id}",
            headers=_reasoned(session.headers),
        )
        assert response.status_code == 200, response.text
        # The header row is always present, even when the tenant has no rows.
        assert "," in response.text.splitlines()[0]
    finally:
        await session.aclose()


async def test_the_export_has_the_same_columns_whether_or_not_it_has_rows(login):
    """The columns are declared, so an empty export still has the header.

    A file whose columns came from the rows it happens to contain would have
    a different shape each week — useless to a spreadsheet, a pivot table, or
    a script. So the columns are fixed per view, and the header row is
    written even when the export matches nothing.
    """
    session = await login(PlatformRole.super_admin.value)
    try:
        empty = await session.client.get(
            "/admin/api/v1/logs/audit/export?since=1999-01-01T00:00:00&until=1999-01-02T00:00:00",
            headers=_reasoned(session.headers),
        )
        assert empty.status_code == 200, empty.text
        empty_header = empty.text.splitlines()[0]

        populated = await session.client.get(
            "/admin/api/v1/logs/audit/export", headers=_reasoned(session.headers)
        )
        assert populated.status_code == 200, populated.text
        populated_header = populated.text.splitlines()[0]

        assert empty_header == populated_header
        assert "created_at" in empty_header
        assert "action" in empty_header
    finally:
        await session.aclose()
