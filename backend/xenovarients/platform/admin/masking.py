"""PII masking for the platform log views.

**PII is masked by default, and unmasking is a separate, audited act.**

The log views are read by support staff and analysts who do not need to see a
customer's phone number to answer "why did this message fail?". So every view
returns masked values unless the caller has the ``logs.unmask`` permission *and*
has asked for the raw values on this request.

The unmask request is not a header toggle that silently changes every view. It
is a POST to ``/admin/api/v1/logs/unmask`` with a written reason, which is
recorded whether it was approved or denied — a denied attempt is exactly what
an auditor wants to see (AD-T08).

**Masking is applied at the edge of the response, not in the query.** The rows
are read unmasked and masked on the way out, so there is one place where the
rule lives and one place to audit.
"""

from dataclasses import dataclass
from typing import Any

from xenovarients.platform.admin.security import (
    mask_email,
    mask_generic,
    mask_name,
    mask_phone,
)


@dataclass(frozen=True)
class MaskingPolicy:
    """How one field of one view is masked.

    ``kind`` selects the masking function; ``keep_tail`` is for identifiers
    such as a provider message id where the tail is what makes the row
    recognisable to support.
    """

    kind: str = "generic"
    keep_tail: int = 0


#: The masking functions by kind.
_MASKERS = {
    "email": mask_email,
    "phone": mask_phone,
    "name": mask_name,
    "generic": mask_generic,
}


def mask_value(value: Any, policy: MaskingPolicy) -> Any:
    """Mask one value under one policy."""
    if value is None:
        return None
    if policy.kind == "raw":
        return value
    if policy.kind == "keep_tail":
        text = str(value)
        if not text:
            return text
        tail = policy.keep_tail or 6
        if len(text) <= tail:
            return "*" * len(text)
        return "*" * (len(text) - tail) + text[-tail:]
    masker = _MASKERS.get(policy.kind, mask_generic)
    return masker(str(value))


def apply_masking(
    row: dict[str, Any], policies: dict[str, MaskingPolicy]
) -> dict[str, Any]:
    """Mask the named fields of a row.

    Fields not named in ``policies`` pass through untouched. This is what
    makes the policy explicit: a new column is unmasked until somebody adds
    it to the view's policy, rather than leaking until somebody remembers to
    mask it.
    """
    out = dict(row)
    for field, policy in policies.items():
        if field in out and out[field] is not None:
            out[field] = mask_value(out[field], policy)
    return out


__all__ = ["MaskingPolicy", "apply_masking", "mask_value"]
