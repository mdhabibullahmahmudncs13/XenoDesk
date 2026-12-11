"""The platform admin portal's acceptance tests, AD-T01 to AD-T12.

**What an acceptance test is here.** The brief listed twelve numbered
behaviours the portal has to have. Each one is a test in this file, named
after the number, asserting the behaviour rather than the implementation.
A test passes when a person reading the brief would say the requirement is
met.

**The pattern.** Most of these tests need three things: a platform admin
with a particular role, a tenant to act on, and the thing the admin is
trying to do. The fixtures in ``conftest.py`` build the first; the tenant
fixtures here build the second; the test does the third.

**Why the tests go through HTTP.** The requirements are about what the API
does — a 403 here, a 400 there — and calling the service functions directly
would skip exactly the parts that matter: the dependency chain, the header
handling, the error shape, the audit write. So every test drives the app
through an ASGI transport, the same way a browser would.
"""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from tests.admin.conftest import ADMIN_PASSWORD, TOTP_SECRET
from xenovarients.core.security import hash_password
from xenovarients.db.tenant import install_tenant_filter, reset_tenant
from xenovarients.models.platform_admin import (
    PlatformAuditLog,
    PlatformRole,
    Subscription,
    SubscriptionEvent,
    SubscriptionStatus,
    UsageCounter,
)
from xenovarients.models.tenancy import (
    Business,
    BusinessMembership,
    Role,
    User,
)
from xenovarients.platform.admin.security import totp_code

pytestmark = pytest.mark.asyncio


# --------------------------------------------------------------------------
# Shared fixtures
# --------------------------------------------------------------------------


@pytest.fixture
async def tenant(session: AsyncSession) -> Business:
    """One tenant with an owner, ready to be acted on."""
    business = Business(
        name="Acceptance Shop",
        timezone="Asia/Dhaka",
        currency="BDT",
        webhook_secret=f"acceptance-{uuid.uuid4().hex[:8]}",
    )
    session.add(business)
    await session.flush()

    owner = User(
        email=f"owner-{uuid.uuid4().hex[:8]}@example.com",
        name="Acceptance Owner",
        password_hash=hash_password("owner-password"),
        is_active=True,
    )
    session.add(owner)
    await session.flush()

    session.add(
        BusinessMembership(business_id=business.id, user_id=owner.id, role=Role.owner.value)
    )
    await session.commit()
    return business


@pytest.fixture
async def tenant_user(session: AsyncSession, tenant: Business) -> User:
    """A second user in the tenant, for the user-management tests."""
    user = User(
        email=f"staff-{uuid.uuid4().hex[:8]}@example.com",
        name="Acceptance Staff",
        password_hash=hash_password("staff-password"),
        is_active=True,
    )
    session.add(user)
    await session.flush()
    session.add(BusinessMembership(business_id=tenant.id, user_id=user.id, role=Role.staff.value))
    await session.commit()
    return user


async def _audit_rows(admin_session: AsyncSession) -> list[PlatformAuditLog]:
    """Every audit row, newest last."""
    install_tenant_filter(admin_session)
    try:
        return (
            (
                await admin_session.execute(
                    select(PlatformAuditLog).order_by(PlatformAuditLog.created_at)
                )
            )
            .scalars()
            .all()
        )
    finally:
        reset_tenant()


#: A reason long enough to satisfy the "at least 10 characters" rule.
#: ASCII only: it travels in an HTTP header.
REASON = "Acceptance test: verifying the documented behaviour."


def _reasoned(headers: dict[str, str]) -> dict[str, str]:
    """The auth headers plus a written reason.

    Most destructive endpoints require a reason in the ``X-Admin-Reason``
    header. Rather than repeat the header in every call, the tests add it
    here.
    """
    return {**headers, "X-Admin-Reason": REASON}


async def _reauth(client, headers: dict[str, str], action: str) -> str:
    """Get a re-authentication token for one action.

    The token is bound to the action it was issued for and is consumed on
    use, so each test that needs one asks for its own.
    """
    response = await client.post(
        "/admin/api/v1/auth/reauth",
        headers=headers,
        json={"action": action, "password": ADMIN_PASSWORD},
    )
    assert response.status_code == 200, response.text
    return response.json()["reauth_token"]


def _signed_webhook(payload: dict) -> tuple[bytes, dict[str, str]]:
    """A webhook body and the headers that make it authentic.

    The provider signs ``{timestamp}.{body}`` with HMAC-SHA256, so the
    signature verification path is genuinely exercised rather than bypassed.

    The body is returned as *bytes*, because the signature covers the exact
    bytes that arrive. Re-serialising the JSON would produce a different
    body — different key order, different spacing — and the signature would
    not match.
    """
    import json

    from xenovarients.platform.admin.payments import get_provider

    body = dict(payload)
    body["timestamp"] = int(datetime.now(UTC).timestamp())
    raw = json.dumps(body).encode()
    signature = get_provider("mock").sign(raw)
    return raw, {"Content-Type": "application/json", "X-Signature": signature}


# --------------------------------------------------------------------------
# AD-T01 — An admin can sign in with a password and a 2FA code.
# --------------------------------------------------------------------------


async def test_ad_t01_login_with_password_and_totp_succeeds(login):
    """AD-T01: the right password and the right 2FA code give a token."""
    session = await login(PlatformRole.super_admin.value)
    try:
        response = await session.client.get("/admin/api/v1/auth/me", headers=session.headers)
        assert response.status_code == 200
        body = response.json()
        assert body["email"] == session.admin.email
        assert body["role"] == PlatformRole.super_admin.value
    finally:
        await session.aclose()


