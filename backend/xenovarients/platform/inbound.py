"""Inbound messaging: provider adapters and the event ingest path.

The contract with every provider is the same:

1. Verify the signature over the **raw body**. Nothing is parsed before this.
2. Normalise the provider payload into one shape.
3. Insert the event keyed on ``provider_event_id``. The unique constraint makes a
   replayed webhook a no-op rather than a second event.
4. Acknowledge fast. Processing happens after the response, not before it — a
   provider that times out will retry, and retries must not create duplicates.

The ``duplicate`` flag in the response tells the caller the event was already seen,
so a retrying provider gets a clear signal rather than a silent second delivery.
"""

import json
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from xenovarients.models.messaging import InboundMessageEvent
from xenovarients.models.platform import JobType
from xenovarients.platform.scheduler import schedule

_ALLOWED_MEDIA_TYPES = frozenset({"image", "audio", "video", "file"})


@dataclass(frozen=True)
class InboundAttachment:
    """Normalized media attachment metadata extracted from an inbound message."""

    type: str
    url: str | None = None
    mime_type: str | None = None
    title: str | None = None
    status: str = "pending"

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "type": self.type,
            "url": self.url,
            "mime_type": self.mime_type,
            "status": self.status,
        }
        if self.title:
            payload["title"] = self.title
        return payload


@dataclass(frozen=True)
class InboundMessage:
    """One normalised inbound message."""

    provider_event_id: str
    channel: str
    channel_user_id: str | None
    content: str | None
    received_at: datetime
    conversation_id: str | None = None
    message_id: str | None = None
    direction: str = "inbound"
    attachments: tuple[InboundAttachment, ...] = field(default_factory=tuple)


class ChannelWebhookAdapter(Protocol):
    """What every inbound channel adapter must provide."""

    channel: str

    def verify(self, *, body: bytes, headers: dict[str, str], secret: str) -> None:
        """Raise ``SignatureError`` unless the request is authentic."""

    def parse(self, *, body: bytes, headers: dict[str, str]) -> list[InboundMessage]:
        """Turn a provider payload into normalised messages."""


class MetaWebhookAdapter:
    """Meta Messenger / Instagram webhook.

    Meta signs the raw body with the app secret and sends ``X-Hub-Signature-256``.
    A challenge handshake (``hub.challenge``) is answered with the echo value and no
    event is produced.

    Messenger and Instagram share the payload envelope (``entry[].messaging[]``) —
    they differ only in the scope of the sender id, so one implementation serves
    both and ``channel`` says which one this instance is.
    """

    def __init__(self, channel: str = "messenger") -> None:
        self.channel = channel

    def verify(self, *, body: bytes, headers: dict[str, str], secret: str) -> None:
        from xenovarients.platform.webhooks import SignatureError, verify_meta_signature

        signature = headers.get("x-hub-signature-256", "")
        if not signature:
            raise SignatureError("Missing X-Hub-Signature-256 header.")
        verify_meta_signature(body=body, signature=signature, secret=secret)

    def parse(self, *, body: bytes, headers: dict[str, str]) -> list[InboundMessage]:
        payload = json.loads(body)
        if isinstance(payload.get("entry"), list):
            entries = payload["entry"]
        elif isinstance(payload.get("hub"), dict) and isinstance(payload["hub"].get("entry"), list):
            entries = payload["hub"]["entry"]
        else:
            # A challenge handshake or an echo without entry list — nothing to ingest.
            return []

        messages: list[InboundMessage] = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            for messaging in entry.get("messaging", []):
                if not isinstance(messaging, dict):
                    continue
                message = messaging.get("message")
                if not isinstance(message, dict) or message.get("is_echo"):
                    continue
                sender = (messaging.get("sender") or {}).get("id")
                received = messaging.get("timestamp")
                received_at = (
                    datetime.fromtimestamp(int(received) / 1000, tz=UTC)
                    if received
                    else datetime.now(UTC)
                )
                attachments = _extract_attachments(message.get("attachments"))
                text = _extract_text(message)
                if text is None and not attachments:
                    continue
                conversation = messaging.get("conversation")
                conversation_id = (
                    conversation.get("id") if isinstance(conversation, dict) else None
                )
                messages.append(
                    InboundMessage(
                        provider_event_id=str(messaging.get("mid") or message.get("mid") or ""),
                        channel=self.channel,
                        channel_user_id=str(sender) if sender else None,
                        content=text,
                        received_at=received_at,
                        conversation_id=str(conversation_id) if conversation_id else None,
                        message_id=str(message.get("mid")) if message.get("mid") else None,
                        attachments=attachments,
                    )
                )
        return [m for m in messages if m.provider_event_id]


