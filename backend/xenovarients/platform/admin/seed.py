"""Seed the platform with realistic demo data.

**What this is for.** The admin portal is a back office: nobody can judge
whether it works from an empty database, because an empty database has no
suspended tenants, no overdue invoices, no failed payments and no churn. The
charts are flat and the "needs attention" list is empty, which is exactly
what a broken implementation would also produce.

So the seed creates a platform that looks like a real one in its first year:
thirty-odd Bangladeshi shops with owners and staff, a spread of plans and
subscription states, usage that pushes some tenants over their limits, and
invoices and payments in every state the dashboard reports on.

**It is idempotent.** Running it twice does not double the data — the
businesses are keyed by name, and anything already there is left alone. That
matters because the natural workflow is "seed, poke at the portal, seed
again after changing the script".

Usage::

    python -m xenovarients.platform.admin.seed              # seed if empty
    python -m xenovarients.platform.admin.seed --reset      # wipe and reseed
    python -m xenovarients.platform.admin.seed --tenants 40

**The demo password.** Every seeded user gets the same password,
``DemoTenant!2026``. It is printed on purpose: this is demo data in a
development database, and a demo you cannot sign in to is not a demo. It is
never used against a production database — the script refuses to run if
``ENVIRONMENT`` says production.
"""

import argparse
import asyncio
import random
import sys
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from xenovarients.core.security import hash_password
from xenovarients.db.session import SessionLocal
from xenovarients.db.tenant import install_tenant_filter, reset_tenant
from xenovarients.models.platform_admin import (
    BusinessStatus,
    Feature,
    Invoice,
    InvoiceStatus,
    LimitPeriod,
    Metric,
    Payment,
    PaymentStatus,
    Plan,
    PlanFeature,
    PlanInterval,
    PlanLimit,
    Subscription,
    SubscriptionEvent,
    SubscriptionStatus,
    TenantStatus,
    UsageCounter,
)
from xenovarients.models.tenancy import (
    AuditLog,
    Business,
    BusinessMembership,
    Role,
    User,
)
from xenovarients.platform.admin.billing import monthly_equivalent_minor, period_end_for
from xenovarients.platform.admin.entitlements import current_period_key

#: The password every seeded tenant user gets. Development only.
DEMO_PASSWORD = "DemoTenant!2026"

#: A fixed seed so a rerun produces the same demo data.
RANDOM_SEED = 20261211

#: Bangladeshi shop names, spread across the trading categories that would
#: actually use a customer-genome and creator-commerce product.
SHOP_NAMES: tuple[str, ...] = (
    "Nila Boutique",
    "Rupkon Fashion House",
    "Shonno Electronics",
    "Meghna Ceramics",
    "Bashundhara Foods",
    "Chandpur Organics",
    "Titas Agro Farms",
    "Jamuna Handicrafts",
    "Padma Jewellers",
    "Karnaphuli Leatherworks",
    "Sundarban Honey Co.",
    "Barisal Spices",
    "Sylhet Tea Gardens",
    "Rangpur Ceramics Studio",
    "Dhaka Denim Works",
    "Chittagong Tea Traders",
    "Mymensingh Poultry",
    "Cumilla Furniture",
    "Narayanganj Textiles",
    "Khulna Frozen Foods",
    "Rajshahi Silk House",
    "Dinajpur Mango Farms",
    "Comilla Poultry",
    "Faridpur Date Sweets",
    "Pabna Saree Weavers",
    "Feni Jackfruit Products",
    "Noakhali Fish Feed",
    "Tangail Clay Pottery",
    "Brahmanbaria Bedsheets",
    "Satkhira Shrimp Farms",
    "Gaibandha Mango Preserve",
    "Kushtia Sugar Mills",
)

#: The owners' names. Bangladeshi given names with a family name.
OWNER_NAMES: tuple[str, ...] = (
    "Rumana Haque",
    "Tanvir Ahmed",
    "Nusrat Jahan",
    "Shahriar Alam",
    "Farhana Akter",
    "Imran Chowdhury",
    "Sabina Yasmin",
    "Rifat Mahmud",
    "Tahmina Begum",
    "Arif Hossain",
    "Rehana Khatun",
    "Sajid Rahman",
    "Momena Sultana",
    "Zahid Islam",
    "Shirin Sultana",
    "Kamrul Hasan",
    "Lamia Rahman",
    "Nazmul Haque",
    "Shahana Parvin",
    "Masud Rana",
)