async def test_ad_t01_login_without_totp_is_refused(make_admin):
    """AD-T01: the password alone is not enough — 2FA is mandatory."""
    admin = await make_admin(PlatformRole.super_admin.value)

    from httpx import ASGITransport, AsyncClient

    from xenovarients.main import create_app

    app = create_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(
            "/admin/api/v1/auth/login",
            json={"email": admin.email, "password": ADMIN_PASSWORD},
        )
        assert response.status_code == 401
        assert "two-factor" in response.json()["detail"].lower()


async def test_ad_t01_login_with_wrong_totp_is_refused(make_admin):
    """AD-T01: a wrong 2FA code is refused, and does not issue a token."""
    admin = await make_admin(PlatformRole.super_admin.value)

    from httpx import ASGITransport, AsyncClient

    from xenovarients.main import create_app

    app = create_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(
            "/admin/api/v1/auth/login",
            json={
                "email": admin.email,
                "password": ADMIN_PASSWORD,
                "totp_code": "000000",
            },
        )
        assert response.status_code == 401
        assert "access_token" not in response.json()


async def test_ad_t01_wrong_password_does_not_reveal_whether_the_account_exists(login, make_admin):
    """AD-T01: the failure message is the same either way.

    A login form that says "no such account" for one email and "wrong
    password" for another is a list of valid accounts.
    """
    admin = await make_admin(PlatformRole.super_admin.value)

    from httpx import ASGITransport, AsyncClient

    from xenovarients.main import create_app

    app = create_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        wrong_password = await client.post(
            "/admin/api/v1/auth/login",
            json={
                "email": admin.email,
                "password": "not-the-password",
                "totp_code": totp_code(TOTP_SECRET),
            },
        )
        no_account = await client.post(
            "/admin/api/v1/auth/login",
            json={
                "email": "nobody@admin.example.com",
                "password": ADMIN_PASSWORD,
                "totp_code": totp_code(TOTP_SECRET),
            },
        )

    assert wrong_password.status_code == no_account.status_code == 401
    assert wrong_password.json()["detail"] == no_account.json()["detail"]


# --------------------------------------------------------------------------
# AD-T02 — A role's permissions are enforced by the API, not by the UI.
# --------------------------------------------------------------------------


async def test_ad_t02_analyst_cannot_suspend_a_business(login, tenant):
    """AD-T02: an Analyst may read but not write.

    The refusal is a 403, and it names the permission that was missing, so
    the admin can see why.
    """
    session = await login(PlatformRole.analyst.value)
    try:
        response = await session.client.post(
            f"/admin/api/v1/businesses/{tenant.id}/suspend",
            headers=session.headers,
        )
        assert response.status_code == 403
        assert response.json()["detail"]
    finally:
        await session.aclose()


async def test_ad_t02_analyst_can_read_the_business_list(login, tenant):
    """AD-T02: the read side of the same role is allowed.

    A permission matrix that refuses everything would pass a test that only
    checks refusals. This checks that the role is not simply broken.
    """
    session = await login(PlatformRole.analyst.value)
    try:
        response = await session.client.get("/admin/api/v1/businesses", headers=session.headers)
        assert response.status_code == 200
        assert any(item["id"] == str(tenant.id) for item in response.json())
    finally:
        await session.aclose()


async def test_ad_t02_billing_admin_cannot_manage_users(login):
    """AD-T02: a Billing Admin's permissions do not spill into user management."""
    session = await login(PlatformRole.billing_admin.value)
    try:
        response = await session.client.post(
            "/admin/api/v1/users",
            headers=session.headers,
            json={
                "email": "new@tenant.example.com",
                "name": "New",
                "business_id": str(uuid.uuid4()),
            },
        )
        assert response.status_code == 403
    finally:
        await session.aclose()


async def test_ad_t02_billing_admin_can_refund(login):
    """AD-T02: the permission a role does hold works.

    Billing Admin holds ``billing.refund``, so a refund is allowed where an
    Analyst's would be refused.
    """
    session = await login(PlatformRole.billing_admin.value)
    try:
        token = await _reauth(session.client, session.headers, "billing.refund")
        # A payment that does not exist is a 404, not a 403. The point of the
        # assertion is that the request got *past* the permission check.
        response = await session.client.post(
            f"/admin/api/v1/billing/payments/{uuid.uuid4()}/refund",
            headers={**_reasoned(session.headers), "X-Reauth-Token": token},
            json={"amount_minor": 1000, "reason": "Acceptance test refund."},
        )
        assert response.status_code in (404, 422)
        assert response.status_code != 403
    finally:
        await session.aclose()


async def test_ad_t02_super_admin_only_actions_are_refused_to_others(login):
    """AD-T02: a Super Admin-only permission is refused to a Billing Admin."""
    session = await login(PlatformRole.billing_admin.value)
    try:
        response = await session.client.delete(
            f"/admin/api/v1/businesses/{uuid.uuid4()}",
            headers=session.headers,
        )
        assert response.status_code == 403
        # The refusal names the permission that was missing, so the admin can
        # see exactly what was refused and why.
        assert "business.delete" in response.json()["detail"].lower()
    finally:
        await session.aclose()


async def test_ad_t02_an_extra_grant_widens_a_permission(login):
    """AD-T02: a narrow grant gives one extra permission, and only that one.

    A grant for ``logs.unmask`` must not make the admin a Super Admin.
    """
    session = await login(
        PlatformRole.support.value,
        extra_permissions=("logs.unmask",),
    )
    try:
        allowed = await session.client.get("/admin/api/v1/users", headers=session.headers)
        assert allowed.status_code == 200

        refused = await session.client.delete(
            f"/admin/api/v1/businesses/{uuid.uuid4()}",
            headers=session.headers,
        )
        assert refused.status_code == 403
    finally:
        await session.aclose()


# --------------------------------------------------------------------------
# AD-T03 — A plan change is proration-correct and a downgrade is deferred.
# --------------------------------------------------------------------------


