"""Payment provider abstraction.

The portal never talks to a payment provider directly. It talks to
:class:`PaymentProvider`, and a provider implements three things:

* ``create_checkout`` — start a payment
* ``verify_webhook`` — check a webhook's signature and normalise it
* ``refund`` — return money

**Where the real adapters plug in.** Implement this interface for bKash,
SSLCommerz or Stripe and register it in :data:`PROVIDERS`. Nothing else in the
portal changes: the routers, the subscription state machine and the reports all
speak in terms of this interface.

The mock provider is the default. It never contacts anything, so the whole
billing flow is exercisable in development and in the test suite.
"""

import hashlib
import hmac
import json
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from xenovarients.core.config import get_settings


@dataclass(frozen=True)
class CheckoutRequest:
    """A request to start a payment."""

    business_id: uuid.UUID
    invoice_id: uuid.UUID
    amount_minor: int
    currency: str
    description: str
    customer_email: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class CheckoutResult:
    """Where to send the customer to pay."""

    provider: str
    provider_payment_id: str
    checkout_url: str
    status: str = "pending"


@dataclass(frozen=True)
class WebhookEvent:
    """A normalised provider webhook.

    ``event_id`` is the provider's idempotency key. The same event delivered
    twice must produce one payment (AD-T04), so this id is what the database
    uniqueness constraint is built on.
    """

    provider: str
    event_id: str
    event_type: str
    provider_payment_id: str | None = None
    amount_minor: int = 0
    currency: str = "BDT"
    status: str = "pending"
    failure_code: str | None = None
    failure_message: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class RefundResult:
    """The outcome of a refund."""

    provider: str
    provider_refund_id: str
    status: str
    amount_minor: int
    reason: str | None = None


class PaymentProviderError(Exception):
    """Raised when a provider call fails in a way the caller must handle."""


class PaymentProvider(ABC):
    """The interface every payment adapter implements."""

    #: The provider's name, stored on payments and invoices.
    name: str = "base"

    @abstractmethod
    async def create_checkout(self, request: CheckoutRequest) -> CheckoutResult:
        """Start a payment and return where to send the customer."""

    @abstractmethod
    def verify_webhook(self, *, body: bytes, signature: str, secret: str) -> WebhookEvent:
        """Verify a webhook and normalise it.

        Raises :class:`PaymentProviderError` when the signature does not
        verify — the caller records a rejected receipt and does not process it.
        """

    @abstractmethod
    async def refund(
        self, *, provider_payment_id: str, amount_minor: int, reason: str
    ) -> RefundResult:
        """Return money against a payment."""


class MockPaymentProvider(PaymentProvider):
    """A provider that never contacts anything.

    Webhooks are signed with HMAC-SHA256 over ``{timestamp}.{body}``, matching
    the tenant-side webhook scheme, so the signature-verification path is
    genuinely exercised rather than stubbed out.
    """

    name = "mock"

    def __init__(self, secret: str | None = None) -> None:
        settings = get_settings()
        self._secret = secret or settings.jwt_secret

    async def create_checkout(self, request: CheckoutRequest) -> CheckoutResult:
        payment_id = f"mock_{uuid.uuid4().hex[:16]}"
        return CheckoutResult(
            provider=self.name,
            provider_payment_id=payment_id,
            checkout_url=f"https://checkout.mock.local/pay/{payment_id}",
        )

    def sign(self, body: bytes, *, timestamp: int | None = None) -> str:
        """Sign a payload the way a provider would.

        Used by the webhook endpoint's test path and by the demo seeder.
        """
        ts = timestamp if timestamp is not None else int(datetime.now(UTC).timestamp())
        digest = hmac.new(
            self._secret.encode("utf-8"),
            f"{ts}.{body.decode('utf-8', errors='replace')}".encode(),
            hashlib.sha256,
        ).hexdigest()
        return f"sha256={digest}"

    def verify_webhook(self, *, body: bytes, signature: str, secret: str) -> WebhookEvent:
        header, _, provided = signature.partition("=")
        if header != "sha256" or not provided:
            raise PaymentProviderError("Webhook signature must use the sha256= prefix.")

        payload = json.loads(body.decode("utf-8"))
        timestamp = payload.get("timestamp")
        if timestamp is None:
            raise PaymentProviderError("Webhook is missing its timestamp.")

        tolerance = get_settings().webhook_timestamp_tolerance_seconds
        now = int(datetime.now(UTC).timestamp())
        if abs(now - int(timestamp)) > tolerance:
            raise PaymentProviderError("Webhook timestamp is outside the accepted window.")

        expected = hmac.new(
            secret.encode("utf-8"),
            f"{timestamp}.{body.decode('utf-8', errors='replace')}".encode(),
            hashlib.sha256,
        ).hexdigest()
        if not hmac.compare_digest(expected, provided):
            raise PaymentProviderError("Webhook signature does not match.")

        return WebhookEvent(
            provider=self.name,
            event_id=str(payload.get("event_id") or payload.get("id") or ""),
            event_type=str(payload.get("event_type") or payload.get("type") or "unknown"),
            provider_payment_id=payload.get("payment_id"),
            amount_minor=int(payload.get("amount_minor") or 0),
            currency=str(payload.get("currency") or "BDT"),
            status=str(payload.get("status") or "pending"),
            failure_code=payload.get("failure_code"),
            failure_message=payload.get("failure_message"),
            raw=payload,
        )

    async def refund(
        self, *, provider_payment_id: str, amount_minor: int, reason: str
    ) -> RefundResult:
        return RefundResult(
            provider=self.name,
            provider_refund_id=f"mockrf_{uuid.uuid4().hex[:12]}",
            status="succeeded",
            amount_minor=amount_minor,
            reason=reason,
        )


#: The registered providers. Add an adapter here and it becomes selectable.
PROVIDERS: dict[str, PaymentProvider] = {}


def get_provider(name: str | None = None) -> PaymentProvider:
    """The provider to use. Defaults to the mock provider."""
    key = name or "mock"
    provider = PROVIDERS.get(key)
    if provider is None:
        if key == "mock":
            provider = MockPaymentProvider()
            PROVIDERS[key] = provider
            return provider
        raise PaymentProviderError(f"Unknown payment provider: {key}")
    return provider


def register_provider(provider: PaymentProvider) -> None:
    """Register a payment adapter.

    A bKash or SSLCommerz adapter registers here and the whole portal — webhooks
    included — starts using it.
    """
    PROVIDERS[provider.name] = provider