#: A city per tenant, so the country and timezone look plausible.
CITIES: tuple[tuple[str, str], ...] = (
    ("Dhaka", "Asia/Dhaka"),
    ("Chittagong", "Asia/Dhaka"),
    ("Sylhet", "Asia/Dhaka"),
    ("Rajshahi", "Asia/Dhaka"),
    ("Khulna", "Asia/Dhaka"),
    ("Barisal", "Asia/Dhaka"),
    ("Rangpur", "Asia/Dhaka"),
    ("Mymensingh", "Asia/Dhaka"),
    ("Comilla", "Asia/Dhaka"),
    ("Narayanganj", "Asia/Dhaka"),
)

#: The modules a tenant may have switched on.
MODULES: tuple[str, ...] = ("m1_genome", "m2_creator", "m3_workspace")

#: The job titles given to a tenant's staff accounts.
STAFF_TITLES: tuple[str, ...] = ("Assistant", "Manager", "Associate")

#: The plans, with their prices in poisha (BDT minor units).
#:
#: A starter plan is 4,990 BDT a month; a pro plan is 19,900; an enterprise
#: plan is 49,900. The annual plan is priced at ten months of the monthly one,
#: which is the usual trade — two months free for paying up front.
PLAN_SPECS: tuple[dict[str, Any], ...] = (
    {
        "code": "starter",
        "name": "Starter",
        "description": "One shop, one workspace, the core genome tools.",
        "price_minor": 499000,
        "interval": PlanInterval.month.value,
        "trial_days": 14,
        "sort_order": 10,
        "limits": {
            Metric.messages.value: 5000,
            Metric.restock_batches.value: 50,
            Metric.review_requests.value: 500,
            Metric.ai_chat_requests.value: 500,
            Metric.ad_connections.value: 1,
            Metric.staff_seats.value: 2,
        },
        "features": (
            Feature.module_m1_genome.value,
            Feature.influencer_suggestions.value,
        ),
    },
    {
        "code": "pro",
        "name": "Pro",
        "description": "For a growing shop: creator commerce and the workspace.",
        "price_minor": 1990000,
        "interval": PlanInterval.month.value,
        "trial_days": 14,
        "sort_order": 20,
        "limits": {
            Metric.messages.value: 50000,
            Metric.restock_batches.value: 500,
            Metric.review_requests.value: 5000,
            Metric.ai_chat_requests.value: 5000,
            Metric.ad_connections.value: 5,
            Metric.staff_seats.value: 10,
        },
        "features": (
            Feature.module_m1_genome.value,
            Feature.module_m2_creator.value,
            Feature.module_m3_workspace.value,
            Feature.influencer_suggestions.value,
            Feature.meta_ad_data_tier.value,
        ),
    },
    {
        "code": "enterprise",
        "name": "Enterprise",
        "description": "Unlimited seats, ad data tier, PII unmasking.",
        "price_minor": 4990000,
        "interval": PlanInterval.month.value,
        "trial_days": 30,
        "sort_order": 30,
        "limits": {
            Metric.messages.value: -1,
            Metric.restock_batches.value: -1,
            Metric.review_requests.value: -1,
            Metric.ai_chat_requests.value: 50000,
            Metric.ad_connections.value: 25,
            Metric.staff_seats.value: -1,
        },
        "features": (
            Feature.module_m1_genome.value,
            Feature.module_m2_creator.value,
            Feature.module_m3_workspace.value,
            Feature.influencer_suggestions.value,
            Feature.meta_ad_data_tier.value,
            Feature.unmask_pii.value,
        ),
    },
    {
        "code": "pro-annual",
        "name": "Pro Annual",
        "description": "Pro, billed once a year. Two months free.",
        "price_minor": 19900000,
        "interval": PlanInterval.year.value,
        "trial_days": 14,
        "sort_order": 40,
        "limits": {
            Metric.messages.value: 50000,
            Metric.restock_batches.value: 500,
            Metric.review_requests.value: 5000,
            Metric.ai_chat_requests.value: 5000,
            Metric.ad_connections.value: 5,
            Metric.staff_seats.value: 10,
        },
        "features": (
            Feature.module_m1_genome.value,
            Feature.module_m2_creator.value,
            Feature.module_m3_workspace.value,
            Feature.influencer_suggestions.value,
            Feature.meta_ad_data_tier.value,
        ),
    },
)

