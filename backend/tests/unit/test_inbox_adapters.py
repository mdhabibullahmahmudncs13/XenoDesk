"""The Instagram and WhatsApp inbound adapters.

Both are pure payload parsers, so they are tested without a database. What matters:

- Instagram rides the Messenger envelope and is told apart by the adapter's channel.
- WhatsApp has its own envelope (``entry[].changes[].value.messages[]``) and the
  sender is a phone number.
- A payload with no messages produces no messages.
"""

import json

from xenovarients.platform.inbound import MetaWebhookAdapter, WhatsappWebhookAdapter


def _body(payload: dict) -> bytes:
    return json.dumps(payload).encode("utf-8")


def _instagram_payload(text: str = "Hello") -> dict:
    return {
        "object": "instagram",
        "entry": [
            {
                "id": "ig-page-1",
                "messaging": [
                    {
                        "sender": {"id": "ig-sender-1"},
                        "timestamp": 1764000000000,
                        "message": {"mid": "ig-mid-1", "text": text},
                        "conversation": {"id": "ig-conv-1"},
                    }
                ],
            }
        ],
    }


def _instagram_media_payload() -> dict:
    return {
        "object": "instagram",
        "entry": [
            {
                "id": "ig-page-1",
                "messaging": [
                    {
                        "sender": {"id": "ig-sender-1"},
                        "timestamp": 1764000000000,
                        "message": {
                            "mid": "ig-mid-2",
                            "attachments": [
                                {
                                    "type": "image",
                                    "payload": {"url": "https://example.test/photo.jpg"},
                                }
                            ],
                        },
                    }
                ],
            }
        ],
    }


def _whatsapp_payload(text: str = "Hello") -> dict:
    return {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "waba-1",
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "messaging_product": "whatsapp",
                            "messages": [
                                {
                                    "id": "wamid.ABC123",
                                    "from": "8801712345678",
                                    "timestamp": "1764000000",
                                    "type": "text",
                                    "text": {"body": text},
                                }
                            ],
                        },
                    }
                ],
            }
        ],
    }


def _whatsapp_media_payload() -> dict:
    return {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "waba-1",
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "messaging_product": "whatsapp",
                            "messages": [
                                {
                                    "id": "wamid.MEDIA1",
                                    "from": "8801712345678",
                                    "timestamp": "1764000000",
                                    "type": "image",
                                    "image": {"id": "media-1", "mime_type": "image/jpeg"},
                                }
                            ],
                        },
                    }
                ],
            }
        ],
    }


def test_instagram_text_is_parsed_with_the_instagram_channel():
    adapter = MetaWebhookAdapter(channel="instagram")
    messages = adapter.parse(body=_body(_instagram_payload("Hi there")), headers={})

    assert len(messages) == 1
    message = messages[0]
    assert message.channel == "instagram"
    assert message.channel_user_id == "ig-sender-1"
    assert message.content == "Hi there"
    assert message.provider_event_id == "ig-mid-1"
    assert message.conversation_id == "ig-conv-1"


def test_instagram_media_becomes_an_attachment():
    adapter = MetaWebhookAdapter(channel="instagram")
    messages = adapter.parse(body=_body(_instagram_media_payload()), headers={})

    assert len(messages) == 1
    message = messages[0]
    assert message.content is None
    assert len(message.attachments) == 1
    assert message.attachments[0].type == "image"


def test_messenger_still_parses_as_messenger():
    """The shared envelope does not change the existing channel."""
    adapter = MetaWebhookAdapter()
    payload = _instagram_payload("Hello")
    payload["object"] = "page"
    messages = adapter.parse(body=_body(payload), headers={})

    assert len(messages) == 1
    assert messages[0].channel == "messenger"


def test_whatsapp_text_is_parsed_with_the_phone_number_as_sender():
    adapter = WhatsappWebhookAdapter()
    messages = adapter.parse(body=_body(_whatsapp_payload("Hello")), headers={})

    assert len(messages) == 1
    message = messages[0]
    assert message.channel == "whatsapp"
    assert message.channel_user_id == "8801712345678"
    assert message.content == "Hello"
    assert message.provider_event_id == "wamid.ABC123"


def test_whatsapp_media_becomes_an_attachment_without_a_url():
    adapter = WhatsappWebhookAdapter()
    messages = adapter.parse(body=_body(_whatsapp_media_payload()), headers={})

    assert len(messages) == 1
    message = messages[0]
    assert message.content is None
    assert len(message.attachments) == 1
    assert message.attachments[0].type == "image"


def test_a_whatsapp_status_payload_produces_no_messages():
    """``value.statuses`` is a delivery receipt, not a message."""
    adapter = WhatsappWebhookAdapter()
    payload = {
        "entry": [
            {
                "changes": [
                    {
                        "value": {
                            "statuses": [
                                {
                                    "id": "wamid.SENT",
                                    "status": "delivered",
                                    "timestamp": "1764000000",
                                }
                            ]
                        }
                    }
                ]
            }
        ]
    }
    assert adapter.parse(body=_body(payload), headers={}) == []


def test_a_payload_without_entries_produces_no_messages():
    assert WhatsappWebhookAdapter().parse(body=_body({"object": "page"}), headers={}) == []
    assert MetaWebhookAdapter().parse(body=_body({"object": "page"}), headers={}) == []
