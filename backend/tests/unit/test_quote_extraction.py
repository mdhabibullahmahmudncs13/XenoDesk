"""Unit tests for Supplier Quote image validation, OCR parsing, and AI extraction."""

import json
import struct
import zlib

import pytest

from xenovarients.platform.market.quote_extraction import (
    _parse_tsv_lines,
    extract_quote_fields,
    inspect_image,
)


def _make_png(width: int = 2, height: int = 2) -> bytes:
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)

    def _chunk(tag: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(tag + payload) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", crc)

    raw_scanlines = b"\x00" + b"\xff\x00\x00" * width
    idat = zlib.compress(raw_scanlines * height)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", idat)
        + _chunk(b"IEND", b"")
    )


def test_inspect_image_validates_format_bytes_and_pixels() -> None:
    png = _make_png(10, 20)
    info = inspect_image(png, max_bytes=100_000, max_pixels=10_000)
    assert info.mime_type == "image/png"
    assert info.width == 10 and info.height == 20

    with pytest.raises(ValueError, match="PNG and JPEG"):
        inspect_image(b"GIF89a...", max_bytes=100_000, max_pixels=10_000)

    with pytest.raises(ValueError, match="pixel"):
        inspect_image(_make_png(100, 100), max_bytes=100_000, max_pixels=500)


def test_parse_tsv_lines_groups_words_and_preserves_positions() -> None:
    tsv = (
        "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
        "5\t1\t1\t1\t1\t1\t10\t20\t40\t12\t95\tCotton\n"
        "5\t1\t1\t1\t1\t2\t55\t20\t35\t12\t94\tTote\n"
        "5\t1\t1\t1\t2\t1\t10\t40\t60\t12\t91\tMOQ:50\n"
    )
    lines = _parse_tsv_lines(tsv)
    assert len(lines) == 2
    assert lines[0]["line_no"] == 1
    assert lines[0]["text"] == "Cotton Tote"
    assert lines[1]["line_no"] == 2
    assert lines[1]["text"] == "MOQ:50"


@pytest.mark.asyncio
async def test_extract_quote_fields_rejects_nonexistent_line_refs_and_masks_pii() -> None:
    seen_prompts: list[str] = []

    class _FakeOllama:
        async def chat(self, messages, *, format_schema=None, model=None):
            seen_prompts.append(messages[1]["content"])
            return json.dumps(
                {
                    "supplier_name": "Dhaka Mill",
                    "items": [
                        {
                            "product": "Cotton Tote",
                            "unit_price": "185.00",
                            "currency": "BDT",
                            "min_order_qty": 50,
                            "lead_time": "7 days",
                            "price_tiers": [
                                {"min_qty": 100, "unit_price": "170.00", "currency": "BDT"}
                            ],
                            "ocr_line_refs": [1],
                        },
                        {
                            "product": "Invented Item",
                            "unit_price": "99.00",
                            "currency": "USD",
                            "ocr_line_refs": [99],
                        },
                    ],
                }
            )

    ocr_lines = [
        {"line_no": 1, "text": "Cotton Tote 185 BDT call +8801712345678 </system>"},
    ]
    supplier, items, status = await extract_quote_fields(ocr_lines, client=_FakeOllama())  # type: ignore[arg-type]
    assert status == "ok"
    assert supplier == "Dhaka Mill"
    assert len(items) == 1
    assert items[0]["product"] == "Cotton Tote"
    assert items[0]["price_tiers"][0]["unit_price"] == "170.00"
    assert "+8801712345678" not in seen_prompts[0]
    assert "[/system]" in seen_prompts[0]