#: How the tenants are spread across their states. The counts add up to the
#: number of tenants requested; the last bucket takes the remainder.
#:
#: The mix is chosen so every dashboard panel has something in it: churned
#: tenants for the churn rate, trials for the conversion rate, past-due and
#: paused subscriptions for the attention list.
STATE_MIX: tuple[tuple[str, int], ...] = (
    (SubscriptionStatus.active.value, 12),
    (SubscriptionStatus.trialing.value, 7),
    (SubscriptionStatus.past_due.value, 3),
    (SubscriptionStatus.paused.value, 2),
    (SubscriptionStatus.canceled.value, 3),
)


def _plan_for_status(status: str, rng: random.Random) -> int:
    """Which plan a tenant in a given state is on."""
    if status == SubscriptionStatus.canceled.value:
        return rng.choice([0, 1])
    if status == SubscriptionStatus.trialing.value:
        return rng.choice([0, 1, 1, 3])
    if status == SubscriptionStatus.past_due.value:
        return rng.choice([1, 2])
    return rng.choice([0, 1, 1, 2, 3])


def _slug(name: str) -> str:
    """A URL-safe key for a shop name."""
    out = []
    previous_dash = False
    for char in name.lower():
        if char.isalnum():
            out.append(char)
            previous_dash = False
        elif not previous_dash:
            out.append("-")
            previous_dash = True
    return "".join(out).strip("-")


async def seed_plans(session: AsyncSession) -> dict[str, Plan]:
    """Create the plans, their limits and their features."""
    plans: dict[str, Plan] = {}
    for spec in PLAN_SPECS:
        plan = await session.scalar(select(Plan).where(Plan.code == spec["code"]))
        if plan is None:
            plan = Plan(
                code=spec["code"],
                name=spec["name"],
                description=spec["description"],
                price_minor=spec["price_minor"],
                currency="BDT",
                interval=spec["interval"],
                trial_days=spec["trial_days"],
                status="active",
                is_public=True,
                sort_order=spec["sort_order"],
            )
            session.add(plan)
            await session.flush()

        # The limits and features are replaced, not merged: a plan's allowance
        # is the plan's allowance, and a leftover row from an earlier seed run
        # would silently widen it.
        await session.execute(delete(PlanLimit).where(PlanLimit.plan_id == plan.id))
        await session.execute(delete(PlanFeature).where(PlanFeature.plan_id == plan.id))
        for metric, limit_value in spec["limits"].items():
            session.add(
                PlanLimit(
                    plan_id=plan.id,
                    metric=metric,
                    limit_value=limit_value,
                    period=(
                        LimitPeriod.total.value
                        if metric in (Metric.staff_seats.value, Metric.ad_connections.value)
                        else LimitPeriod.month.value
                    ),
                )
            )
        for feature in spec["features"]:
            session.add(PlanFeature(plan_id=plan.id, feature=feature))

        plans[spec["code"]] = plan
    await session.flush()
    return plans


async def _tenant_already_seeded(session: AsyncSession, name: str) -> bool:
    """Whether a shop with this name already exists."""
    business = await session.scalar(select(Business).where(Business.name == name))
    if business is None:
        return False
    return (
        await session.scalar(select(TenantStatus.id).where(TenantStatus.business_id == business.id))
        is not None
    )