class WhatsappWebhookAdapter:
    """WhatsApp Business Cloud API webhook.

    The signature is the same Meta app signature as Messenger and Instagram — the
    app secret signs the raw body — but the payload shape is different: the message
    lives under ``entry[].changes[].value.messages[]`` and the sender's phone
    number is in ``messages[].from``.
    """

    channel = "whatsapp"

    def verify(self, *, body: bytes, headers: dict[str, str], secret: str) -> None:
        from xenovarients.platform.webhooks import SignatureError, verify_meta_signature

        signature = headers.get("x-hub-signature-256", "")
        if not signature:
            raise SignatureError("Missing X-Hub-Signature-256 header.")
        verify_meta_signature(body=body, signature=signature, secret=secret)

    def parse(self, *, body: bytes, headers: dict[str, str]) -> list[InboundMessage]:
        payload = json.loads(body)
        entries = payload.get("entry")
        if not isinstance(entries, list):
            return []

        messages: list[InboundMessage] = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            for change in entry.get("changes") or []:
                if not isinstance(change, dict):
                    continue
                value = change.get("value")
                if not isinstance(value, dict):
                    continue
                for raw in value.get("messages") or []:
                    if not isinstance(raw, dict):
                        continue
                    message_id = str(raw.get("id") or "") or None
                    if not message_id:
                        continue
                    sender = str(raw.get("from") or "") or None
                    content, attachments = _whatsapp_content(raw)
                    if content is None and not attachments:
                        continue
                    messages.append(
                        InboundMessage(
                            provider_event_id=message_id,
                            channel=self.channel,
                            channel_user_id=sender,
                            content=content,
                            received_at=_parse_whatsapp_timestamp(raw.get("timestamp")),
                            conversation_id=sender,
                            message_id=message_id,
                            attachments=attachments,
                        )
                    )
        return messages


class GenericJsonAdapter:
    """A simple JSON webhook: ``{event_id, channel_user_id, content, received_at}``.

    This is the adapter a stub or self-hosted gateway uses. It carries the same
    timestamp-bound HMAC scheme as the reference provider, so the security properties
    are identical.
    """

    channel = "generic"

    def verify(self, *, body: bytes, headers: dict[str, str], secret: str) -> None:
        from xenovarients.platform.webhooks import SignatureError, verify_hmac_sha256

        signature = headers.get("x-signature", "")
        timestamp = headers.get("x-timestamp")
        if not timestamp:
            raise SignatureError("Missing X-Timestamp header.")
        verify_hmac_sha256(
            body=body,
            signature=signature,
            secret=secret,
            timestamp=int(timestamp),
        )

    def parse(self, *, body: bytes, headers: dict[str, str]) -> list[InboundMessage]:
        payload = json.loads(body)
        received = payload.get("received_at")
        return [
            InboundMessage(
                provider_event_id=str(payload["event_id"]),
                channel=self.channel,
                channel_user_id=payload.get("channel_user_id"),
                content=payload.get("content"),
                received_at=(datetime.fromisoformat(received) if received else datetime.now(UTC)),
                conversation_id=payload.get("conversation_id"),
                message_id=payload.get("message_id"),
                attachments=_extract_attachments(payload.get("attachments")),
            )
        ]