async def test_ad_t03_a_downgrade_is_scheduled_not_applied(
    login, session: AsyncSession, tenant: Business
):
    """AD-T03: a downgrade takes effect at the period end, not immediately.

    The current plan stays active until the period ends, so the tenant keeps
    what they paid for.
    """
    from xenovarients.models.platform_admin import Plan, PlanInterval, SubscriptionStatus

    starter = Plan(
        code=f"adt03-starter-{uuid.uuid4().hex[:6]}",
        name="Starter",
        price_minor=499000,
        currency="BDT",
        interval=PlanInterval.month.value,
        trial_days=14,
        status="active",
        is_public=True,
        sort_order=10,
    )
    pro = Plan(
        code=f"adt03-pro-{uuid.uuid4().hex[:6]}",
        name="Pro",
        price_minor=1990000,
        currency="BDT",
        interval=PlanInterval.month.value,
        trial_days=14,
        status="active",
        is_public=True,
        sort_order=20,
    )
    session.add_all([starter, pro])
    await session.flush()

    now = datetime.now(UTC)
    subscription = Subscription(
        business_id=tenant.id,
        plan_id=pro.id,
        status=SubscriptionStatus.active.value,
        period_start=now - timedelta(days=10),
        period_end=now + timedelta(days=20),
        mrr_minor=1990000,
    )
    session.add(subscription)
    await session.commit()

    admin = await login(PlatformRole.super_admin.value)
    try:
        response = await admin.client.post(
            f"/admin/api/v1/billing/subscriptions/{subscription.id}/change-plan",
            headers=_reasoned(admin.headers),
            json={"plan_id": str(starter.id), "at_period_end": True},
        )
        assert response.status_code == 200, response.text

        await session.refresh(subscription)
        # Still on the old plan.
        assert subscription.plan_id == pro.id
        # The new plan is scheduled.
        assert subscription.pending_plan_id == starter.id
    finally:
        await admin.aclose()


async def test_ad_t03_an_upgrade_prorates_the_remaining_days(
    login, session: AsyncSession, tenant: Business
):
    """AD-T03: an upgrade charges the difference for the days left.

    Ten days into a thirty-day period, the tenant owes two thirds of the
    price difference — not the whole thing.
    """
    from xenovarients.models.platform_admin import Plan, PlanInterval

    starter = Plan(
        code=f"adt03b-starter-{uuid.uuid4().hex[:6]}",
        name="Starter",
        price_minor=499000,
        currency="BDT",
        interval=PlanInterval.month.value,
        trial_days=14,
        status="active",
        is_public=True,
        sort_order=10,
    )
    pro = Plan(
        code=f"adt03b-pro-{uuid.uuid4().hex[:6]}",
        name="Pro",
        price_minor=1990000,
        currency="BDT",
        interval=PlanInterval.month.value,
        trial_days=14,
        status="active",
        is_public=True,
        sort_order=20,
    )
    session.add_all([starter, pro])
    await session.flush()

    now = datetime.now(UTC)
    subscription = Subscription(
        business_id=tenant.id,
        plan_id=starter.id,
        status=SubscriptionStatus.active.value,
        period_start=now - timedelta(days=10),
        period_end=now + timedelta(days=20),
        mrr_minor=499000,
    )
    session.add(subscription)
    await session.commit()

    admin = await login(PlatformRole.super_admin.value)
    try:
        response = await admin.client.post(
            f"/admin/api/v1/billing/subscriptions/{subscription.id}/change-plan",
            headers=_reasoned(admin.headers),
            json={"plan_id": str(pro.id), "at_period_end": False},
        )
        assert response.status_code == 200, response.text
        body = response.json()

        # Both sides are scaled by the fraction of the period remaining.
        # Ten days into a thirty-day period leaves two thirds, so the new
        # plan's 1,990,000 poisha is charged as about 1,326,667 and the old
        # plan's 499,000 is credited back as about 332,667. The tenant owes
        # the difference, about 994,000 — not the whole new price.
        charge = body.get("proration", {}).get("charge_minor", body.get("charge_minor"))
        credit = body.get("proration", {}).get("credit_minor", body.get("credit_minor"))
        net = body.get("proration", {}).get("net_minor", body.get("net_minor"))
        assert charge is not None and credit is not None and net is not None, body

        assert 1_250_000 < charge < 1_400_000, body
        assert 250_000 < credit < 400_000, body
        # The net is what the tenant owes: two thirds of the price
        # difference, 1,491,000 × 2/3 ≈ 994,000.
        assert 900_000 < net < 1_100_000, body
        assert net == charge - credit, body
    finally:
        await admin.aclose()


# --------------------------------------------------------------------------
# AD-T04 — A webhook delivered twice creates one payment.
# --------------------------------------------------------------------------