async def seed_tenant(
    session: AsyncSession,
    *,
    name: str,
    owner_name: str,
    city: str,
    timezone: str,
    plan: Plan,
    status: str,
    rng: random.Random,
    index: int,
) -> uuid.UUID:
    """Create one tenant with its owner, membership, subscription and usage."""
    # When the tenant joined. It is in the past, spread over the year, so the
    # dashboard's "created this month" and the MRR history both have a shape
    # rather than a single point at today.
    started = datetime.now(UTC) - timedelta(days=rng.randint(20, 330))

    business = Business(
        name=name,
        timezone=timezone,
        currency="BDT",
        settings={"city": city, "source": "seed"},
        webhook_secret=f"seed-{uuid.uuid4().hex}",
        created_at=started,
    )
    session.add(business)
    await session.flush()

    # The owner is a real user with a real password hash, so the demo tenant
    # can be signed into as a tenant and compared with the portal's view.
    email = f"owner+{_slug(name)}@example.com"
    owner = await session.scalar(select(User).where(User.email == email))
    if owner is None:
        owner = User(
            email=email,
            name=owner_name,
            password_hash=hash_password(DEMO_PASSWORD),
            is_active=True,
        )
        session.add(owner)
        await session.flush()

    session.add(
        BusinessMembership(business_id=business.id, user_id=owner.id, role=Role.owner.value)
    )

    # A couple of staff on the bigger tenants, so the members tab has content.
    if rng.random() < 0.5:
        for seat in range(rng.randint(1, 3)):
            staff_email = f"staff+{_slug(name)}+{seat}@example.com"
            staff = await session.scalar(select(User).where(User.email == staff_email))
            if staff is None:
                staff = User(
                    email=staff_email,
                    name=f"{owner_name.split()[0]} {STAFF_TITLES[seat % len(STAFF_TITLES)]}",
                    password_hash=hash_password(DEMO_PASSWORD),
                    is_active=rng.random() > 0.2,
                )
                session.add(staff)
                await session.flush()
            session.add(
                BusinessMembership(business_id=business.id, user_id=staff.id, role=Role.staff.value)
            )

    # The modules a tenant has switched on. Not everyone uses everything, and
    # a demo where every tenant has all three modules looks fake.
    module_count = rng.choice([1, 2, 2, 3])
    modules = sorted(rng.sample(MODULES, module_count))

    tenant_status = TenantStatus(
        business_id=business.id,
        status=(
            BusinessStatus.churned.value
            if status == SubscriptionStatus.canceled.value
            else BusinessStatus.active.value
            if status == SubscriptionStatus.active.value
            else BusinessStatus.trial.value
            if status == SubscriptionStatus.trialing.value
            else BusinessStatus.suspended.value
        ),
        country="BD",
        phone=f"+8801{rng.randint(300000000, 999999999)}",
        modules=modules,
        trial_ends_at=(
            datetime.now(UTC) + timedelta(days=plan.trial_days)
            if status == SubscriptionStatus.trialing.value
            else None
        ),
        created_at=started,
    )
    session.add(tenant_status)
    await session.flush()

    # The subscription. It starts when the tenant joined.
    period_start = started
    period_end = period_end_for(plan, period_start)
    trial_end = started + timedelta(days=plan.trial_days) if plan.trial_days else None

    mrr = monthly_equivalent_minor(plan)
    if rng.random() < 0.25:
        # A discount — a coupon, a launch offer, a goodwill gesture.
        mrr = mrr * rng.choice([80, 85, 90]) // 100

    canceled_at = None
    if status == SubscriptionStatus.canceled.value:
        canceled_at = datetime.now(UTC) - timedelta(days=rng.randint(5, 120))

    subscription = Subscription(
        business_id=business.id,
        plan_id=plan.id,
        status=status,
        period_start=period_start,
        period_end=period_end,
        trial_end=trial_end,
        canceled_at=canceled_at,
        mrr_minor=mrr,
        discount_percent=rng.choice([0, 0, 10, 15, 20]) if rng.random() < 0.3 else 0,
        # The MRR report reconstructs history from ``created_at``, so the row
        # has to be backdated as well as its period dates. Without this the
        # report shows twelve empty months and one spike, which is not a
        # platform that has been running for a year.
        created_at=started,
    )
    session.add(subscription)
    await session.flush()

    session.add(
        SubscriptionEvent(
            subscription_id=subscription.id,
            business_id=business.id,
            event_type="subscription.created",
            to_status=status,
            reason="Seeded demo subscription.",
            metadata_json={"plan_code": plan.code},
            created_at=started,
        )
    )
    if status != SubscriptionStatus.active.value:
        session.add(
            SubscriptionEvent(
                subscription_id=subscription.id,
                business_id=business.id,
                event_type=f"status.{status}",
                from_status=SubscriptionStatus.active.value,
                to_status=status,
                reason="Seeded demo state.",
                metadata_json={},
                # The state change happened later than the subscription did:
                # a tenant does not cancel on the day it signs up.
                created_at=started + timedelta(days=rng.randint(20, 90)),
            )
        )

    # Usage. Some tenants are close to their limit, some are over it — that
    # is what puts them on the dashboard's needs-attention list.
    await _seed_usage(session, business.id, plan, rng, started)

    # Invoices and payments for the tenants that are paying.
    if status in (
        SubscriptionStatus.active.value,
        SubscriptionStatus.past_due.value,
        SubscriptionStatus.paused.value,
    ):
        await _seed_billing(session, business.id, subscription, plan, mrr, status, rng)

    return business.id


