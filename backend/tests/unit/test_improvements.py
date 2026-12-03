"""Unit tests for secret encryption, voice/image review matching, and Meta ad insights parsing."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from xenovarients.core.config import get_settings
from xenovarients.core.security import decrypt_secret, encrypt_secret
from xenovarients.models.messaging import InboundMessageEvent
from xenovarients.platform.meta_ads_sync import _parse_insight_row
from xenovarients.platform.review_matching import _effective_content


def test_encrypt_and_decrypt_secret_roundtrip(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", "a" * 32)
    get_settings.cache_clear()
    try:
        enc = encrypt_secret("EAA-page-secret-token")
        assert enc.startswith("enc:")
        assert "EAA-page-secret-token" not in enc
        assert decrypt_secret(enc) == "EAA-page-secret-token"
        assert decrypt_secret("legacy-plain") == "legacy-plain"
        assert decrypt_secret("enc:corrupt") == ""
    finally:
        monkeypatch.delenv("JWT_SECRET", raising=False)
        get_settings.cache_clear()


def test_effective_content_combines_text_and_media_transcripts():
    event = InboundMessageEvent(
        business_id=uuid.uuid4(),
        provider_event_id="ev-1",
        channel="messenger",
        channel_user_id="psid-1",
        content=None,
        attachments=[
            {"type": "audio", "status": "ready", "extracted_text": "Great quality! REF-123"},
            {"type": "image", "status": "ready", "extracted_text": "Delivered on time"},
        ],
        received_at=datetime.now(UTC),
    )
    combined = _effective_content(event)
    assert "Great quality! REF-123" in combined
    assert "Delivered on time" in combined


def test_parse_insight_row_maps_objective_without_fabricating_missing_roas():
    objective, metrics = _parse_insight_row(
        {
            "ad_id": "1122",
            "ad_name": "Eid Promo",
            "objective": "OUTCOME_SALES",
            "impressions": "1500",
            "clicks": "45",
            "spend": "20.00",
            "actions": [{"action_type": "purchase", "value": "4"}],
        }
    )
    assert objective == "sales"
    assert metrics["impressions"] == 1500
    assert metrics["conversions"] == 4.0
    assert metrics["cpa"] == 5.0
    assert metrics["roas"] is None
