"""Repeat Buyers with real PostgreSQL, the restricted role, and a merchant CSV."""

import csv
import io
import json
from datetime import UTC, datetime, timedelta
from secrets import token_urlsafe
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select

from xenovarients.db.session import SessionLocal
from xenovarients.db.tenant import bind_tenant, reset_tenant
from xenovarients.jobs import runner
from xenovarients.models.outbound import OutboundMessage
from xenovarients.models.platform import JobState, ScheduledJob
from xenovarients.models.tenancy import AuditLog
from xenovarients.platform.order_import import COLUMNS, IMPORT_ACTION
from xenovarients.platform.scheduler import schedule

pytestmark = pytest.mark.integration

BASE = "/api/v1/customer-genome"
IMPORT = BASE + "/order-imports"
BUYERS = BASE + "/repeat-buyers"


async def _owner(client: AsyncClient) -> tuple[UUID, dict[str, str]]:
    signup = await client.post(
        "/api/v1/auth/signup",
        json={
            "email": f"buyer-{uuid4().hex[:12]}@example.com",
            "password": token_urlsafe(24),
            "name": "Repeat Buyer Test Owner",
            "business_name": "Repeat Buyer Test Company",
        },
    )
    assert signup.status_code == 201, signup.text
    body = signup.json()
    return UUID(body["business_id"]), {"Authorization": f"Bearer {body['access_token']}"}


def _file(rows: list[dict[str, str]]) -> dict[str, tuple[str, bytes, str]]:
    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=COLUMNS)
    writer.writeheader()
    writer.writerows(rows)
    return {"file": ("orders.csv", output.getvalue().encode(), "text/csv")}


async def _preview(client, headers, files):
    response = await client.post(IMPORT + "/preview", headers=headers, files=files)
    assert response.status_code == 200, response.text
    return response.json()


async def _confirm(client, headers, files, token):
    return await client.post(
        IMPORT + "/confirm", headers=headers, files=files, data={"confirmation": token}
    )


async def test_import_powers_repeat_list_history_and_filters(client, schema):
    business_id, headers = await _owner(client)
    _, other = await _owner(client)
    now = datetime.now(UTC).replace(microsecond=0)

    def order(order_id: str, customer_id: str, name: str, **overrides: str) -> dict[str, str]:
        return {
            "source_order_id": order_id,
            "source_customer_id": customer_id,
            "customer_name": name,
            "ordered_at": now.isoformat(),
            "updated_at": now.isoformat(),
            "status": "paid",
            "total_amount": "1200.00",
            "currency": "BDT",
            **overrides,
        }

    first = order("101", "A", "=Test Buyer", phone="01712345678")
    second = order(
        "102",
        "A",
        "=Test Buyer",
        refund_amount="200.00",
        items=json.dumps(
            [{"product_id": "K1", "product_name": "Kurta", "quantity": 1, "line_total": "1200.00"}]
        ),
    )
    files = _file(
        [
            first,
            second,
            order("201", "B", "Second Buyer"),
            order("202", "B", "Second Buyer"),
            order("301", "C", "One Order"),
        ]
    )
    preview = await _preview(client, headers, files)
    assert preview["added"] == 5 and not preview["issues"]
    status = await client.get(BASE + "/data-status", headers=headers)
    assert status.json()["status"] == "import_required"
    assert (await client.get(BUYERS, headers=headers)).json()["items"] == []
    wrong_owner = await _confirm(client, other, files, preview["confirmation"])
    assert wrong_owner.status_code == 400
    wrong_file = await _confirm(client, headers, _file([first]), preview["confirmation"])
    assert wrong_file.status_code == 400

    confirmed = await _confirm(client, headers, files, preview["confirmation"])
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["added"] == 5
    retry = await _confirm(client, headers, files, preview["confirmation"])
    assert retry.json()["unchanged"] == 5 and retry.json()["added"] == 0
    status = await client.get(BASE + "/data-status", headers=headers)
    assert status.json()["status"] == "ready" and status.json()["last_updated_at"]

    day = now.astimezone(ZoneInfo("Asia/Dhaka")).date().isoformat()
    params = dict(limit=1, sort="orders", from_date=day, to_date=day)
    page = await client.get(BUYERS, params={**params, "include_summary": True}, headers=headers)
    assert page.status_code == 200, page.text
    assert page.json()["summary"]["total"] == 2
    assert page.json()["summary"]["new_this_week"] == 2
    assert page.json()["summary"]["average_spend"] == "2300.00"
    more = await client.get(
        BUYERS, params={**params, "cursor": page.json()["next_cursor"]}, headers=headers
    )
    buyers = page.json()["items"] + more.json()["items"]
    assert len({buyer["id"] for buyer in buyers}) == 2
    buyer = next(buyer for buyer in buyers if buyer["name"] == "=Test Buyer")
    assert buyer["total_spend"] == "2200.00" and buyer["has_new_order"]
    assert (await client.get(BUYERS, params={"min_orders": 3}, headers=headers)).json()[
        "items"
    ] == []
    directory = await client.get(BASE + "/customers", params={"q": "01712345678"}, headers=headers)
    assert directory.json()["items"][0]["id"] == buyer["id"]
    one = await client.get(BASE + "/customers", params={"q": "One Order"}, headers=headers)
    assert one.json()["items"][0]["is_repeat_buyer"] is False

    history_url = f"/api/v1/customers/{buyer['id']}/history"
    assert (await client.get(history_url, headers=other)).status_code == 404
    assert (await client.get(BUYERS, headers=other)).json()["items"] == []
    products = await client.get(history_url + "/products", headers=headers)
    assert products.status_code == 200, products.text
    assert [product["name"] for product in products.json()] == ["Kurta"]
    history = await client.get(
        history_url, params={"product_id": products.json()[0]["id"]}, headers=headers
    )
    assert [item["source_order_id"] for item in history.json()["items"]] == ["102"]
    first_page = (await client.get(history_url, params={"limit": 1}, headers=headers)).json()
    second_page = (
        await client.get(
            history_url, params={"limit": 1, "cursor": first_page["next_cursor"]}, headers=headers
        )
    ).json()
    assert first_page["items"][0]["id"] != second_page["items"][0]["id"]
    exported = await client.get(BUYERS + "/export", headers=headers)
    assert exported.status_code == 200
    assert "'=Test Buyer" in exported.text
    assert "Second Buyer" not in (await client.get(BUYERS + "/export", headers=other)).text

    correction = {
        **second,
        "status": "refunded",
        "refund_amount": "1200.00",
        "updated_at": (now + timedelta(seconds=1)).isoformat(),
    }
    correction.pop("items")
    corrected_file = _file([correction])
    corrected_preview = await _preview(client, headers, corrected_file)
    assert corrected_preview["updated"] == 1
    corrected = await _confirm(client, headers, corrected_file, corrected_preview["confirmation"])
    assert corrected.json()["updated"] == 1
    assert [
        buyer["name"] for buyer in (await client.get(BUYERS, headers=headers)).json()["items"]
    ] == ["Second Buyer"]
    history = (await client.get(history_url, headers=headers)).json()
    refunded = next(item for item in history["items"] if item["status"] == "refunded")
    assert refunded["items"][0]["product_name"] == "Kurta"
    stale = _file([second, order("999", "Z", "Should not import")])
    stale_preview = await _preview(client, headers, stale)
    assert stale_preview["issues"]
    rejected = await _confirm(client, headers, stale, stale_preview["confirmation"])
    assert rejected.json()["issues"]
    directory = await client.get(
        BASE + "/customers", params={"q": "Should not import"}, headers=headers
    )
    assert directory.json()["items"] == []

    async with SessionLocal() as session:
        await bind_tenant(session, str(business_id))
        try:
            assert await session.scalar(select(func.count()).select_from(ScheduledJob)) == 0
            assert await session.scalar(select(func.count()).select_from(OutboundMessage)) == 0
            assert (
                await session.scalar(
                    select(func.count())
                    .select_from(AuditLog)
                    .where(AuditLog.business_id == business_id, AuditLog.action == IMPORT_ACTION)
                )
                == 2
            )
        finally:
            reset_tenant()