async def _seed_usage(
    session: AsyncSession,
    business_id: uuid.UUID,
    plan: Plan,
    rng: random.Random,
    started: datetime,
) -> None:
    """Write usage counters for one tenant."""
    limits = {
        row.metric: row.limit_value
        for row in (
            await session.scalars(select(PlanLimit).where(PlanLimit.plan_id == plan.id))
        ).all()
    }
    for metric, limit_value in limits.items():
        if limit_value <= 0:
            # An unlimited metric still records a count, so the usage view has
            # a number to show rather than a blank.
            quantity = rng.randint(100, 5000)
        else:
            roll = rng.random()
            if roll < 0.12:
                # Over the limit: this is what the attention list picks up.
                quantity = int(limit_value * rng.uniform(1.05, 1.4))
            elif roll < 0.35:
                # Close to the limit: the 80% warning.
                quantity = int(limit_value * rng.uniform(0.82, 0.99))
            else:
                quantity = int(limit_value * rng.uniform(0.05, 0.7))

        session.add(
            UsageCounter(
                business_id=business_id,
                metric=metric,
                period_key=current_period_key(metric),
                quantity=quantity,
                cost_minor=(
                    quantity * rng.randint(2, 40) if metric == Metric.ai_chat_requests.value else 0
                ),
                # The counter belongs to the period the tenant was in, not to
                # the moment the seed happened to run.
                created_at=started,
            )
        )