def _extract_attachments(raw: Any) -> tuple[InboundAttachment, ...]:
    if not isinstance(raw, list):
        return ()
    items: list[InboundAttachment] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        kind = str(item.get("type") or "").strip().lower()
        if kind not in _ALLOWED_MEDIA_TYPES:
            continue
        payload = item.get("payload") if isinstance(item.get("payload"), dict) else {}
        url = item.get("url") or (payload.get("url") if isinstance(payload, dict) else None)
        mime_type = item.get("mime_type") or (
            payload.get("mime_type") if isinstance(payload, dict) else None
        )
        title = item.get("title") or (payload.get("title") if isinstance(payload, dict) else None)
        items.append(
            InboundAttachment(
                type=kind,
                url=str(url) if url else None,
                mime_type=str(mime_type) if mime_type else None,
                title=str(title)[:255] if title else None,
                status="pending" if url else "missing_url",
            )
        )
    return tuple(items)


def _extract_text(message: dict[str, Any]) -> str | None:
    text = message.get("text")
    if isinstance(text, str):
        return text
    quick_reply = message.get("quick_reply", {}).get("payload")
    if isinstance(quick_reply, str):
        return quick_reply
    return None


def _parse_whatsapp_timestamp(raw: Any) -> datetime:
    """WhatsApp sends Unix seconds as a string."""
    if raw is None:
        return datetime.now(UTC)
    try:
        return datetime.fromtimestamp(int(raw), tz=UTC)
    except (TypeError, ValueError):
        return datetime.now(UTC)


def _whatsapp_content(raw: dict[str, Any]) -> tuple[str | None, tuple[InboundAttachment, ...]]:
    """The text and the media of one WhatsApp message.

    The media ``id`` is not a URL — resolving it needs a Graph call against the
    WhatsApp token, so the attachment is recorded without one.
    """
    kind = str(raw.get("type") or "").lower()
    if kind == "text":
        body = (raw.get("text") or {}).get("body")
        return (str(body) if body else None), ()
    if kind in {"image", "audio", "video", "document", "sticker"}:
        media = raw.get(kind)
        if not isinstance(media, dict):
            media = {}
        mime_type = media.get("mime_type")
        media_id = media.get("id")
        return None, (
            InboundAttachment(
                type="file" if kind == "document" else kind,
                url=str(media_id) if media_id else None,
                mime_type=str(mime_type) if mime_type else None,
                status="pending" if media_id else "missing_url",
            ),
        )
    return None, ()


async def ingest(
    session: AsyncSession,
    *,
    business_id: uuid.UUID,
    adapter: ChannelWebhookAdapter,
    body: bytes,
    headers: dict[str, str],
    secret: str,
) -> tuple[int, bool]:
    """Verify, parse and store an inbound webhook.

    Returns ``(stored, duplicate)``. A replayed webhook stores nothing and reports
    ``duplicate=True``.
    """
    adapter.verify(body=body, headers=headers, secret=secret)
    messages = adapter.parse(body=body, headers=headers)

    stored = 0
    duplicate = False
    first_event_id: str | None = None
    for message in messages:
        event = InboundMessageEvent(
            business_id=business_id,
            provider_event_id=message.provider_event_id,
            channel=message.channel,
            channel_user_id=message.channel_user_id,
            conversation_id=message.conversation_id,
            direction=message.direction,
            message_id=message.message_id,
            content=message.content,
            attachments=[att.to_dict() for att in message.attachments],
            received_at=message.received_at,
        )
        # A nested transaction (savepoint): only this insert is rolled back when the
        # provider_event_id already exists. Rolling back the outer session would
        # discard every other event in this batch.
        try:
            async with session.begin_nested():
                session.add(event)
                await session.flush()
        except IntegrityError:
            duplicate = True
            continue
        if first_event_id is None:
            first_event_id = message.provider_event_id
        stored += 1

    if stored:
        if first_event_id:
            await schedule(
                session,
                business_id=business_id,
                job_type=JobType.process_inbound,
                run_at=datetime.now(UTC),
                idempotency_key=f"inbound:{business_id}:{first_event_id[:48]}",
                payload={"business_id": str(business_id)},
            )
        await session.commit()
    return stored, duplicate
