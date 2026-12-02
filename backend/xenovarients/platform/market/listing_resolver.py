"""Resolve a supplier listing URL or item ID into structured importer fields.

Best-effort metadata reader: detects marketplace & default currency/shipping from the
URL or selected platform, checks public page metadata (JSON-LD, Open Graph, meta tags)
over a guarded HTTP fetch, and falls back to the URL slug when a marketplace blocks
automated page reads. Never fabricates prices: if no real price is found, ``unit_price``
stays ``None``.
"""

from __future__ import annotations

import asyncio
import html
import ipaddress
import json
import re
import socket
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser
from typing import Any
from urllib.parse import unquote, urljoin, urlparse

import httpx

_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
_TIMEOUT = httpx.Timeout(6.0, connect=3.0)
_MAX_BYTES = 512 * 1024
_MAX_REDIRECTS = 3
_SUPPORTED_CURRENCIES = frozenset({"USD", "CNY", "BDT"})

_MARKETPLACE_DEFAULTS: dict[str, tuple[str, str]] = {
    "Alibaba": ("USD", "Air/Sea cargo (BD customs clearance)"),
    "DHgate": ("USD", "Direct door-to-door shipping"),
    "1688": ("CNY", "China domestic + BD forwarding agent"),
    "Pinduoduo": ("CNY", "China domestic + BD forwarding agent"),
    "Goofish": ("CNY", "Surplus lot + BD forwarding agent"),
    "SkyBuyBD": ("BDT", "Doorstep delivery in Bangladesh (Air/Sea cargo)"),
}

# (domain suffix, marketplace option, default currency, default shipping note)
_DOMAIN_RULES: tuple[tuple[str, str, str, str | None], ...] = (
    ("alibaba.com", "Alibaba", "USD", _MARKETPLACE_DEFAULTS["Alibaba"][1]),
    ("dhgate.com", "DHgate", "USD", _MARKETPLACE_DEFAULTS["DHgate"][1]),
    ("1688.com", "1688", "CNY", _MARKETPLACE_DEFAULTS["1688"][1]),
    ("yangkeduo.com", "Pinduoduo", "CNY", _MARKETPLACE_DEFAULTS["Pinduoduo"][1]),
    ("pinduoduo.com", "Pinduoduo", "CNY", _MARKETPLACE_DEFAULTS["Pinduoduo"][1]),
    ("goofish.com", "Goofish", "CNY", _MARKETPLACE_DEFAULTS["Goofish"][1]),
    ("2.taobao.com", "Goofish", "CNY", _MARKETPLACE_DEFAULTS["Goofish"][1]),
    ("skybuybd.com", "SkyBuyBD", "BDT", _MARKETPLACE_DEFAULTS["SkyBuyBD"][1]),
    ("daraz.com.bd", "Other", "BDT", "Local Bangladesh delivery"),
    ("aliexpress.com", "Other", "USD", "Cross-border standard shipping"),
    ("taobao.com", "Other", "CNY", "China domestic + BD forwarding agent"),
    ("tmall.com", "Other", "CNY", "China domestic + BD forwarding agent"),
)

_ID_URL_TEMPLATES: dict[str, tuple[re.Pattern[str], str]] = {
    "Alibaba": (re.compile(r"^\d{6,20}$"), "https://www.alibaba.com/product-detail/_{id}.html"),
    "DHgate": (re.compile(r"^\d{6,20}$"), "https://www.dhgate.com/product/-/{id}.html"),
    "1688": (re.compile(r"^\d{6,20}$"), "https://detail.1688.com/offer/{id}.html"),
    "Pinduoduo": (
        re.compile(r"^\d{6,20}$"),
        "https://mobile.yangkeduo.com/goods.html?goods_id={id}",
    ),
    "Goofish": (re.compile(r"^\d{6,20}$"), "https://www.goofish.com/item?id={id}"),
    "SkyBuyBD": (
        re.compile(r"^[A-Za-z0-9_-]{3,120}$"),
        "https://skybuybd.com/product/{id}",
    ),
}

_BLOCKED_TITLES = (
    "just a moment",
    "attention required",
    "access denied",
    "robot check",
    "security check",
    "verify you are human",
    "captcha",
    "403 forbidden",
    "404 not found",
    "page not found",
    "error 404",
)

_TITLE_SUFFIX_RE = re.compile(
    r"\s*(?:-|\||—|·)\s*(?:"
    r"alibaba\.com|dhgate(?:\.com)?|1688\.com|pinduoduo|goofish|skybuybd|"
    r"(?:www\.)?daraz\.com\.bd|aliexpress(?:\.com)?|buy online.*$"
    r")\s*$",
    re.IGNORECASE,
)