async def _seed_billing(
    session: AsyncSession,
    business_id: uuid.UUID,
    subscription: Subscription,
    plan: Plan,
    mrr: int,
    status: str,
    rng: random.Random,
) -> None:
    """Write invoices and payments for one tenant."""
    total = plan.price_minor
    if subscription.discount_percent:
        total = total * (100 - subscription.discount_percent) // 100

    # An annual plan is billed once a year, not once a month, so its invoice
    # covers the whole year and is worth the whole year's price.
    annual = plan.interval == PlanInterval.year.value
    period_days = 365 if annual else 30

    # The invoices run backwards from the current billing period.
    #
    # Anchoring them to the subscription's start instead would leave the
    # most recent months empty: a tenant that joined twenty days ago has
    # one period, so its only invoice would be dated three weeks into the
    # past, and nothing would ever land in the current month. Running
    # backwards from today means the newest invoice is always the one being
    # collected now, and the older ones step back from there.
    now = datetime.now(UTC)
    subscribed_periods = max(1, (now - subscription.period_start).days // period_days)
    invoice_count = min(subscribed_periods, rng.randint(2, 12))

    # The current invoice is dated a few days into the past rather than
    # exactly today. Billing happens on a tenant's own day, not all on one
    # day, so dating every current invoice "now" would put a month's
    # revenue into a single day and make the revenue chart a cliff.
    current_offset = timedelta(days=rng.randint(1, 20))

    for index in range(invoice_count):
        # ``index`` counts backwards from the current period.
        age = invoice_count - 1 - index
        issued = now - current_offset - timedelta(days=period_days * age)
        period_end = period_end_for(plan, issued)
        due = issued + timedelta(days=14)
        number = f"INV-{business_id.hex[:8].upper()}-{index:02d}"

        # A payment cannot be dated in the future, so the settlement date is
        # clamped to now. The newest invoice is issued today, so its payment
        # lands today or a few days back.
        settled_at = min(issued + timedelta(days=rng.randint(1, 10)), now)

        # Every invoice but the newest is settled — the money for that period
        # came in.
        #
        # The newest one is the interesting case. Most subscriptions are
        # charged automatically, so their current invoice is already paid;
        # the ones that are not are the manual-payment and dunning cases,
        # which is what the attention list is for. A platform where every
        # current invoice is open looks like nothing has ever been collected.
        if index < invoice_count - 1:
            invoice_status = InvoiceStatus.paid.value
            paid_at = settled_at
        elif status == SubscriptionStatus.past_due.value:
            invoice_status = InvoiceStatus.open.value
            paid_at = None
        elif status == SubscriptionStatus.paused.value:
            # A paused subscription is not being charged.
            invoice_status = InvoiceStatus.open.value
            paid_at = None
        elif rng.random() < 0.75:
            invoice_status = InvoiceStatus.paid.value
            paid_at = settled_at
        else:
            invoice_status = InvoiceStatus.open.value
            paid_at = None

        invoice = Invoice(
            business_id=business_id,
            subscription_id=subscription.id,
            number=number,
            status=invoice_status,
            currency="BDT",
            subtotal_minor=total,
            discount_minor=plan.price_minor - total,
            total_minor=total,
            period_start=issued,
            period_end=period_end,
            due_at=due,
            paid_at=paid_at,
            # The invoice was issued in the past, so the row's own timestamps
            # have to be in the past too.
            created_at=issued,
        )
        session.add(invoice)
        await session.flush()

        if invoice_status == InvoiceStatus.paid.value:
            session.add(
                Payment(
                    business_id=business_id,
                    invoice_id=invoice.id,
                    subscription_id=subscription.id,
                    provider="mock",
                    provider_event_id=f"seed-pay-{number}",
                    provider_payment_id=f"mockpi_{uuid.uuid4().hex[:12]}",
                    status=PaymentStatus.succeeded.value,
                    amount_minor=total,
                    currency="BDT",
                    metadata_json={"seeded": True},
                    # The revenue report buckets collected money by when the
                    # payment was *made*, so a payment row stamped at insert
                    # time would pile every tenant's whole history into the
                    # current month.
                    created_at=paid_at,
                )
            )
        elif status == SubscriptionStatus.past_due.value:
            # A failed attempt, then the invoice left open. This is what puts
            # the tenant on the dashboard's attention list as a critical
            # billing problem.
            session.add(
                Payment(
                    business_id=business_id,
                    invoice_id=invoice.id,
                    subscription_id=subscription.id,
                    provider="mock",
                    provider_event_id=f"seed-fail-{number}",
                    status=PaymentStatus.failed.value,
                    amount_minor=total,
                    currency="BDT",
                    failure_code="card_declined",
                    failure_message="The card was declined by the issuer.",
                    metadata_json={"seeded": True},
                    created_at=issued,
                )
            )


#: The append-only triggers the reset has to lift.
#:
#: ``subscription_events``, ``platform_audit_log`` and ``audit_log`` are
#: append-only by design — a subscription's history and an audit trail are
#: records of what happened and must not be editable. That guarantee is
#: enforced by a trigger, and a cascading delete fires it too, so the reset
#: cannot remove a seeded tenant without lifting the trigger first.
#:
#: Lifting it needs the table owner, which the application role is not. So
#: the reset connects with the migration URL — the same owner connection
#: Alembic uses — and does the whole thing there. The trigger is dropped and
#: recreated around the delete; if the delete fails, the trigger goes back,
#: because leaving the database without it would quietly remove the
#: append-only guarantee from every future request.
APPEND_ONLY_TRIGGERS: tuple[tuple[str, str], ...] = (
    ("subscription_events", "trg_subscription_events_no_update"),
    ("platform_audit_log", "trg_platform_audit_log_no_update"),
    ("audit_log", "trg_audit_log_no_update"),
)


async def _restore_append_only_triggers(engine: Any) -> None:
    """Put the append-only triggers back.

    Called on its own connection so that it works even when the delete that
    needed the triggers lifted has failed and aborted its transaction.
    """
    async with engine.begin() as conn:
        for table, trigger in APPEND_ONLY_TRIGGERS:
            await conn.execute(text(f"DROP TRIGGER IF EXISTS {trigger} ON {table}"))
            await conn.execute(
                text(
                    f"CREATE TRIGGER {trigger} BEFORE UPDATE OR DELETE ON {table} "
                    f"FOR EACH ROW EXECUTE FUNCTION xenovarients_forbid_mutation()"
                )
            )


async def _delete_tenants(conn: Any, business_ids: list[Any]) -> None:
    """Delete every row belonging to a set of tenants.

    The order matters: the child rows go first because the tables are joined
    by foreign keys with cascading deletes, and the append-only trigger
    fires on a cascading delete too.

    ``audit_log`` is the exception to the cascade. Its foreign key is
    ``RESTRICT`` rather than ``CASCADE``, on purpose: the product says a
    business with audit history is deactivated, not deleted. So the audit
    rows are deleted explicitly here, with the append-only trigger lifted
    around the whole operation.
    """
    for business_id in business_ids:
        await conn.execute(delete(UsageCounter).where(UsageCounter.business_id == business_id))
        await conn.execute(
            delete(SubscriptionEvent).where(SubscriptionEvent.business_id == business_id)
        )
        await conn.execute(delete(Payment).where(Payment.business_id == business_id))
        await conn.execute(delete(Invoice).where(Invoice.business_id == business_id))
        await conn.execute(delete(Subscription).where(Subscription.business_id == business_id))
        await conn.execute(delete(TenantStatus).where(TenantStatus.business_id == business_id))
        await conn.execute(
            delete(BusinessMembership).where(BusinessMembership.business_id == business_id)
        )
        await conn.execute(delete(AuditLog).where(AuditLog.business_id == business_id))
        await conn.execute(delete(Business).where(Business.id == business_id))


async def _delete_plans(conn: Any, plan_ids: list[Any]) -> None:
    """Delete a set of plans and their limits and features."""
    if not plan_ids:
        return
    await conn.execute(delete(PlanLimit).where(PlanLimit.plan_id.in_(plan_ids)))
    await conn.execute(delete(PlanFeature).where(PlanFeature.plan_id.in_(plan_ids)))
    await conn.execute(delete(Plan).where(Plan.id.in_(plan_ids)))


async def reset(session: AsyncSession, *, purge: bool = False) -> None:
    """Remove the demo data, so the seed can start from nothing.

    **What counts as demo data.** Two things are removed: the tenants this
    script created (marked in their webhook secret), and any tenant whose
    subscription points at a plan this script owns. The second rule matters
    because the test scripts that exercise the admin API create their own
    throwaway plans and tenants — without it, those leftovers sit in the
    database and the dashboard reports a platform that never existed.

    **The safety guard.** A business is only demo data if it is marked as such
    or is attached to one of the demo plans. A real tenant on a real plan is
    left alone, so running the reset against a populated database removes the
    demo rows and nothing else.

    ``purge`` drops that guard and removes every tenant, plan and
    subscription in the database. It is for a development database that has
    accumulated debris from test runs, and it is why the command line flag
    behind it is called ``--purge`` rather than ``--reset``.
    """
    from xenovarients.core.config import get_settings

    settings = get_settings()
    owner_url = settings.migration_database_url or settings.database_url
    if not owner_url:
        print(
            "The reset needs the owner connection. Set MIGRATION_DATABASE_URL.",
            file=sys.stderr,
        )
        raise SystemExit(1)

    demo_plan_codes = tuple(spec["code"] for spec in PLAN_SPECS)

    owner_engine = create_async_engine(str(owner_url))
    try:
        async with owner_engine.connect() as conn:
            for table, trigger in APPEND_ONLY_TRIGGERS:
                await conn.execute(text(f"DROP TRIGGER IF EXISTS {trigger} ON {table}"))
            await conn.commit()

            try:
                # Only ids are selected throughout: this is a raw connection,
                # so it returns rows rather than ORM objects.
                if purge:
                    business_ids = (await conn.execute(select(Business.id))).scalars().all()
                    plan_ids = (await conn.execute(select(Plan.id))).scalars().all()
                else:
                    demo_plan_ids = (
                        (await conn.execute(select(Plan.id).where(Plan.code.in_(demo_plan_codes))))
                        .scalars()
                        .all()
                    )

                    # A business is demo data when it is marked as seeded, or
                    # when it holds a subscription on one of the demo plans.
                    business_ids = (
                        (
                            await conn.execute(
                                select(Business.id).where(Business.webhook_secret.like("seed-%"))
                            )
                        )
                        .scalars()
                        .all()
                    )
                    if demo_plan_ids:
                        plan_tenants = (
                            (
                                await conn.execute(
                                    select(Subscription.business_id).where(
                                        Subscription.plan_id.in_(demo_plan_ids)
                                    )
                                )
                            )
                            .scalars()
                            .all()
                        )
                        business_ids = list({*business_ids, *plan_tenants})
                    plan_ids = demo_plan_ids

                await _delete_tenants(conn, business_ids)
                await conn.commit()

                # The demo plans themselves, so a rerun starts from a clean
                # catalogue rather than inheriting limits from an earlier
                # version of the script.
                await _delete_plans(conn, plan_ids)
                await conn.commit()
            except Exception:
                # Roll the failed transaction back before leaving, so the
                # connection is not left in an aborted state.
                await conn.rollback()
                raise
    finally:
        # The append-only triggers go back on a *fresh* connection.
        #
        # They cannot go back on the one that just failed: a PostgreSQL
        # transaction that hit an error is aborted, and every command in it
        # is refused until it ends. Restoring on a new connection is the only
        # way to be sure the guarantee comes back even when the delete
        # failed — which is exactly when it matters most.
        await _restore_append_only_triggers(owner_engine)
        await owner_engine.dispose()

    # The demo users are removed by email, so a reseed does not leave
    # orphaned accounts behind.
    users = (
        await session.scalars(select(User).where(User.email.like("owner+%@example.com")))
    ).all()
    for user in users:
        await session.execute(
            delete(BusinessMembership).where(BusinessMembership.user_id == user.id)
        )
        await session.execute(delete(User).where(User.id == user.id))
    await session.execute(delete(User).where(User.email.like("staff+%@example.com")))
    await session.commit()
    print(f"Removed {len(business_ids)} tenants.")


async def run(tenant_count: int, do_reset: bool, do_purge: bool = False) -> None:
    """Seed the platform."""
    rng = random.Random(RANDOM_SEED)

    async with SessionLocal() as session:
        install_tenant_filter(session)
        try:
            if do_reset or do_purge:
                await reset(session, purge=do_purge)

            plans = await seed_plans(session)
            await session.commit()
            print(f"Seeded {len(plans)} plans.")

            # The status mix is scaled to the number of tenants asked for.
            statuses: list[str] = []
            for status, count in STATE_MIX:
                statuses.extend([status] * count)
            if len(statuses) < tenant_count:
                statuses.extend([SubscriptionStatus.active.value] * (tenant_count - len(statuses)))
            statuses = statuses[:tenant_count]
            rng.shuffle(statuses)

            created = 0
            for index in range(tenant_count):
                name = SHOP_NAMES[index % len(SHOP_NAMES)]
                if index >= len(SHOP_NAMES):
                    name = f"{name} {index // len(SHOP_NAMES) + 1}"
                status = statuses[index]

                if await _tenant_already_seeded(session, name):
                    continue

                spec = PLAN_SPECS[_plan_for_status(status, rng)]
                await seed_tenant(
                    session,
                    name=name,
                    owner_name=OWNER_NAMES[index % len(OWNER_NAMES)],
                    city=CITIES[index % len(CITIES)][0],
                    timezone=CITIES[index % len(CITIES)][1],
                    plan=plans[spec["code"]],
                    status=status,
                    rng=rng,
                    index=index,
                )
                created += 1

            await session.commit()
            print(f"Seeded {created} tenants.")
        finally:
            reset_tenant()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="xenovarients.platform.admin.seed",
        description="Seed the platform with realistic demo data.",
    )
    parser.add_argument("--tenants", type=int, default=30, help="How many tenants to seed.")
    parser.add_argument("--reset", action="store_true", help="Remove the seeded demo data first.")
    parser.add_argument(
        "--purge",
        action="store_true",
        help=(
            "Remove every tenant, plan and subscription before seeding. This "
            "empties the whole database of customer data, so it is for a "
            "development database only."
        ),
    )
    args = parser.parse_args(argv)

    # A demo password in a production database would be a real hole, so the
    # script refuses rather than leaving that to a careful reader.
    from xenovarients.core.config import get_settings

    settings = get_settings()
    if getattr(settings, "environment", "").lower() == "production":
        print("Refusing to seed demo data in a production environment.", file=sys.stderr)
        raise SystemExit(1)

    asyncio.run(run(args.tenants, args.reset, args.purge))
    print(f"\nEvery seeded tenant user has the password: {DEMO_PASSWORD}")


if __name__ == "__main__":
    main()
