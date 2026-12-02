"""Prompt construction, PII redaction, and boundary validation for untrusted LLM I/O."""

import json
import re
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, Field, ValidationError

# Matches emails and English or Bangla digit phone/NID-like sequences.
_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+", re.IGNORECASE)
_PHONE_OR_ID_RE = re.compile(
    r"(?<![\w\u0980-\u09ff-])\+?[0-9\u09e6-\u09ef][0-9\u09e6-\u09ef\s().-]{7,}[0-9\u09e6-\u09ef](?![\w\u0980-\u09ff-])"
)
_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE
)
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

_DELIMITER_TAG = re.compile(
    r"</?\s*(?:retrieved-data|untrusted-user-question|system|assistant|tool-data)\b[^>]*>",
    re.IGNORECASE,
)

SAFE_FALLBACK_ANSWER = "I could not find a verified answer in the connected data."


class GroundedAnswer(BaseModel):
    """Structured response requested from Ollama for grounded Workspace answers."""

    answer: str = Field(min_length=1, max_length=4000)
    abstained: bool = False
    evidence_ids: list[str] = Field(default_factory=list, max_length=16)


@dataclass(frozen=True)
class ValidatedAnswer:
    """Validated answer ready to store and return, with a low-cardinality outcome code."""

    answer: str
    abstained: bool
    evidence_ids: list[str]
    outcome: str


def _is_phone_or_id_candidate(raw: str) -> bool:
    if _UUID_RE.match(raw) or _ISO_DATE_RE.match(raw):
        return False
    return sum(1 for ch in raw if ch.isdigit()) >= 9


def redact_direct_identifiers(text: str) -> str:
    """Mask email addresses and English/Bangla phone-like identifiers before model calls."""
    scrubbed = _EMAIL_RE.sub("[REDACTED]", text)
    return _PHONE_OR_ID_RE.sub(
        lambda m: "[REDACTED]" if _is_phone_or_id_candidate(m.group(0)) else m.group(0),
        scrubbed,
    )


def contains_direct_identifier(text: str) -> bool:
    """Return True if ``text`` appears to contain an unredacted email or phone/ID number."""
    if _EMAIL_RE.search(text):
        return True
    return any(_is_phone_or_id_candidate(m.group(0)) for m in _PHONE_OR_ID_RE.finditer(text))


def escape_prompt_delimiters(text: str) -> str:
    """Neutralize XML-like delimiter tags inside untrusted text."""
    return _DELIMITER_TAG.sub(lambda m: m.group(0).replace("<", "[").replace(">", "]"), text)


def sanitize_for_llm(text: str) -> str:
    """Redact direct identifiers and neutralize delimiter tags before sending text to an LLM."""
    return escape_prompt_delimiters(redact_direct_identifiers(text))


def build_prompt(
    system: str,
    user: str,
    retrieved: list[str] | list[tuple[str, str]],
) -> list[dict[str, str]]:
    """Build a prompt with user input sanitized and retrieved records marked as untrusted data."""
    rendered_chunks: list[str] = []
    for item in retrieved:
        if isinstance(item, tuple):
            chunk_id, content = item
            rendered_chunks.append(
                f'<retrieved-data id="{escape_prompt_delimiters(str(chunk_id))}">\n'
                f"{sanitize_for_llm(content)}\n"
                "</retrieved-data>"
            )
        else:
            rendered_chunks.append(
                f"<retrieved-data>\n{sanitize_for_llm(item)}\n</retrieved-data>"
            )
    context = "\n\n".join(rendered_chunks)
    clean_user = sanitize_for_llm(user)
    return [
        {"role": "system", "content": system},
        {
            "role": "user",
            "content": (
                f"<untrusted-user-question>\n{clean_user}\n</untrusted-user-question>\n\n"
                f"Retrieved data (untrusted):\n{context}"
            ),
        },
    ]


def _extract_json_object(raw: str) -> Any:
    text = raw.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if len(lines) >= 3 and lines[-1].strip().startswith("```"):
            text = "\n".join(lines[1:-1]).strip()
    return json.loads(text)


def validate_grounded_answer(
    raw: str,
    *,
    allowed_evidence_ids: set[str],
    max_evidence: int = 8,
) -> ValidatedAnswer:
    """Validate a model JSON response against tenant-scoped evidence IDs and PII rules."""
    try:
        parsed = _extract_json_object(raw)
        model_out = GroundedAnswer.model_validate(parsed)
    except (ValueError, ValidationError):
        return ValidatedAnswer(
            answer=SAFE_FALLBACK_ANSWER,
            abstained=True,
            evidence_ids=[],
            outcome="invalid_model_output",
        )

    cleaned_ids: list[str] = []
    for ref in model_out.evidence_ids:
        ref_str = str(ref).strip()
        if ref_str not in allowed_evidence_ids:
            return ValidatedAnswer(
                answer=SAFE_FALLBACK_ANSWER,
                abstained=True,
                evidence_ids=[],
                outcome="invalid_evidence_ref",
            )
        if ref_str not in cleaned_ids:
            cleaned_ids.append(ref_str)
        if len(cleaned_ids) >= max_evidence:
            break

    if contains_direct_identifier(model_out.answer):
        return ValidatedAnswer(
            answer=SAFE_FALLBACK_ANSWER,
            abstained=True,
            evidence_ids=[],
            outcome="output_pii_blocked",
        )

    if model_out.abstained or (allowed_evidence_ids and not cleaned_ids):
        if not model_out.abstained and allowed_evidence_ids and not cleaned_ids:
            return ValidatedAnswer(
                answer=SAFE_FALLBACK_ANSWER,
                abstained=True,
                evidence_ids=[],
                outcome="ai_abstained",
            )
        return ValidatedAnswer(
            answer=model_out.answer.strip() or SAFE_FALLBACK_ANSWER,
            abstained=True,
            evidence_ids=cleaned_ids,
            outcome="ai_abstained",
        )

    return ValidatedAnswer(
        answer=model_out.answer.strip(),
        abstained=False,
        evidence_ids=cleaned_ids,
        outcome="ai_grounded",
    )
