"""Tests for Meta webhook parsing, multimedia processing, bubbles preview, and send."""

from __future__ import annotations

import hashlib
import hmac
import json
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest

from xenovarients.models.messaging import InboundMessageEvent
from xenovarients.platform import channels, inbound_media
from xenovarients.platform.bubbles import _preview
from xenovarients.platform.inbound import MetaWebhookAdapter


def _meta_signature(body: bytes, secret: str) -> str:
    digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def test_meta_adapter_parses_root_entry_with_text_and_multimedia():
    adapter = MetaWebhookAdapter()
    payload = {
        "object": "page",
        "entry": [
            {
                "id": "page-1",
                "messaging": [
                    {
                        "sender": {"id": "psid-101"},
                        "timestamp": 1760000000000,
                        "message": {
                            "mid": "m_echo",
                            "is_echo": True,
                            "text": "ignore echo",
                        },
                    },
                    {
                        "sender": {"id": "psid-202"},
                        "timestamp": 1760000001000,
                        "message": {
                            "mid": "m_media_1",
                            "attachments": [
                                {
                                    "type": "image",
                                    "payload": {"url": "https://lookaside.fbsbx.com/img.jpg"},
                                },
                                {
                                    "type": "audio",
                                    "payload": {"url": "https://cdn.fbsbx.com/voice.aac"},
                                },
                                {
                                    "type": "video",
                                    "payload": {"url": "https://video.xx.fbcdn.net/clip.mp4"},
                                },
                            ],
                        },
                    },
                ],
            }
        ],
    }
    raw = json.dumps(payload).encode("utf-8")
    sig = _meta_signature(raw, "sec")
    adapter.verify(body=raw, headers={"x-hub-signature-256": sig}, secret="sec")
    messages = adapter.parse(body=raw, headers={})
    assert len(messages) == 1
    msg = messages[0]
    assert msg.channel == "messenger"
    assert msg.channel_user_id == "psid-202"
    assert msg.content is None
    assert [att.type for att in msg.attachments] == ["image", "audio", "video"]
    assert all(att.status == "pending" for att in msg.attachments)


@pytest.mark.asyncio
async def test_process_event_attachments_extracts_image_audio_video_or_falls_back(
    tmp_path: Path, monkeypatch
):
    event = InboundMessageEvent(
        business_id=uuid.uuid4(),
        provider_event_id="m_multi_1",
        channel="messenger",
        channel_user_id="psid-1",
        received_at=datetime.now(UTC),
        attachments=[
            {"type": "image", "url": "https://cdn.fbsbx.com/pic.png", "status": "pending"},
            {"type": "audio", "url": "https://cdn.fbsbx.com/voice.ogg", "status": "pending"},
            {"type": "video", "url": "https://cdn.fbsbx.com/clip.mp4", "status": "pending"},
        ],
    )

    async def fake_download(url: str, _token: str | None = None):
        if url.endswith(".png"):
            return b"\x89PNG\r\n\x1a\nfake", "image/png"
        if url.endswith(".ogg"):
            return b"OggSfake", "audio/ogg"
        return b"\x00\x00\x00\x18ftypmp42", "video/mp4"

    async def fake_img(_path: Path, *, timeout_seconds: float):
        assert timeout_seconds > 0
        return "Invoice 1500 BDT", "ready"

    async def fake_audio(_path: Path, *, timeout_seconds: float):
        assert timeout_seconds > 0
        return "Amar parcel kobe ashbe?", "ready"

    async def fake_video(_path: Path, *, timeout_seconds: float):
        assert timeout_seconds > 0
        return "", "video_extractor_unavailable"

    monkeypatch.setattr(inbound_media, "extract_image_text", fake_img)
    monkeypatch.setattr(inbound_media, "transcribe_audio", fake_audio)
    monkeypatch.setattr(inbound_media, "extract_video_text", fake_video)

    processed = await inbound_media.process_event_attachments(
        event, downloader=fake_download, storage_dir=tmp_path
    )
    assert processed[0]["status"] == "ready"
    assert processed[0]["extracted_text"] == "Invoice 1500 BDT"
    assert processed[1]["status"] == "ready"
    assert processed[1]["extracted_text"] == "Amar parcel kobe ashbe?"
    assert processed[2]["status"] == "video_extractor_unavailable"
    assert Path(processed[0]["stored_path"]).is_file()

    preview = _preview(event.content, processed)
    assert preview is not None
    assert "[Image] Invoice 1500 BDT" in preview
    assert "[Audio] Amar parcel kobe ashbe?" in preview


@pytest.mark.asyncio
async def test_default_downloader_rejects_non_https_urls():
    with pytest.raises(ValueError, match="HTTPS"):
        await inbound_media.default_downloader("http://127.0.0.1/secret")


def test_messenger_adapter_sends_media_and_validates_type(monkeypatch):
    captured: list[dict] = []

    def fake_post(url: str, *, headers: dict[str, str], payload: dict):
        captured.append({"url": url, "headers": headers, "payload": payload})
        return 200, {"message_id": "mid.123"}

    monkeypatch.setattr(channels, "_post", fake_post)
    adapter = channels.MessengerAdapter(page_access_token="page-tok")

    res = adapter.send(
        to_address="psid-99",
        body="caption ignored for media",
        reference="ref-1",
        attachment_type="audio",
        attachment_url="https://example.com/reply.mp3",
    )
    assert res.ok is True
    assert res.provider_message_id == "mid.123"
    assert captured[0]["payload"]["message"] == {
        "attachment": {
            "type": "audio",
            "payload": {"url": "https://example.com/reply.mp3", "is_reusable": True},
        }
    }

    bad = adapter.send(
        to_address="psid-99",
        body="hi",
        reference="ref-2",
        attachment_type="script",
        attachment_url="https://example.com/x",
    )
    assert bad.ok is False
    assert bad.error_code == "unsupported_attachment_type"