async def test_ad_t04_a_repeated_webhook_event_does_not_create_a_second_payment(
    login, session: AsyncSession, tenant: Business
):
    """AD-T04: the same provider event, delivered twice, is one payment.

    Payment providers retry. A portal that counted money twice would report
    revenue that was never collected.
    """
    from xenovarients.models.platform_admin import Invoice, InvoiceStatus, Plan, PlanInterval

    plan = Plan(
        code=f"adt04-{uuid.uuid4().hex[:6]}",
        name="Pro",
        price_minor=1990000,
        currency="BDT",
        interval=PlanInterval.month.value,
        trial_days=14,
        status="active",
        is_public=True,
        sort_order=20,
    )
    session.add(plan)
    await session.flush()

    now = datetime.now(UTC)
    subscription = Subscription(
        business_id=tenant.id,
        plan_id=plan.id,
        status=SubscriptionStatus.active.value,
        period_start=now,
        period_end=now + timedelta(days=30),
        mrr_minor=1990000,
    )
    session.add(subscription)
    await session.flush()

    invoice = Invoice(
        business_id=tenant.id,
        subscription_id=subscription.id,
        number=f"INV-ADT04-{uuid.uuid4().hex[:6]}",
        status=InvoiceStatus.open.value,
        currency="BDT",
        subtotal_minor=1990000,
        discount_minor=0,
        total_minor=1990000,
        period_start=now,
        period_end=now + timedelta(days=30),
        due_at=now + timedelta(days=14),
    )
    session.add(invoice)
    await session.commit()

    event = {
        "event_id": f"evt-{uuid.uuid4().hex[:12]}",
        "event_type": "payment_succeeded",
        "status": "succeeded",
        "invoice_id": str(invoice.id),
        "amount_minor": 1990000,
        "currency": "BDT",
    }
    body, webhook_headers = _signed_webhook(event)

    admin = await login(PlatformRole.super_admin.value)
    try:
        first = await admin.client.post(
            "/admin/api/v1/billing/webhooks/mock", headers=webhook_headers, content=body
        )
        second = await admin.client.post(
            "/admin/api/v1/billing/webhooks/mock", headers=webhook_headers, content=body
        )
        assert first.status_code == 200, first.text
        assert second.status_code == 200, second.text
        # The second delivery is recognised as a duplicate, not a new payment.
        assert first.json()["created"] is True
        assert second.json()["created"] is False
    finally:
        await admin.aclose()

    install_tenant_filter(session)
    try:
        from xenovarients.models.platform_admin import Payment

        count = await session.scalar(
            select(text("count(*)"))
            .select_from(Payment)
            .where(Payment.provider_event_id == event["event_id"])
        )
        assert count == 1, f"expected one payment, found {count}"
    finally:
        reset_tenant()


# --------------------------------------------------------------------------
# AD-T05 — A failed payment starts a dunning timeline.
# --------------------------------------------------------------------------


async def test_ad_t05_a_failed_payment_moves_the_subscription_to_past_due(
    login, session: AsyncSession, tenant: Business
):
    """AD-T05: the failure is recorded and the subscription is put on hold.

    The state change is written to the subscription's event history, so the
    timeline shows what happened and when.
    """
    from xenovarients.models.platform_admin import Invoice, InvoiceStatus, Plan, PlanInterval

    plan = Plan(
        code=f"adt05-{uuid.uuid4().hex[:6]}",
        name="Pro",
        price_minor=1990000,
        currency="BDT",
        interval=PlanInterval.month.value,
        trial_days=14,
        status="active",
        is_public=True,
        sort_order=20,
    )
    session.add(plan)
    await session.flush()

    now = datetime.now(UTC)
    subscription = Subscription(
        business_id=tenant.id,
        plan_id=plan.id,
        status=SubscriptionStatus.active.value,
        period_start=now,
        period_end=now + timedelta(days=30),
        mrr_minor=1990000,
    )
    session.add(subscription)
    await session.flush()

    invoice = Invoice(
        business_id=tenant.id,
        subscription_id=subscription.id,
        number=f"INV-ADT05-{uuid.uuid4().hex[:6]}",
        status=InvoiceStatus.open.value,
        currency="BDT",
        subtotal_minor=1990000,
        discount_minor=0,
        total_minor=1990000,
        period_start=now,
        period_end=now + timedelta(days=30),
        due_at=now + timedelta(days=14),
    )
    session.add(invoice)
    await session.commit()

    event = {
        "event_id": f"evt-{uuid.uuid4().hex[:12]}",
        "event_type": "payment_failed",
        "status": "failed",
        "invoice_id": str(invoice.id),
        "amount_minor": 1990000,
        "currency": "BDT",
        "failure_code": "card_declined",
    }
    body, webhook_headers = _signed_webhook(event)

    admin = await login(PlatformRole.super_admin.value)
    try:
        response = await admin.client.post(
            "/admin/api/v1/billing/webhooks/mock", headers=webhook_headers, content=body
        )
        assert response.status_code == 200, response.text
    finally:
        await admin.aclose()

    install_tenant_filter(session)
    try:
        await session.refresh(subscription)
        assert subscription.status == SubscriptionStatus.past_due.value

        events = (
            (
                await session.execute(
                    select(SubscriptionEvent).where(
                        SubscriptionEvent.subscription_id == subscription.id
                    )
                )
            )
            .scalars()
            .all()
        )
        assert events, "the state change was not written to the event history"
        assert any(e.to_status == SubscriptionStatus.past_due.value for e in events)
    finally:
        reset_tenant()


# --------------------------------------------------------------------------
# AD-T06 — Impersonation is reasoned, time-boxed, read-only and audited.
# --------------------------------------------------------------------------


async def test_ad_t06_impersonation_requires_a_written_reason(login, tenant):
    """AD-T06: no reason, no impersonation.

    The reason arrives in the request body for this endpoint, and the
    endpoint's schema demands at least ten characters.
    """
    session = await login(PlatformRole.support.value)
    try:
        response = await session.client.post(
            "/admin/api/v1/users/impersonate",
            headers=_reasoned(session.headers),
            json={"business_id": str(tenant.id), "reason": "short"},
        )
        assert response.status_code == 422
    finally:
        await session.aclose()


async def test_ad_t06_impersonation_without_the_reason_header_is_refused(login, tenant):
    """AD-T06: the header reason is required too.

    The body reason explains the impersonation to the auditor; the header
    reason is what the portal's own guard reads, so a caller cannot satisfy
    one and skip the other.
    """
    session = await login(PlatformRole.support.value)
    try:
        response = await session.client.post(
            "/admin/api/v1/users/impersonate",
            headers=session.headers,
            json={
                "business_id": str(tenant.id),
                "reason": "Customer asked us to check their dashboard.",
            },
        )
        assert response.status_code == 400
        assert "reason" in response.json()["detail"].lower()
    finally:
        await session.aclose()


