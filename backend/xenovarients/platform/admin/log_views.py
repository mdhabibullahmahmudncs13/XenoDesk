"""The seven platform log views.

Each view names its source table, the permission that unlocks it, the fields
that are masked by default, and the cursor it paginates on. Keeping the
registry in one place means the API, the OpenAPI description and the frontend
all agree on what a view is.

The views are:

``audit``     platform and tenant audit trails — who did what, and why
``messaging`` outbound message delivery attempts
``inbound``   inbound provider webhooks and their signature verdicts
``ai``        AI usage per request, with the FAQ zero-token anomaly flagged
``auth``      logins, lockouts, resets and session revocations
``jobs``      scheduled jobs and the ones that exhausted their retries
``system``    errors grouped by fingerprint, so a stack of one bug is one row
"""

from dataclasses import dataclass, field

from xenovarients.api.admin.rbac import Permission
from xenovarients.platform.admin.masking import MaskingPolicy

#: The kinds of masking used by the view policies.
EMAIL = MaskingPolicy(kind="email")
PHONE = MaskingPolicy(kind="phone")
NAME = MaskingPolicy(kind="name")
GENERIC = MaskingPolicy(kind="generic")
TAIL = MaskingPolicy(kind="keep_tail", keep_tail=6)
RAW = MaskingPolicy(kind="raw")


@dataclass(frozen=True)
class LogView:
    """One read-only log view."""

    #: The URL segment: ``/admin/api/v1/logs/{name}``.
    name: str
    #: What the view shows, for the UI's own description.
    description: str
    #: The permission that unlocks it.
    permission: str
    #: The fields masked unless the caller has asked to unmask.
    masking: dict[str, MaskingPolicy] = field(default_factory=dict)
    #: The query parameter that narrows to one tenant.
    business_filter: str | None = "business_id"


#: The seven views. This mapping is the source of truth for what exists.
LOG_VIEWS: dict[str, LogView] = {
    "audit": LogView(
        name="audit",
        description="Platform and tenant audit trails: who did what, and why.",
        permission=Permission.logs_audit_view,
        masking={
            "reason": GENERIC,
        },
    ),
    "messaging": LogView(
        name="messaging",
        description="Outbound message delivery attempts and their outcomes.",
        permission=Permission.logs_messaging_view,
        masking={
            "to_address": PHONE,
            "body": GENERIC,
        },
    ),
    "inbound": LogView(
        name="inbound",
        description="Inbound provider webhooks, their signatures and their outcomes.",
        permission=Permission.logs_inbound_view,
        masking={
            "channel_user_id": GENERIC,
            "content": GENERIC,
        },
    ),
    "ai": LogView(
        name="ai",
        description="AI usage per request, with the FAQ zero-token anomaly flagged.",
        permission=Permission.logs_ai_view,
        masking={},
    ),
    "auth": LogView(
        name="auth",
        description="Logins, lockouts, resets and session revocations.",
        permission=Permission.logs_auth_view,
        masking={
            "email_attempted": EMAIL,
            "ip_address": GENERIC,
            "user_agent": GENERIC,
        },
    ),
    "jobs": LogView(
        name="jobs",
        description="Scheduled jobs and the ones that exhausted their retries.",
        permission=Permission.logs_jobs_view,
        masking={},
    ),
    "system": LogView(
        name="system",
        description="Errors grouped by fingerprint, so a stack of one bug is one row.",
        permission=Permission.logs_system_view,
        masking={
            "sample_traceback": GENERIC,
        },
    ),
}


def view_for(name: str) -> LogView | None:
    """The view with this name, if it exists."""
    return LOG_VIEWS.get(name)


__all__ = ["LOG_VIEWS", "LogView", "view_for"]
