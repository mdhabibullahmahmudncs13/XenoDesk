"""Unit tests for supplier listing URL/ID auto-fill resolution."""

from decimal import Decimal

import httpx
import pytest

from xenovarients.platform.market.listing_resolver import (
    detect_marketplace_from_url,
    normalize_url,
    parse_listing_html,
    resolve_listing,
    title_from_url,
)


def test_detect_marketplace_and_normalize_url() -> None:
    assert detect_marketplace_from_url("https://www.alibaba.com/product-detail/a_1.html")[:2] == (
        "Alibaba",
        "USD",
    )
    assert detect_marketplace_from_url("https://detail.1688.com/offer/778899.html")[:2] == (
        "1688",
        "CNY",
    )
    assert detect_marketplace_from_url("https://www.dhgate.com/product/buds/999.html")[:2] == (
        "DHgate",
        "USD",
    )
    assert detect_marketplace_from_url(
        "https://mobile.yangkeduo.com/goods.html?goods_id=1"
    )[:2] == (
        "Pinduoduo",
        "CNY",
    )
    assert detect_marketplace_from_url("https://www.goofish.com/item?id=555")[:2] == (
        "Goofish",
        "CNY",
    )
    assert detect_marketplace_from_url("https://skybuybd.com/product/wireless-mic")[:2] == (
        "SkyBuyBD",
        "BDT",
    )
    assert normalize_url("www.alibaba.com/product-detail/earbuds_123456.html") == (
        "https://www.alibaba.com/product-detail/earbuds_123456.html"
    )
    assert normalize_url("1600123456789") is None


def test_parse_listing_html_prefers_json_ld_and_strips_suffixes() -> None:
    html_doc = """
    <html>
      <head>
        <title>Ignored Fallback - Alibaba.com</title>
        <script type="application/ld+json">
          {
            "@context": "https://schema.org/",
            "@type": "Product",
            "name": "ANC Wireless Earbuds Pro - Alibaba.com",
            "offers": {"@type": "Offer", "price": "4.85", "priceCurrency": "USD"}
          }
        </script>
      </head>
    </html>
    """
    title, price, currency = parse_listing_html(html_doc)
    assert title == "ANC Wireless Earbuds Pro"
    assert price == Decimal("4.85")
    assert currency == "USD"


def test_parse_listing_html_reads_og_meta_and_ignores_bot_wall() -> None:
    og_html = """
    <html>
      <head>
        <meta property="og:title" content="Portable Mini Fan USB | SkyBuyBD" />
        <meta property="product:price:amount" content="650" />
        <meta property="product:price:currency" content="BDT" />
      </head>
    </html>
    """
    assert parse_listing_html(og_html) == ("Portable Mini Fan USB", Decimal("650"), "BDT")

    blocked_html = "<html><head><title>Just a moment...</title></head></html>"
    assert parse_listing_html(blocked_html) == (None, None, None)


def test_title_from_url_extracts_clean_slug() -> None:
    url = "https://www.alibaba.com/product-detail/wireless-noise-cancelling-earbuds_1600987654321.html"
    assert title_from_url(url) == "Wireless Noise Cancelling Earbuds"


@pytest.mark.asyncio
async def test_resolve_listing_fetches_page_and_falls_back_to_slug() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "1600111222333" in str(request.url):
            return httpx.Response(
                200,
                headers={"content-type": "text/html"},
                text=(
                    '<html><head><meta property="og:title" content="Studio Condenser Mic">'
                    '<meta property="og:price:amount" content="11.20">'
                    '<meta property="og:price:currency" content="USD"></head></html>'
                ),
            )
        return httpx.Response(403, text="Forbidden")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        resolved = await resolve_listing(
            "https://www.alibaba.com/product-detail/studio-mic_1600111222333.html",
            client=client,
        )
        assert resolved.marketplace == "Alibaba"
        assert resolved.title == "Studio Condenser Mic"
        assert resolved.unit_price == Decimal("11.20")
        assert resolved.currency == "USD"
        assert resolved.source == "page"

        fallback = await resolve_listing(
            "https://www.dhgate.com/product/smart-watch-amoled-series/987654321.html",
            client=client,
        )
        assert fallback.marketplace == "DHgate"
        assert fallback.title == "Smart Watch Amoled Series"
        assert fallback.unit_price is None
        assert fallback.currency == "USD"
        assert fallback.source == "url"


@pytest.mark.asyncio
async def test_resolve_listing_blocks_private_and_loopback_urls() -> None:
    called = False

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(200, text="<title>Internal</title>")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        res = await resolve_listing("http://127.0.0.1:8001/secret-product", client=client)
        assert called is False
        assert res.unit_price is None

        res_meta = await resolve_listing("http://169.254.169.254/latest/meta-data", client=client)
        assert called is False
        assert res_meta.unit_price is None
