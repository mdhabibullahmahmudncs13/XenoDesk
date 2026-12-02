"""Small Ollama client with bounded concurrency, usage capture, and explicit failures."""

import asyncio
from dataclasses import dataclass
from typing import Any

import httpx

from xenovarients.core.config import get_settings


class LlmUnavailable(RuntimeError):
    """Raised when Ollama cannot satisfy a request."""


@dataclass(frozen=True)
class ChatResult:
    """Text response plus provider-reported token counts when Ollama supplies them."""

    content: str
    input_tokens: int = 0
    output_tokens: int = 0
    model: str = ""


class OllamaClient:
    def __init__(self, *, chat_model: str | None = None) -> None:
        settings = get_settings()
        self._base_url = settings.ollama_base_url.rstrip("/")
        self._chat_model = chat_model or settings.llm_chat_model
        self._embedding_model = settings.embedding_model
        self._semaphore = asyncio.Semaphore(settings.llm_max_concurrency)

    async def embed(self, text: str) -> list[float]:
        async with self._semaphore:
            embedding = await self._post_embedding(text)
        expected = get_settings().embedding_dim
        if len(embedding) != expected:
            raise LlmUnavailable(
                f"Embedding dimension mismatch: expected {expected}, got {len(embedding)}."
            )
        return embedding

    async def chat_with_usage(
        self,
        messages: list[dict[str, str]],
        *,
        format_schema: dict[str, Any] | str | None = None,
        model: str | None = None,
    ) -> ChatResult:
        """Send a chat request to Ollama and return content + reported token counts."""
        chosen_model = model or self._chat_model
        body: dict[str, Any] = {
            "model": chosen_model,
            "messages": messages,
            "stream": False,
        }
        if format_schema is not None:
            body["format"] = format_schema

        async with self._semaphore:
            try:
                async with httpx.AsyncClient(timeout=60) as client:
                    response = await client.post(f"{self._base_url}/api/chat", json=body)
                response.raise_for_status()
            except (httpx.HTTPError, ValueError) as exc:
                raise LlmUnavailable("Ollama chat is unavailable.") from exc
            payload: Any = response.json()
            content = payload.get("message", {}).get("content")
            if not isinstance(content, str):
                raise LlmUnavailable("Ollama returned an invalid chat response.")
            return ChatResult(
                content=content,
                input_tokens=max(0, int(payload.get("prompt_eval_count") or 0)),
                output_tokens=max(0, int(payload.get("eval_count") or 0)),
                model=str(payload.get("model") or chosen_model),
            )

    async def chat(
        self,
        messages: list[dict[str, str]],
        *,
        format_schema: dict[str, Any] | str | None = None,
        model: str | None = None,
    ) -> str:
        result = await self.chat_with_usage(messages, format_schema=format_schema, model=model)
        return result.content

    async def _post_embedding(self, text: str) -> list[float]:
        try:
            async with httpx.AsyncClient(timeout=60) as client:
                response = await client.post(
                    f"{self._base_url}/api/embed",
                    json={"model": self._embedding_model, "input": text},
                )
            response.raise_for_status()
        except (httpx.HTTPError, ValueError) as exc:
            raise LlmUnavailable("Ollama embeddings are unavailable.") from exc
        payload: Any = response.json()
        embeddings = payload.get("embeddings")
        if (
            not isinstance(embeddings, list)
            or not embeddings
            or not isinstance(embeddings[0], list)
        ):
            raise LlmUnavailable("Ollama returned an invalid embedding response.")
        return [float(value) for value in embeddings[0]]