_CURRENCY_AMOUNT_RE = re.compile(
    r"(?P<cur>US\s*\$|\$|USD|CNY|RMB|¥|BDT|৳)\s*(?P<amt>\d[\d,]*(?:\.\d{1,2})?)",
    re.IGNORECASE,
)

_SLUG_NOISE = frozenset(
    {
        "product",
        "products",
        "product-detail",
        "item",
        "items",
        "offer",
        "goods",
        "detail",
        "wholesale",
        "index",
        "p",
        "dp",
    }
)


@dataclass(frozen=True)
class ResolvedListing:
    listing_id: str
    marketplace: str | None = None
    title: str | None = None
    unit_price: Decimal | None = None
    currency: str | None = None
    shipping_estimate: str | None = None
    source: str = "none"
    note: str | None = None


class _MetaHtmlParser(HTMLParser):
    """Collect meta tags, <title>, and JSON-LD script blocks from HTML."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.meta: dict[str, str] = {}
        self.title_parts: list[str] = []
        self.json_ld_blocks: list[str] = []
        self._in_title = False
        self._in_json_ld = False
        self._json_ld_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lower = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        if lower == "meta":
            key = (
                attr_map.get("property")
                or attr_map.get("name")
                or attr_map.get("itemprop")
                or ""
            ).strip().lower()
            content = attr_map.get("content", "").strip()
            if key and content and key not in self.meta:
                self.meta[key] = content
        elif lower == "title":
            self._in_title = True
        elif lower == "script" and attr_map.get("type", "").lower().startswith(
            "application/ld+json"
        ):
            self._in_json_ld = True
            self._json_ld_parts = []

    def handle_endtag(self, tag: str) -> None:
        lower = tag.lower()
        if lower == "title":
            self._in_title = False
        elif lower == "script" and self._in_json_ld:
            self._in_json_ld = False
            block = "".join(self._json_ld_parts).strip()
            if block:
                self.json_ld_blocks.append(block)
            self._json_ld_parts = []

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title_parts.append(data)
        elif self._in_json_ld:
            self._json_ld_parts.append(data)


def normalize_url(raw: str) -> str | None:
    """Return an http(s) URL when ``raw`` is a URL or bare domain/path, else None."""
    value = raw.strip()
    if not value or any(ch.isspace() for ch in value):
        return None
    if value.startswith(("http://", "https://")):
        parsed = urlparse(value)
        return value if parsed.hostname else None
    # Handle pasted domain/path without scheme (e.g. www.alibaba.com/product-detail/...)
    if "/" in value and "." in value.split("/", 1)[0]:
        candidate = f"https://{value}"
        parsed = urlparse(candidate)
        if parsed.hostname and "." in parsed.hostname:
            return candidate
    return None


def detect_marketplace_from_url(url: str) -> tuple[str | None, str | None, str | None]:
    """Return ``(marketplace, default_currency, default_shipping)`` for a URL."""
    host = (urlparse(url).hostname or "").lower()
    if not host:
        return None, None, None
    for suffix, marketplace, currency, shipping in _DOMAIN_RULES:
        if host == suffix or host.endswith(f".{suffix}"):
            return marketplace, currency, shipping
    return "Other", None, None


def normalize_currency(raw: str | None) -> str | None:
    """Map currency symbols/aliases to one of USD, CNY, BDT."""
    if not raw:
        return None
    cleaned = raw.strip().upper().replace(" ", "")
    if cleaned in _SUPPORTED_CURRENCIES:
        return cleaned
    if cleaned in {"RMB", "¥", "CN¥"}:
        return "CNY"
    if cleaned in {"$", "US$"}:
        return "USD"
    if cleaned in {"৳", "TK", "TAKA"}:
        return "BDT"
    return None


def _parse_decimal(raw: Any) -> Decimal | None:
    if raw is None or isinstance(raw, bool):
        return None
    text = str(raw).replace(",", "").strip()
    if not text:
        return None
    match = re.search(r"\d+(?:\.\d{1,4})?", text)
    if match is None:
        return None
    try:
        value = Decimal(match.group(0))
    except InvalidOperation:
        return None
    return value if value > 0 else None


def _clean_title(raw: str | None) -> str | None:
    if not raw:
        return None
    text = re.sub(r"\s+", " ", html.unescape(raw)).strip()
    if not text:
        return None
    lower = text.lower()
    if any(blocked in lower for blocked in _BLOCKED_TITLES):
        return None
    stripped = _TITLE_SUFFIX_RE.sub("", text).strip(" -|·—")
    return stripped or text


def title_from_url(url: str) -> str | None:
    """Extract a human-readable product title from a URL slug when possible."""
    path = unquote(urlparse(url).path)
    segments = [seg for seg in path.split("/") if seg]
    for seg in reversed(segments):
        stem = re.sub(r"\.(?:html?|php|aspx?)$", "", seg, flags=re.IGNORECASE)
        # Strip trailing item/seller IDs such as _1600123456789 or -i12345678-s9876
        stem = re.sub(r"(?:-i\d+(?:-s\d+)?|_\d{5,})$", "", stem, flags=re.IGNORECASE)
        if not stem or stem.isdigit() or stem.lower() in _SLUG_NOISE:
            continue
        words = re.sub(r"[-_+]+", " ", stem).strip()
        if len(words) < 3 or words.isdigit():
            continue
        return words.title() if words.islower() else words
    return None


def _find_product_ld(node: Any) -> dict[str, Any] | None:
    if isinstance(node, list):
        for item in node:
            found = _find_product_ld(item)
            if found is not None:
                return found
        return None
    if not isinstance(node, dict):
        return None
    raw_type = node.get("@type")
    types = [raw_type] if isinstance(raw_type, str) else list(raw_type or [])
    if any(str(t).lower() == "product" for t in types):
        return node
    if "@graph" in node:
        return _find_product_ld(node["@graph"])
    return None


def _extract_offer(offers: Any) -> tuple[Decimal | None, str | None]:
    candidate = offers[0] if isinstance(offers, list) and offers else offers
    if not isinstance(candidate, dict):
        return None, None
    currency = normalize_currency(candidate.get("priceCurrency"))
    price = _parse_decimal(
        candidate.get("price")
        or candidate.get("lowPrice")
        or candidate.get("highPrice")
    )
    if price is None and isinstance(candidate.get("priceSpecification"), dict):
        spec = candidate["priceSpecification"]
        price = _parse_decimal(spec.get("price") or spec.get("minPrice"))
        currency = currency or normalize_currency(spec.get("priceCurrency"))
    return price, currency


def parse_listing_html(raw_html: str) -> tuple[str | None, Decimal | None, str | None]:
    """Extract ``(title, unit_price, currency)`` from listing HTML."""
    parser = _MetaHtmlParser()
    parser.feed(raw_html)
    parser.close()

    title: str | None = None
    price: Decimal | None = None
    currency: str | None = None

    for block in parser.json_ld_blocks:
        try:
            payload = json.loads(block)
        except json.JSONDecodeError:
            continue
        product = _find_product_ld(payload)
        if product is None:
            continue
        title = title or _clean_title(
            str(product.get("name")) if product.get("name") else None
        )
        offer_price, offer_currency = _extract_offer(product.get("offers"))
        if offer_price is not None and price is None:
            price = offer_price
            currency = offer_currency
        if title and price is not None:
            break

    meta = parser.meta
    if title is None:
        title = _clean_title(
            meta.get("og:title")
            or meta.get("twitter:title")
            or meta.get("title")
            or "".join(parser.title_parts)
        )

    if price is None:
        meta_currency = normalize_currency(
            meta.get("product:price:currency")
            or meta.get("og:price:currency")
            or meta.get("pricecurrency")
        )
        meta_price = _parse_decimal(
            meta.get("product:price:amount")
            or meta.get("og:price:amount")
            or meta.get("price")
        )
        if meta_price is not None:
            price = meta_price
            currency = currency or meta_currency

    if price is None:
        for text in (
            meta.get("twitter:data1"),
            meta.get("og:description"),
            meta.get("description"),
        ):
            if not text:
                continue
            match = _CURRENCY_AMOUNT_RE.search(text)
            if match is not None:
                parsed = _parse_decimal(match.group("amt"))
                matched_cur = normalize_currency(match.group("cur"))
                if parsed is not None and matched_cur is not None:
                    price = parsed
                    currency = matched_cur
                    break

    return title, price, currency


async def _is_safe_public_url(url: str, *, check_dns: bool = True) -> bool:
    """Reject non-HTTP(S) schemes and non-global IPs to prevent SSRF."""
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return False
    host = parsed.hostname.lower().rstrip(".")
    if host == "localhost" or host.endswith((".local", ".internal", ".localhost")):
        return False

    try:
        ip_literal = ipaddress.ip_address(host)
    except ValueError:
        ip_literal = None

    if ip_literal is not None:
        return ip_literal.is_global

    if not check_dns:
        return True

    try:
        infos = await asyncio.to_thread(
            socket.getaddrinfo,
            host,
            parsed.port or (443 if parsed.scheme == "https" else 80),
            proto=socket.IPPROTO_TCP,
        )
    except socket.gaierror:
        return False

    if not infos:
        return False
    for info in infos:
        addr = str(info[4][0])
        try:
            ip = ipaddress.ip_address(addr.split("%", 1)[0])
        except ValueError:
            return False
        if not ip.is_global:
            return False
    return True


async def _fetch_html(
    url: str,
    *,
    client: httpx.AsyncClient | None = None,
) -> str | None:
    """Fetch up to ``_MAX_BYTES`` of an HTML page while guarding redirects."""
    owns_client = client is None
    client = client or httpx.AsyncClient(
        headers={
            "User-Agent": _USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        },
        timeout=_TIMEOUT,
        follow_redirects=False,
    )
    current = url
    try:
        for _ in range(_MAX_REDIRECTS + 1):
            if not await _is_safe_public_url(current, check_dns=owns_client):
                return None
            async with client.stream("GET", current) as response:
                if response.status_code in {301, 302, 303, 307, 308}:
                    location = response.headers.get("location")
                    if not location:
                        return None
                    current = urljoin(current, location)
                    continue
                if response.status_code != 200:
                    return None
                content_type = response.headers.get("content-type", "").lower()
                if content_type and "html" not in content_type and "xml" not in content_type:
                    return None
                chunks: list[bytes] = []
                total = 0
                async for chunk in response.aiter_bytes():
                    remaining = _MAX_BYTES - total
                    if remaining <= 0:
                        break
                    chunks.append(chunk[:remaining])
                    total += len(chunks[-1])
                    if total >= _MAX_BYTES:
                        break
                encoding = response.encoding or "utf-8"
                return b"".join(chunks).decode(encoding, errors="replace")
    except httpx.HTTPError:
        return None
    finally:
        if owns_client:
            await client.aclose()
    return None


async def resolve_listing(
    query: str,
    *,
    marketplace: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> ResolvedListing:
    """Resolve a supplier listing URL or item ID into autofill fields."""
    cleaned = query.strip()
    if not cleaned:
        return ResolvedListing(listing_id="", source="none")

    url = normalize_url(cleaned)
    detected_marketplace: str | None = None
    default_currency: str | None = None
    default_shipping: str | None = None
    candidate_url = url

    if url is not None:
        detected_marketplace, default_currency, default_shipping = (
            detect_marketplace_from_url(url)
        )
    else:
        chosen = marketplace if marketplace in _MARKETPLACE_DEFAULTS else None
        if chosen is not None:
            detected_marketplace = chosen
            default_currency, default_shipping = _MARKETPLACE_DEFAULTS[chosen]
            pattern, template = _ID_URL_TEMPLATES[chosen]
            if pattern.match(cleaned):
                candidate_url = template.format(id=cleaned)

    title: str | None = None
    unit_price: Decimal | None = None
    currency = default_currency
    source = "marketplace" if detected_marketplace else "none"
    note: str | None = None

    if candidate_url is not None:
        raw_html = await _fetch_html(candidate_url, client=client)
        if raw_html:
            parsed_title, parsed_price, parsed_currency = parse_listing_html(raw_html)
            if parsed_title:
                title = parsed_title
                source = "page"
            if parsed_price is not None and (
                parsed_currency is None or parsed_currency in _SUPPORTED_CURRENCIES
            ):
                unit_price = parsed_price
                if parsed_currency is not None:
                    currency = parsed_currency
                source = "page"

        if title is None:
            slug_title = title_from_url(candidate_url)
            if slug_title:
                title = slug_title
                if source != "page":
                    source = "url"

    if source == "page" and unit_price is None:
        note = "Filled listing details; enter unit price manually if not listed."
    elif source == "url":
        note = "Filled title from URL; marketplace blocked automated price fetch."
    elif source == "marketplace" and title is None:
        note = "Applied marketplace currency and shipping defaults."

    return ResolvedListing(
        listing_id=cleaned,
        marketplace=detected_marketplace,
        title=title,
        unit_price=unit_price,
        currency=currency,
        shipping_estimate=default_shipping,
        source=source,
        note=note,
    )
