"""Inbound Meta/channel media download and extraction (image, audio, video)."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import logging
import os
import shutil
import tempfile
from collections.abc import Awaitable, Callable
from hashlib import sha256
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from xenovarients.core.config import get_settings
from xenovarients.models.messaging import InboundMessageEvent
from xenovarients.platform.market.quote_extraction import run_ocr

logger = logging.getLogger(__name__)

_META_MEDIA_HOSTS = ("fbcdn.net", "facebook.com", "fbsbx.com")
_MIME_EXTENSIONS = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/webp": "webp",
    "audio/mpeg": "mp3",
    "audio/mp4": "m4a",
    "audio/aac": "aac",
    "audio/ogg": "ogg",
    "audio/wav": "wav",
    "video/mp4": "mp4",
    "video/quicktime": "mov",
}
_TYPE_DEFAULT_EXT = {"image": "jpg", "audio": "m4a", "video": "mp4", "file": "bin"}

MediaDownloader = Callable[[str, str | None], Awaitable[tuple[bytes, str | None]]]


def _is_meta_host(host: str) -> bool:
    lowered = host.lower()
    return any(lowered == suffix or lowered.endswith(f".{suffix}") for suffix in _META_MEDIA_HOSTS)


async def default_downloader(
    url: str, page_access_token: str | None = None
) -> tuple[bytes, str | None]:
    """Download an HTTPS media attachment cleanly up to `inbound_media_max_bytes`."""
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.netloc:
        raise ValueError("Attachment URL must use HTTPS.")

    settings = get_settings()
    headers: dict[str, str] = {}
    if page_access_token and parsed.hostname and _is_meta_host(parsed.hostname):
        headers["Authorization"] = f"Bearer {page_access_token}"

    chunks: list[bytes] = []
    total = 0
    async with (
        httpx.AsyncClient(
            timeout=settings.inbound_media_timeout_seconds,
            follow_redirects=False,
        ) as client,
        client.stream("GET", url, headers=headers) as response,
    ):
        response.raise_for_status()
        async for chunk in response.aiter_bytes(65_536):
            total += len(chunk)
            if total > settings.inbound_media_max_bytes:
                raise ValueError("Attachment exceeds maximum byte limit.")
            chunks.append(chunk)
        content_type = response.headers.get("content-type", "").split(";")[0].strip() or None
    return b"".join(chunks), content_type


async def _describe_image_with_ollama(path: Path, *, timeout_seconds: float) -> str:
    """Optional Ollama multimodal fallback when configured via `OLLAMA_VISION_MODEL`."""
    settings = get_settings()
    if not settings.ollama_vision_model:
        return ""
    encoded = base64.b64encode(path.read_bytes()).decode("ascii")
    payload = {
        "model": settings.ollama_vision_model,
        "stream": False,
        "messages": [
            {
                "role": "user",
                "content": "Briefly describe this customer image and transcribe visible text.",
                "images": [encoded],
            }
        ],
    }
    try:
        async with httpx.AsyncClient(timeout=timeout_seconds) as client:
            endpoint = f"{settings.ollama_base_url.rstrip('/')}/api/chat"
            resp = await client.post(endpoint, json=payload)
        resp.raise_for_status()
        data = resp.json()
        content = (data.get("message") or {}).get("content")
        return str(content).strip()[:1000] if content else ""
    except (httpx.HTTPError, ValueError):
        return ""


async def extract_image_text(path: Path, *, timeout_seconds: float) -> tuple[str, str]:
    """Run Tesseract `ben+eng` OCR first, falling back to optional Ollama vision."""
    lines, status = await run_ocr(path, timeout_seconds=timeout_seconds)
    if lines:
        joined = " ".join(str(line.get("text") or "").strip() for line in lines).strip()
        return joined[:1500], "ready"
    vision = await _describe_image_with_ollama(path, timeout_seconds=timeout_seconds)
    if vision:
        return vision, "ready"
    return "", status


async def transcribe_audio(path: Path, *, timeout_seconds: float) -> tuple[str, str]:
    """Transcribe voice notes using `whisper_command` or `whisper` if installed."""
    settings = get_settings()
    command = settings.whisper_command or shutil.which("whisper")
    if not command:
        return "", "stt_unavailable"

    with tempfile.TemporaryDirectory(prefix="xenodesk-stt-") as tmpdir:
        try:
            proc = await asyncio.create_subprocess_exec(
                command,
                str(path),
                "--model",
                "base",
                "--output_format",
                "txt",
                "--output_dir",
                tmpdir,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except FileNotFoundError:
            return "", "stt_unavailable"

        try:
            async with asyncio.timeout(timeout_seconds):
                await proc.communicate()
        except TimeoutError:
            proc.kill()
            await proc.wait()
            return "", "stt_timeout"

        if proc.returncode != 0:
            return "", "stt_failed"
        txt_file = Path(tmpdir) / f"{path.stem}.txt"
        if not txt_file.is_file():
            return "", "stt_empty"
        transcript = txt_file.read_text(encoding="utf-8", errors="replace").strip()
        return transcript[:2000], ("ready" if transcript else "stt_empty")


async def extract_video_text(path: Path, *, timeout_seconds: float) -> tuple[str, str]:
    """Extract video audio track with `ffmpeg` and transcribe it via `transcribe_audio`."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        return "", "video_extractor_unavailable"

    with tempfile.TemporaryDirectory(prefix="xenodesk-vid-") as tmpdir:
        wav_path = Path(tmpdir) / "audio.wav"
        try:
            proc = await asyncio.create_subprocess_exec(
                ffmpeg_bin,
                "-y",
                "-i",
                str(path),
                "-vn",
                "-acodec",
                "pcm_s16le",
                "-ar",
                "16000",
                "-ac",
                "1",
                str(wav_path),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except FileNotFoundError:
            return "", "video_extractor_unavailable"

        try:
            async with asyncio.timeout(timeout_seconds):
                await proc.communicate()
        except TimeoutError:
            proc.kill()
            await proc.wait()
            return "", "video_timeout"

        if proc.returncode != 0 or not wav_path.is_file():
            return "", "video_no_audio"
        return await transcribe_audio(wav_path, timeout_seconds=timeout_seconds)


async def process_event_attachments(
    event: InboundMessageEvent,
    *,
    downloader: MediaDownloader | None = None,
    storage_dir: Path | None = None,
    page_access_token: str | None = None,
) -> list[dict[str, Any]]:
    """Download pending media attachments on `event` and extract text/transcripts."""
    raw = getattr(event, "attachments", None)
    if not isinstance(raw, list) or not raw:
        return []

    settings = get_settings()
    fetch = downloader or default_downloader
    base_dir = (storage_dir or Path(settings.inbound_media_storage_dir)) / str(event.business_id)
    base_dir.mkdir(parents=True, exist_ok=True)

    updated: list[dict[str, Any]] = []
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        item = dict(entry)
        status = item.get("status", "pending")
        if status != "pending":
            updated.append(item)
            continue

        url = item.get("url")
        if not isinstance(url, str) or not url:
            item["status"] = "missing_url"
            updated.append(item)
            continue

        kind = str(item.get("type") or "file").lower()
        token = page_access_token or settings.meta_page_access_token
        try:
            data, fetched_mime = await fetch(url, token)
        except Exception as exc:  # noqa: BLE001 — media failure must not drop message
            logger.warning("Inbound media download failed: %s", exc)
            item["status"] = "download_failed"
            item["error"] = str(exc)[:200]
            updated.append(item)
            continue

        mime = fetched_mime or item.get("mime_type")
        ext = _MIME_EXTENSIONS.get(str(mime), _TYPE_DEFAULT_EXT.get(kind, "bin"))
        digest = sha256(data).hexdigest()
        file_path = base_dir / f"{digest[:24]}.{ext}"
        file_path.write_bytes(data)
        with contextlib.suppress(OSError):
            os.chmod(file_path, 0o600)

        item["mime_type"] = mime
        item["size_bytes"] = len(data)
        item["sha256"] = digest
        item["stored_path"] = str(file_path)

        extracted = ""
        outcome = "stored"
        if kind == "image":
            extracted, outcome = await extract_image_text(
                file_path, timeout_seconds=settings.inbound_media_timeout_seconds
            )
        elif kind == "audio":
            extracted, outcome = await transcribe_audio(
                file_path, timeout_seconds=settings.inbound_media_timeout_seconds
            )
        elif kind == "video":
            extracted, outcome = await extract_video_text(
                file_path, timeout_seconds=settings.inbound_media_timeout_seconds
            )

        if extracted:
            item["extracted_text"] = extracted
        item["status"] = outcome
        updated.append(item)

    event.attachments = updated
    return updated
