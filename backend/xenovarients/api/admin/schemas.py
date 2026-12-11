"""Schemas for the admin businesses and users endpoints.

Every schema here is an *admin-side* shape. It is deliberately not shared with
the tenant API: the admin sees fields a tenant never should (platform status,
suspension reason, modules, lifecycle timestamps), and a tenant never sees
platform state at all.
"""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, EmailStr, Field


class AdminModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# --------------------------------------------------------------------------
# Businesses
# --------------------------------------------------------------------------


class BusinessSummary(AdminModel):
    """One row in the businesses list."""

    id: uuid.UUID
    name: str
    country: str | None = None
    timezone: str
    currency: str
    status: str
    created_at: datetime
    trial_ends_at: datetime | None = None
    deleted_at: datetime | None = None
    suspended_reason: str | None = None
    owner_email: str | None = None
    owner_name: str | None = None
    user_count: int = 0
    module_count: int = 0
    plan_code: str | None = None
    subscription_status: str | None = None
    mrr_minor: int | None = None


class BusinessDetail(BusinessSummary):
    """The businesses detail view, with the extra tabs' data."""

    webhook_secret_present: bool = False
    settings: dict[str, Any] = Field(default_factory=dict)
    modules: list[str] = Field(default_factory=list)
    members: list["MemberSummary"] = Field(default_factory=list)
    subscription: "SubscriptionSummary | None" = None
    latest_invoices: list["InvoiceSummary"] = Field(default_factory=list)
    usage: dict[str, Any] = Field(default_factory=dict)
    notes: list["AdminNoteSummary"] = Field(default_factory=list)


class BusinessCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=255)
    country: str | None = Field(default=None, max_length=2)
    timezone: str = Field(default="Asia/Dhaka", max_length=64)
    currency: str = Field(default="BDT", min_length=3, max_length=3)
    status: str = Field(default="trial", max_length=24)
    modules: list[str] = Field(default_factory=list)
    trial_ends_at: datetime | None = None
    owner_email: EmailStr | None = None
    owner_name: str | None = Field(default=None, max_length=255)


class BusinessUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=255)
    country: str | None = Field(default=None, max_length=2)
    timezone: str | None = Field(default=None, max_length=64)
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    modules: list[str] | None = None
    trial_ends_at: datetime | None = None


class BusinessSuspend(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=10, max_length=2000)


class MemberSummary(AdminModel):
    user_id: uuid.UUID
    email: str
    name: str
    role: str
    is_active: bool
    joined_at: datetime | None = None
    last_login_at: datetime | None = None


class AdminNoteSummary(AdminModel):
    id: uuid.UUID
    business_id: uuid.UUID
    body: str
    author_email: str | None = None
    created_at: datetime


class AdminNoteCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    body: str = Field(min_length=1, max_length=4000)


# --------------------------------------------------------------------------
# Users
# --------------------------------------------------------------------------


class UserSummary(AdminModel):
    id: uuid.UUID
    email: str
    name: str
    is_active: bool
    created_at: datetime
    last_login_at: datetime | None = None
    business_count: int = 0
    roles: list[str] = Field(default_factory=list)
    business_names: list[str] = Field(default_factory=list)


class UserDetail(UserSummary):
    memberships: list[MemberSummary] = Field(default_factory=list)


class UserListResponse(BaseModel):
    """A page of users, with the total count for pagination."""

    items: list[UserSummary]
    total: int
    limit: int
    offset: int


class UserInvite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    name: str = Field(min_length=1, max_length=255)
    business_id: uuid.UUID | None = None
    role: str = Field(default="staff", max_length=24)
    temporary_password: str | None = Field(default=None, min_length=12, max_length=256)


class UserUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=255)
    is_active: bool | None = None


class RoleChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    business_id: uuid.UUID
    role: str = Field(max_length=24)


class UserActionRequest(BaseModel):
    """A body for the actions that need a written justification."""

    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=10, max_length=2000)


class ImpersonateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    business_id: uuid.UUID
    reason: str = Field(min_length=10, max_length=2000)
    duration_minutes: int = Field(default=30, ge=1, le=240)


class ImpersonateResponse(BaseModel):
    session_id: uuid.UUID
    business_id: uuid.UUID
    user_id: uuid.UUID
    token: str
    expires_at: datetime
    reason: str


# --------------------------------------------------------------------------
# Cross-referenced summaries (billing models)
# --------------------------------------------------------------------------


class SubscriptionSummary(AdminModel):
    id: uuid.UUID
    plan_id: uuid.UUID
    plan_code: str | None = None
    plan_name: str | None = None
    status: str
    mrr_minor: int
    currency: str = "BDT"
    interval: str | None = None
    period_start: datetime | None = None
    period_end: datetime | None = None
    trial_end: datetime | None = None
    cancel_at_period_end: bool = False
    pending_plan_id: uuid.UUID | None = None
    discount_percent: int = 0
    coupon_code: str | None = None
    comp_amount_minor: int = 0


class InvoiceSummary(AdminModel):
    id: uuid.UUID
    number: str | None = None
    status: str
    total_minor: int
    currency: str
    created_at: datetime
    due_at: datetime | None = None
    paid_at: datetime | None = None


BusinessDetail.model_rebuild()
