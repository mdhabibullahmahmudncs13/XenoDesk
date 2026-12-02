"""Validate and import merchant order exports into the Customer Genome mirror."""

import csv
import io
import re
from dataclasses import dataclass, field, replace
from datetime import UTC
from decimal import Decimal
from typing import Annotated
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    Json,
    StringConstraints,
    ValidationError,
    field_validator,
)
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from xenovarients.models.customer import Customer, CustomerOrder, OrderStatus
from xenovarients.platform.identity import normalise_email, normalise_phone
from xenovarients.platform.source import SourceCustomer, SourceOrder, SourceOrderItem, SourceProduct
from xenovarients.platform.sync import (
    load_rules,
    order_payload,
    recompute_figures,
    upsert_customer,
    upsert_order,
    upsert_product,
)

IMPORT_ACTION = "customer_genome.orders_imported"
MAX_FILE_BYTES = 1024 * 1024
MAX_ROWS = 500
SOURCE_PREFIX = "csv:"
REQUIRED = (
    "source_order_id",
    "source_customer_id",
    "ordered_at",
    "status",
    "total_amount",
    "currency",
)

SourceId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=250)]
Money = Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=2)]


class ExportItem(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    product_id: SourceId
    product_name: str = Field(min_length=1, max_length=255)
    quantity: int = Field(ge=1, le=1_000_000)
    line_total: Money


class ExportOrder(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    source_order_id: SourceId
    source_customer_id: SourceId
    ordered_at: AwareDatetime
    status: OrderStatus
    total_amount: Money
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    refund_amount: Money = Decimal("0.00")
    updated_at: AwareDatetime | None = None
    customer_name: str | None = Field(default=None, max_length=255)
    email: EmailStr | None = None
    phone: str | None = Field(default=None, max_length=50)
    items: Json[list[ExportItem]] = Field(default_factory=list, max_length=100)

    @field_validator("ordered_at", "updated_at", mode="before")
    @classmethod
    def require_iso_datetime(cls, value: str) -> str:
        if not re.match(r"^\d{4}-\d{2}-\d{2}[T ]", value):
            raise ValueError("use an ISO date and time with an explicit timezone")
        return value

    @field_validator("status", mode="before")
    @classmethod
    def normalise_status(cls, value: str) -> str:
        return value.strip().lower()

    @field_validator("currency", mode="before")
    @classmethod
    def normalise_currency(cls, value: str) -> str:
        return value.strip().upper()

    @field_validator("phone")
    @classmethod
    def clean_phone(cls, value: str) -> str:
        phone = normalise_phone(value)
        if not re.fullmatch(r"\+[1-9]\d{7,14}", phone):
            raise ValueError("enter a valid phone number, such as +8801712345678")
        return phone

    def to_order(self) -> SourceOrder:
        return SourceOrder(
            source_order_id=SOURCE_PREFIX + self.source_order_id,
            source_customer_id=SOURCE_PREFIX + self.source_customer_id,
            ordered_at=self.ordered_at.astimezone(UTC),
            status=self.status.value,
            total_amount=self.total_amount.quantize(Decimal("0.01")),
            currency=self.currency,
            refund_amount=self.refund_amount.quantize(Decimal("0.01")),
            is_cancelled=self.status == OrderStatus.cancelled,
            is_returned=self.status == OrderStatus.returned,
            is_refunded=self.status == OrderStatus.refunded
            or (self.refund_amount > 0 and self.refund_amount == self.total_amount),
            updated_at=self.updated_at,
            items=tuple(
                SourceOrderItem(
                    source_product_id=SOURCE_PREFIX + item.product_id,
                    product_name=item.product_name,
                    quantity=item.quantity,
                    line_total=item.line_total.quantize(Decimal("0.01")),
                )
                for item in self.items
            ),
        )


COLUMNS = tuple(ExportOrder.model_fields)


class RowIssue(BaseModel):
    row: int
    message: str


class ImportReport(BaseModel):
    rows: int = 0
    added: int = 0
    updated: int = 0
    unchanged: int = 0
    qualifying_orders: int = 0
    issues: list[RowIssue] = Field(default_factory=list)


@dataclass
class OrderImport:
    report: ImportReport = field(default_factory=ImportReport)
    orders: list[SourceOrder] = field(default_factory=list)
    customers: dict[str, SourceCustomer] = field(default_factory=dict)

    def issue(self, row: int, message: str) -> None:
        if len(self.report.issues) < 20:
            self.report.issues.append(RowIssue(row=row, message=message))


def read_orders(content: bytes, plan: OrderImport) -> dict[int, ExportOrder]:
    orders: dict[int, ExportOrder] = {}
    try:
        data = content.decode("utf-8-sig")
        if "\0" in data:
            raise ValueError("The CSV contains an invalid null character.")
        reader = csv.DictReader(io.StringIO(data, newline=""), strict=True)
        headers = reader.fieldnames or []
        if len(headers) != len(set(headers)) or set(headers) - set(COLUMNS):
            raise ValueError("Use the template headers without duplicates or extra columns.")
        missing = set(REQUIRED) - set(headers)
        if missing:
            raise ValueError(f"Missing columns: {', '.join(sorted(missing))}.")
        for row_number, row in enumerate(reader, start=2):
            plan.report.rows += 1
            if plan.report.rows > MAX_ROWS:
                raise ValueError(f"Upload no more than {MAX_ROWS} orders per file.")
            if None in row or any(row[column] is None for column in headers):
                plan.issue(row_number, "The number of fields does not match the header.")
                continue
            try:
                values = {
                    key: value.strip() for key, value in row.items() if value and value.strip()
                }
                orders[row_number] = ExportOrder.model_validate(values)
            except ValidationError as exc:
                for error in exc.errors(include_input=False, include_url=False):
                    column = ".".join(map(str, error["loc"]))
                    plan.issue(row_number, f"{column}: {error['msg']}")
        if not plan.report.rows:
            raise ValueError("The CSV has no order rows.")
    except (UnicodeDecodeError, csv.Error):
        plan.issue(1, "Upload a valid UTF-8 CSV using the template.")
    except ValueError as exc:
        plan.issue(1, str(exc))
    return orders


async def plan_import(
    session: AsyncSession, *, business_id: UUID, currency: str, content: bytes
) -> OrderImport:
    plan = OrderImport()
    rows = read_orders(content, plan)
    if plan.report.issues:
        return plan

    order_ids = {SOURCE_PREFIX + row.source_order_id for row in rows.values()}
    customer_ids = {SOURCE_PREFIX + row.source_customer_id for row in rows.values()}
    phones = {row.phone for row in rows.values() if row.phone}
    emails = {normalise_email(row.email) for row in rows.values() if row.email}
    customers = list(
        await session.scalars(
            select(Customer).where(
                Customer.business_id == business_id,
                or_(
                    Customer.source_customer_id.in_(customer_ids),
                    Customer.phone_e164.in_(phones),
                    Customer.email_normalised.in_(emails),
                ),
            )
        )
    )
    customer_by_id = {customer.source_customer_id: customer for customer in customers}
    owners: dict[str, set[str]] = {}
    for customer in customers:
        for value in (customer.phone_e164, customer.email_normalised):
            if value:
                owners.setdefault(value, set()).add(customer.source_customer_id)
    existing = {
        order.source_order_id: order
        for order in await session.scalars(
            select(CustomerOrder).where(
                CustomerOrder.business_id == business_id,
                CustomerOrder.source_order_id.in_(order_ids),
            )
        )
    }
    seen_orders: set[str] = set()
    rules = load_rules()
    for number, row in rows.items():
        order = row.to_order()
        if order.source_order_id in seen_orders:
            plan.issue(number, "An order ID can appear only once in the file.")
            continue
        seen_orders.add(order.source_order_id)
        if row.currency != currency or row.refund_amount > row.total_amount:
            plan.issue(number, f"Use {currency} and a refund no greater than the order total.")
            continue
        if row.status == OrderStatus.refunded and row.refund_amount != row.total_amount:
            plan.issue(number, "For a fully refunded order, set refund_amount to total_amount.")
            continue
        old_customer = customer_by_id.get(order.source_customer_id)
        planned = plan.customers.get(order.source_customer_id)
        email = normalise_email(row.email) if row.email else None
        if any(
            (owners.get(value, set()) - {order.source_customer_id})
            for value in (row.phone, email)
            if value
        ):
            plan.issue(number, "This phone or email already belongs to a different customer ID.")
            continue
        if planned and (
            (row.phone and planned.phone and row.phone != planned.phone)
            or (email and planned.email and email != planned.email)
        ):
            plan.issue(number, "Rows for this customer ID contain conflicting contact details.")
            continue
        for value in (row.phone, email):
            if value:
                owners.setdefault(value, set()).add(order.source_customer_id)
        plan.customers[order.source_customer_id] = SourceCustomer(
            source_customer_id=order.source_customer_id,
            name=row.customer_name
            or (planned.name if planned else old_customer.name if old_customer else None),
            phone=row.phone
            or (planned.phone if planned else old_customer.phone_e164 if old_customer else None),
            email=email
            or (
                planned.email
                if planned
                else old_customer.email_normalised
                if old_customer
                else None
            ),
            first_seen_at=old_customer.first_seen_at if old_customer else None,
            last_seen_at=old_customer.last_seen_at if old_customer else None,
            updated_at=old_customer.source_updated_at if old_customer else None,
        )
        prior = existing.get(order.source_order_id)
        if prior and prior.source_payload and "items" not in row.model_fields_set:
            items = tuple(
                SourceOrderItem(**{**item, "line_total": Decimal(item["line_total"])})
                for item in prior.source_payload.get("items", [])
            )
            order = replace(order, items=items)
        if prior is None:
            plan.report.added += 1
        elif old_customer is None or prior.customer_id != old_customer.id:
            plan.issue(number, "An existing order cannot be moved to another customer ID.")
            continue
        elif prior.source_payload == order_payload(order) and (
            order.updated_at is None
            or (prior.source_updated_at is not None and order.updated_at <= prior.source_updated_at)
        ):
            plan.report.unchanged += 1
            plan.report.qualifying_orders += rules.qualifies(order)
            continue
        elif order.updated_at is None or (
            prior.source_updated_at is not None and order.updated_at <= prior.source_updated_at
        ):
            plan.issue(
                number, "A correction needs an updated_at timestamp newer than the stored order."
            )
            continue
        else:
            plan.report.updated += 1
        plan.report.qualifying_orders += rules.qualifies(order)
        plan.orders.append(order)
    return plan


async def apply_import(session: AsyncSession, *, business_id: UUID, plan: OrderImport) -> None:
    if plan.report.issues or not plan.orders:
        return
    for source_id in dict.fromkeys(order.source_customer_id for order in plan.orders):
        await upsert_customer(session, business_id=business_id, record=plan.customers[source_id])
    products = {
        item.source_product_id: SourceProduct(item.source_product_id, item.product_name)
        for order in plan.orders
        for item in order.items
    }
    for product in products.values():
        await upsert_product(session, business_id=business_id, record=product)
    rules = load_rules()
    for order in plan.orders:
        await upsert_order(session, business_id=business_id, record=order, rules=rules)
    await recompute_figures(session, business_id=business_id, rules=rules)