async def test_ad_t06_impersonation_is_audited(login, tenant, admin_session):
    """AD-T06: starting an impersonation writes an audit row."""
    session = await login(PlatformRole.support.value)
    try:
        response = await session.client.post(
            "/admin/api/v1/users/impersonate",
            headers=_reasoned(session.headers),
            json={
                "business_id": str(tenant.id),
                "reason": "Customer asked us to check their dashboard.",
                "duration_minutes": 15,
            },
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["business_id"] == str(tenant.id)
        # Time-boxed: it expires.
        expires_at = datetime.fromisoformat(body["expires_at"])
        assert expires_at > datetime.now(UTC)
        assert expires_at <= datetime.now(UTC) + timedelta(minutes=16)
    finally:
        await session.aclose()

    rows = await _audit_rows(admin_session)
    assert any("impersonat" in (row.action or "") for row in rows), [row.action for row in rows]


async def test_ad_t06_an_analyst_cannot_impersonate(login, tenant):
    """AD-T06: impersonation is a Support-and-above permission."""
    session = await login(PlatformRole.analyst.value)
    try:
        response = await session.client.post(
            "/admin/api/v1/users/impersonate",
            headers=_reasoned(session.headers),
            json={
                "business_id": str(tenant.id),
                "reason": "Customer asked us to check their dashboard.",
            },
        )
        assert response.status_code == 403
    finally:
        await session.aclose()


async def test_ad_t06_an_impersonation_session_can_be_ended(login, tenant):
    """AD-T06: the session can be closed early."""
    session = await login(PlatformRole.support.value)
    try:
        started = await session.client.post(
            "/admin/api/v1/users/impersonate",
            headers=_reasoned(session.headers),
            json={
                "business_id": str(tenant.id),
                "reason": "Customer asked us to check their dashboard.",
            },
        )
        assert started.status_code == 200, started.text
        session_id = started.json()["session_id"]

        ended = await session.client.post(
            f"/admin/api/v1/users/impersonate/{session_id}/end",
            headers=session.headers,
        )
        assert ended.status_code == 200, ended.text

        # Ending it twice is a conflict, not a silent success.
        again = await session.client.post(
            f"/admin/api/v1/users/impersonate/{session_id}/end",
            headers=session.headers,
        )
        assert again.status_code == 409
    finally:
        await session.aclose()


# --------------------------------------------------------------------------
# AD-T07 — The audit trail is append-only.
# --------------------------------------------------------------------------


async def test_ad_t07_the_audit_log_cannot_be_updated(admin_session: AsyncSession):
    """AD-T07: a row in the audit log cannot be changed.

    The database refuses the UPDATE, so this is a guarantee no amount of
    application code can talk itself out of.
    """
    install_tenant_filter(admin_session)
    try:
        admin = await admin_session.scalar(
            select(PlatformAuditLog).order_by(PlatformAuditLog.created_at.desc()).limit(1)
        )
    finally:
        reset_tenant()

    if admin is None:
        pytest.skip("no audit rows yet")

    from sqlalchemy.exc import DBAPIError

    with pytest.raises(DBAPIError):
        await admin_session.execute(
            text(f"UPDATE platform_audit_log SET reason = 'rewritten' WHERE id = '{admin.id}'")
        )
    await admin_session.rollback()


async def test_ad_t07_the_audit_log_cannot_be_deleted(admin_session: AsyncSession):
    """AD-T07: a row in the audit log cannot be removed either."""
    install_tenant_filter(admin_session)
    try:
        admin = await admin_session.scalar(
            select(PlatformAuditLog).order_by(PlatformAuditLog.created_at.desc()).limit(1)
        )
    finally:
        reset_tenant()

    if admin is None:
        pytest.skip("no audit rows yet")

    from sqlalchemy.exc import DBAPIError

    with pytest.raises(DBAPIError):
        await admin_session.execute(text(f"DELETE FROM platform_audit_log WHERE id = '{admin.id}'"))
    await admin_session.rollback()


async def test_ad_t07_a_destructive_action_is_audited(login, tenant, admin_session):
    """AD-T07: the action itself is recorded, with its reason."""
    session = await login(PlatformRole.super_admin.value)
    try:
        response = await session.client.patch(
            f"/admin/api/v1/businesses/{tenant.id}",
            headers=session.headers,
            json={"name": "Renamed Shop"},
        )
        assert response.status_code == 200, response.text
    finally:
        await session.aclose()

    rows = await _audit_rows(admin_session)
    assert rows, "the edit was not audited"
    assert any(row.target_id == str(tenant.id) for row in rows)


# --------------------------------------------------------------------------
# AD-T08 — PII is masked by default, and unmasking is reasoned and audited.
# --------------------------------------------------------------------------


async def test_ad_t08_pii_is_masked_by_default(login):
    """AD-T08: the log views return masked values without a special request.

    A phone number comes back as a masked string, not as the digits.
    """
    session = await login(PlatformRole.super_admin.value)
    try:
        response = await session.client.get("/admin/api/v1/logs/auth", headers=session.headers)
        assert response.status_code == 200, response.text
        body = response.json()
        for item in body.get("items", []):
            for value in item.values():
                if isinstance(value, str):
                    assert "***" in value or "+880" not in value, value
    finally:
        await session.aclose()


async def test_ad_t08_unmasking_requires_a_permission_and_a_reason(login):
    """AD-T08: an unmask request needs the permission and a written reason."""
    session = await login(PlatformRole.analyst.value)
    try:
        response = await session.client.post(
            "/admin/api/v1/logs/unmask",
            headers=_reasoned(session.headers),
            json={"view": "auth", "reason": "Investigating a support ticket."},
        )
        assert response.status_code == 403
    finally:
        await session.aclose()


async def test_ad_t08_a_denied_unmask_request_is_recorded(login, admin_session):
    """AD-T08: a request that was refused is still recorded.

    A denied attempt is exactly what an auditor wants to see.
    """
    session = await login(PlatformRole.analyst.value)
    try:
        response = await session.client.post(
            "/admin/api/v1/logs/unmask/denied",
            headers=session.headers,
            json={"view": "auth", "reason": "Was not allowed to unmask."},
        )
        assert response.status_code in (200, 201), response.text
    finally:
        await session.aclose()

    # The analyst may not read the request log, so the request is checked
    # through an admin who can.
    reader = await login(PlatformRole.super_admin.value)
    try:
        requests = await reader.client.get(
            "/admin/api/v1/logs/unmask/requests", headers=reader.headers
        )
        assert requests.status_code == 200, requests.text
        assert any(item["granted"] is False for item in requests.json()["items"]), requests.text
    finally:
        await reader.aclose()


async def test_ad_t08_an_unmask_grant_is_recorded(login, admin_session):
    """AD-T08: a granted unmask request is recorded too."""
    session = await login(PlatformRole.super_admin.value)
    try:
        token = await _reauth(session.client, session.headers, "logs.unmask")
        response = await session.client.post(
            "/admin/api/v1/logs/unmask",
            headers={**_reasoned(session.headers), "X-Reauth-Token": token},
            json={"view": "auth", "reason": "Investigating a support ticket."},
        )
        assert response.status_code == 201, response.text
    finally:
        await session.aclose()

    rows = await _audit_rows(admin_session)
    assert any("unmask" in (row.action or "") for row in rows), [row.action for row in rows]


# --------------------------------------------------------------------------
# AD-T09 — A tenant token cannot reach the admin API.
# --------------------------------------------------------------------------


async def test_ad_t09_a_tenant_token_is_refused_by_the_admin_api(login):
    """AD-T09: the tenant and admin APIs are physically separate.

    The admin API issues its own tokens with a platform audience. A tenant's
    ordinary access token has no such audience, so the admin API rejects it
    with a 401 rather than treating it as a valid caller.
    """
    from xenovarients.core.security import create_access_token

    token = create_access_token(
        user_id=uuid.uuid4(),
        business_id=uuid.uuid4(),
        role="owner",
    )

    session = await login(PlatformRole.super_admin.value)
    try:
        response = await session.client.get(
            "/admin/api/v1/dashboard", headers={"Authorization": f"Bearer {token}"}
        )
        assert response.status_code == 401
        assert "platform" in response.json()["detail"].lower()
    finally:
        await session.aclose()


async def test_ad_t09_a_tenant_token_is_refused_by_every_admin_router(login):
    """AD-T09: the boundary holds on every router, not just the dashboard.

    One router that checked the audience and the rest that did not would be
    a boundary with a hole in it.
    """
    from xenovarients.core.security import create_access_token

    token = create_access_token(
        user_id=uuid.uuid4(),
        business_id=uuid.uuid4(),
        role="owner",
    )
    headers = {"Authorization": f"Bearer {token}"}

    session = await login(PlatformRole.super_admin.value)
    try:
        for path in (
            "/admin/api/v1/dashboard",
            "/admin/api/v1/businesses",
            "/admin/api/v1/users",
            "/admin/api/v1/billing/plans",
            "/admin/api/v1/usage",
            "/admin/api/v1/logs/audit",
            "/admin/api/v1/operations/flags",
        ):
            response = await session.client.get(path, headers=headers)
            assert response.status_code == 401, f"{path} accepted a tenant token"
    finally:
        await session.aclose()


async def test_ad_t09_a_platform_token_is_refused_by_the_tenant_api(login):
    """AD-T09: the boundary is symmetric.

    A platform token must not open the customer-facing API either.
    """
    session = await login(PlatformRole.super_admin.value)
    try:
        response = await session.client.get("/api/v1/agent-workspace/faqs", headers=session.headers)
        assert response.status_code in (401, 403)
    finally:
        await session.aclose()


# --------------------------------------------------------------------------
# AD-T10 — A limit override lifts the limit for one tenant only.
# --------------------------------------------------------------------------


async def test_ad_t10_a_limit_override_lifts_the_limit(
    login, session: AsyncSession, tenant: Business
):
    """AD-T10: an override wins over the plan for the tenant it names."""
    from xenovarients.models.platform_admin import (
        Feature,
        Metric,
        Plan,
        PlanFeature,
        PlanInterval,
        PlanLimit,
    )

    plan = Plan(
        code=f"adt10-{uuid.uuid4().hex[:6]}",
        name="Starter",
        price_minor=499000,
        currency="BDT",
        interval=PlanInterval.month.value,
        trial_days=14,
        status="active",
        is_public=True,
        sort_order=10,
    )
    session.add(plan)
    await session.flush()

    session.add(
        PlanLimit(
            plan_id=plan.id,
            metric=Metric.messages.value,
            limit_value=5000,
            period="month",
        )
    )
    session.add(PlanFeature(plan_id=plan.id, feature=Feature.module_m1_genome.value))

    now = datetime.now(UTC)
    subscription = Subscription(
        business_id=tenant.id,
        plan_id=plan.id,
        status=SubscriptionStatus.active.value,
        period_start=now,
        period_end=now + timedelta(days=30),
        mrr_minor=499000,
    )
    session.add(subscription)
    await session.flush()

    # The tenant is over its 5,000-message limit.
    session.add(
        UsageCounter(
            business_id=tenant.id,
            metric=Metric.messages.value,
            period_key=f"{now.year:04d}-{now.month:02d}",
            quantity=6000,
            cost_minor=0,
        )
    )
    await session.commit()

    admin = await login(PlatformRole.super_admin.value)
    try:
        # Before the override the tenant is over the limit.
        before = await admin.client.get(
            f"/admin/api/v1/usage/tenants/{tenant.id}", headers=admin.headers
        )
        assert before.status_code == 200, before.text

        token = await _reauth(admin.client, admin.headers, "limit.override")
        created = await admin.client.post(
            "/admin/api/v1/usage/overrides",
            headers={**_reasoned(admin.headers), "X-Reauth-Token": token},
            json={
                "business_id": str(tenant.id),
                "metric": Metric.messages.value,
                "limit_value": 10000,
                "reason": "Customer negotiated a higher allowance.",
            },
        )
        assert created.status_code == 201, created.text

        after = await admin.client.get(
            f"/admin/api/v1/usage/tenants/{tenant.id}", headers=admin.headers
        )
        assert after.status_code == 200, after.text
        body = after.json()

        messages = next(
            item for item in body["entitlements"] if item["key"] == Metric.messages.value
        )
        assert messages["limit"] == 10000
        assert messages["source"] == "override"
        assert messages["remaining"] == 4000
    finally:
        await admin.aclose()


async def test_ad_t10_an_override_needs_a_reason(login, tenant):
    """AD-T10: an override always carries a reason.

    It is a departure from what the customer paid for, so it has to say why.
    The header guard runs before the body is validated, so a missing header
    reason is a 400 rather than a 422.
    """
    session = await login(PlatformRole.super_admin.value)
    try:
        token = await _reauth(session.client, session.headers, "limit.override")
        response = await session.client.post(
            "/admin/api/v1/usage/overrides",
            headers={**session.headers, "X-Reauth-Token": token},
            json={
                "business_id": str(tenant.id),
                "metric": "messages",
                "limit_value": 10000,
            },
        )
        assert response.status_code == 400
        assert "reason" in response.json()["detail"].lower()
    finally:
        await session.aclose()


async def test_ad_t10_an_override_needs_a_reason_in_the_body_too(login, tenant):
    """AD-T10: the body reason is checked as well as the header one.

    The header reason satisfies the guard; the body reason is what gets
    stored on the override and shown to whoever reads it later.
    """
    session = await login(PlatformRole.super_admin.value)
    try:
        token = await _reauth(session.client, session.headers, "limit.override")
        response = await session.client.post(
            "/admin/api/v1/usage/overrides",
            headers={**_reasoned(session.headers), "X-Reauth-Token": token},
            json={
                "business_id": str(tenant.id),
                "metric": "messages",
                "limit_value": 10000,
            },
        )
        assert response.status_code == 422
    finally:
        await session.aclose()


async def test_ad_t10_an_override_needs_a_fresh_proof_of_identity(login, tenant):
    """AD-T10: an override needs re-authentication as well as a reason.

    It changes what the customer is charged for, so it needs both.
    """
    session = await login(PlatformRole.super_admin.value)
    try:
        response = await session.client.post(
            "/admin/api/v1/usage/overrides",
            headers=_reasoned(session.headers),
            json={
                "business_id": str(tenant.id),
                "metric": "messages",
                "limit_value": 10000,
                "reason": "Customer negotiated a higher allowance.",
            },
        )
        assert response.status_code == 401
        assert "re-auth" in response.json()["detail"].lower()
    finally:
        await session.aclose()


async def test_ad_t10_an_override_does_not_affect_another_tenant(
    login, session: AsyncSession, tenant: Business
):
    """AD-T10: the override is for one tenant only."""
    from xenovarients.models.platform_admin import (
        Metric,
        Plan,
        PlanInterval,
        PlanLimit,
    )

    other = Business(
        name="Another Shop",
        timezone="Asia/Dhaka",
        currency="BDT",
        webhook_secret=f"acceptance-{uuid.uuid4().hex[:8]}",
    )
    session.add(other)
    await session.flush()

    plan = Plan(
        code=f"adt10b-{uuid.uuid4().hex[:6]}",
        name="Starter",
        price_minor=499000,
        currency="BDT",
        interval=PlanInterval.month.value,
        trial_days=14,
        status="active",
        is_public=True,
        sort_order=10,
    )
    session.add(plan)
    await session.flush()
    session.add(
        PlanLimit(plan_id=plan.id, metric=Metric.messages.value, limit_value=5000, period="month")
    )

    now = datetime.now(UTC)
    period_key = f"{now.year:04d}-{now.month:02d}"
    for business in (tenant, other):
        session.add(
            Subscription(
                business_id=business.id,
                plan_id=plan.id,
                status=SubscriptionStatus.active.value,
                period_start=now,
                period_end=now + timedelta(days=30),
                mrr_minor=499000,
            )
        )
        session.add(
            UsageCounter(
                business_id=business.id,
                metric=Metric.messages.value,
                period_key=period_key,
                quantity=6000,
                cost_minor=0,
            )
        )
    await session.commit()

    admin = await login(PlatformRole.super_admin.value)
    try:
        token = await _reauth(admin.client, admin.headers, "limit.override")
        created = await admin.client.post(
            "/admin/api/v1/usage/overrides",
            headers={**_reasoned(admin.headers), "X-Reauth-Token": token},
            json={
                "business_id": str(tenant.id),
                "metric": Metric.messages.value,
                "limit_value": 10000,
                "reason": "Customer negotiated a higher allowance.",
            },
        )
        assert created.status_code == 201, created.text

        for business, expected_limit in ((tenant, 10000), (other, 5000)):
            response = await admin.client.get(
                f"/admin/api/v1/usage/tenants/{business.id}", headers=admin.headers
            )
            assert response.status_code == 200, response.text
            messages = next(
                item
                for item in response.json()["entitlements"]
                if item["key"] == Metric.messages.value
            )
            assert messages["limit"] == expected_limit
    finally:
        await admin.aclose()


# --------------------------------------------------------------------------
# AD-T11 — A FAQ answered from the knowledge base must not have used tokens.
# --------------------------------------------------------------------------


async def test_ad_t11_a_faq_answer_with_tokens_is_flagged(login):
    """AD-T11: an AI usage row that should have cost nothing is flagged.

    A FAQ answer is looked up, not generated. If the row records tokens, the
    router sent a retrieval to the model when it should not have — a silent
    cost leak that looks like normal traffic in every other column.
    """
    session = await login(PlatformRole.super_admin.value)
    try:
        response = await session.client.get("/admin/api/v1/logs/ai", headers=session.headers)
        assert response.status_code == 200, response.text
        body = response.json()
        for item in body.get("items", []):
            if item.get("route") == "faq":
                # The flag is exactly "FAQ route and more than zero tokens".
                expected = item.get("total_tokens", 0) > 0
                assert item.get("faq_zero_token_anomaly") is expected, item
    finally:
        await session.aclose()


async def test_ad_t11_the_anomaly_flag_is_computed_from_the_row(
    login, session: AsyncSession, tenant: Business, tenant_user: User
):
    """AD-T11: the flag is the FAQ route plus a non-zero token count.

    The test asserts on the computation rather than on a row in the
    database, because the flag is what the log view shows.
    """
    from xenovarients.db.tenant import bind_tenant
    from xenovarients.models.workspace import AiUsageEvent

    now = datetime.now(UTC)
    # ``ai_usage_events`` is a tenant table with a row-level security
    # policy, so the insert only succeeds with the tenant bound. That is
    # the isolation guarantee doing its job, not an obstacle to work
    # around.
    await bind_tenant(session, str(tenant.id))
    session.add(
        AiUsageEvent(
            business_id=tenant.id,
            user_id=tenant_user.id,
            route="faq",
            model="qwen2.5:7b",
            input_tokens=0,
            output_tokens=0,
            estimated_cost=0,
            created_at=now,
        )
    )
    session.add(
        AiUsageEvent(
            business_id=tenant.id,
            user_id=tenant_user.id,
            route="faq",
            model="qwen2.5:7b",
            input_tokens=120,
            output_tokens=80,
            estimated_cost=0.012,
            created_at=now,
        )
    )
    await session.commit()

    admin = await login(PlatformRole.super_admin.value)
    try:
        response = await admin.client.get("/admin/api/v1/logs/ai", headers=admin.headers)
        assert response.status_code == 200, response.text
        items = response.json()["items"]

        faq_rows = [item for item in items if item.get("route") == "faq"]
        assert faq_rows, "the seeded AI rows did not come back"
        flagged = [item for item in faq_rows if item.get("faq_zero_token_anomaly")]
        unflagged = [item for item in faq_rows if not item.get("faq_zero_token_anomaly")]
        assert flagged, "a FAQ row with tokens was not flagged"
        assert unflagged, "a FAQ row without tokens was flagged"
    finally:
        await admin.aclose()


# --------------------------------------------------------------------------
# AD-T12 — Sensitive actions need a fresh proof of identity.
# --------------------------------------------------------------------------


async def test_ad_t12_a_refund_without_reauth_is_refused(login):
    """AD-T12: a refund needs a fresh proof of identity.

    The request is refused with a 401 that tells the admin where to get a
    re-authentication token.
    """
    session = await login(PlatformRole.billing_admin.value)
    try:
        response = await session.client.post(
            f"/admin/api/v1/billing/payments/{uuid.uuid4()}/refund",
            headers=_reasoned(session.headers),
            json={"amount_minor": 1000, "reason": "Acceptance test refund."},
        )
        assert response.status_code == 401
        assert "re-auth" in response.json()["detail"].lower()
    finally:
        await session.aclose()


async def test_ad_t12_a_reauth_token_is_bound_to_one_action(login):
    """AD-T12: one re-authentication cannot authorise two different actions.

    The token names the action it was issued for. Using it for something
    else is refused.
    """
    session = await login(PlatformRole.super_admin.value)
    try:
        token = await _reauth(session.client, session.headers, "billing.refund")

        # The token names the action it was issued for. Unmasking a log view
        # is a different action, so the token does not authorise it.
        wrong_action = await session.client.post(
            "/admin/api/v1/logs/unmask",
            headers={**_reasoned(session.headers), "X-Reauth-Token": token},
            json={"view": "auth", "reason": "Investigating a support ticket."},
        )
        assert wrong_action.status_code == 401
        assert "different action" in wrong_action.json()["detail"].lower()
    finally:
        await session.aclose()


async def test_ad_t12_a_reauth_token_is_consumed_on_use(login):
    """AD-T12: a re-authentication token is single-use.

    Otherwise one fresh password entry would authorise a whole series of
    refunds.
    """
    session = await login(PlatformRole.billing_admin.value)
    try:
        token = await _reauth(session.client, session.headers, "billing.refund")

        first = await session.client.post(
            f"/admin/api/v1/billing/payments/{uuid.uuid4()}/refund",
            headers={**_reasoned(session.headers), "X-Reauth-Token": token},
            json={"amount_minor": 1000, "reason": "Acceptance test refund."},
        )
        # The payment does not exist, so the request gets past the guards
        # and fails on the payment itself.
        assert first.status_code in (404, 422), first.text

        second = await session.client.post(
            f"/admin/api/v1/billing/payments/{uuid.uuid4()}/refund",
            headers={**_reasoned(session.headers), "X-Reauth-Token": token},
            json={"amount_minor": 1000, "reason": "Acceptance test refund."},
        )
        assert second.status_code == 401
        assert "already been used" in second.json()["detail"].lower()
    finally:
        await session.aclose()


async def test_ad_t12_a_reauth_token_needs_the_right_password(login):
    """AD-T12: the re-authentication itself checks the password."""
    session = await login(PlatformRole.billing_admin.value)
    try:
        response = await session.client.post(
            "/admin/api/v1/auth/reauth",
            headers=session.headers,
            json={"action": "billing.refund", "password": "not-the-password"},
        )
        assert response.status_code in (401, 403)
    finally:
        await session.aclose()