async def test_staff_can_read_repeat_buyers_but_cannot_import_or_export(
    client, users_and_memberships
):
    staff = users_and_memberships[1]
    response = await client.post(
        "/api/v1/auth/login", json={"email": staff.email, "password": "correct-horse-battery"}
    )
    response.raise_for_status()
    headers = {"Authorization": f"Bearer {response.json()['access_token']}"}
    assert (await client.get(BUYERS, headers=headers)).status_code == 200
    assert (await client.get(BUYERS + "/export", headers=headers)).status_code == 403
    assert (
        await client.post(IMPORT + "/preview", files=_file([]), headers=headers)
    ).status_code == 403


async def test_worker_persists_completion_and_applies_batch_limit(client, schema, monkeypatch):
    business_id, _ = await _owner(client)
    processed = []

    async def succeeds(session, payload):
        processed.append(payload["index"])

    async def fails(session, payload):
        raise ValueError("test job failed")

    monkeypatch.setitem(runner._handlers, "test_repeat_job", succeeds)
    monkeypatch.setitem(runner._handlers, "test_repeat_failure", fails)
    now = datetime.now(UTC)
    async with SessionLocal() as session:
        await bind_tenant(session, str(business_id))
        try:
            for index in range(3):
                await schedule(
                    session,
                    business_id=business_id,
                    job_type="test_repeat_failure" if index == 2 else "test_repeat_job",
                    run_at=now - timedelta(seconds=3 - index),
                    idempotency_key=f"repeat-buyer-test-{index}",
                    payload={"index": index},
                )
            await session.commit()
        finally:
            reset_tenant()

    assert await runner.run_due(business_id, limit=1) == {"done": 1, "failed": 0}
    assert processed == [0]
    assert await runner.run_due(business_id, limit=2) == {"done": 1, "failed": 1}
    assert processed == [0, 1]
    async with SessionLocal() as session:
        await bind_tenant(session, str(business_id))
        try:
            jobs = (
                await session.scalars(select(ScheduledJob).order_by(ScheduledJob.idempotency_key))
            ).all()
            assert [job.state for job in jobs] == [JobState.done, JobState.done, JobState.pending]
            assert jobs[2].attempts == 1 and jobs[2].last_error == "test job failed"
        finally:
            reset_tenant()
