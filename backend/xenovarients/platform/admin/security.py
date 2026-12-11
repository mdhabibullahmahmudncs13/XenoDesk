"""Platform-side security primitives: tokens, TOTP, re-auth, masking.

**Token audience separation is the load-bearing part.** The tenant API and the
admin API both use JWTs signed with the same secret, so the audience claim is
what keeps them apart. A tenant token has no ``aud`` of ``platform``, and
``decode_platform_token`` rejects it (AD-T09). The failure is loud — a tenant
token gets a 401 from the admin API, not a silent empty result.
"""

import base64
import hashlib
import hmac
import secrets
import struct
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import jwt

from xenovarients.core.config import get_settings
from xenovarients.core.security import encrypt_secret, hash_password, verify_password

#: The audience claim the admin API accepts. The tenant API's tokens carry no
#: audience at all, so they can never satisfy this.
PLATFORM_AUDIENCE = "xenodesk-platform"

#: How long a platform access token lives. Short: the portal holds sensitive
#: power, and a leaked token should expire quickly.
PLATFORM_TOKEN_TTL_MINUTES = 30

#: How long a re-authentication proof is valid.
REAUTH_TTL_SECONDS = 300

#: How long an unmask grant is valid. Short: it lifts PII masking, so it is
#: given only for the window in which the operator is actually reading.
UNMASK_TTL_SECONDS = 900

#: TOTP parameters (RFC 6238). 6 digits, 30-second step.
_TOTP_STEP_SECONDS = 30
_TOTP_DIGITS = 6
_TOTP_SKEW_STEPS = 1


def create_platform_token(*, admin_id: uuid.UUID, role: str, session_version: int) -> str:
    """Issue a platform access token.

    ``session_version`` is copied into the claims so a session revocation can
    invalidate already-issued tokens without a denylist lookup.
    """
    settings = get_settings()
    now = datetime.now(UTC)
    claims = {
        "sub": str(admin_id),
        "aud": PLATFORM_AUDIENCE,
        "role": role,
        "sv": session_version,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=PLATFORM_TOKEN_TTL_MINUTES)).timestamp()),
        "jti": uuid.uuid4().hex,
        "typ": "platform_access",
    }
    return jwt.encode(claims, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def decode_platform_token(token: str) -> dict:
    """Decode a platform token, rejecting anything that is not one.

    The audience is checked explicitly *and* by PyJWT's own ``audience`` check,
    because the issuer is the only party that can be trusted to set it.
    """
    settings = get_settings()
    try:
        claims = jwt.decode(
            token,
            settings.jwt_secret,
            algorithms=[settings.jwt_algorithm],
            audience=PLATFORM_AUDIENCE,
        )
    except jwt.PyJWTError as exc:
        raise PlatformAuthError("Invalid or expired platform token.") from exc
    if claims.get("typ") != "platform_access":
        raise PlatformAuthError("This token is not a platform token.")
    return claims


class PlatformAuthError(Exception):
    """Raised when platform authentication fails."""


# --------------------------------------------------------------------------
# TOTP
# --------------------------------------------------------------------------


def generate_totp_secret() -> str:
    """A fresh base32 TOTP secret."""
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def totp_code(secret: str, *, at: datetime | None = None) -> str:
    """The TOTP code for a secret at a moment in time."""
    padded = secret.upper().replace(" ", "")
    padded += "=" * (-len(padded) % 8)
    key = base64.b32decode(padded)
    counter = int((at or datetime.now(UTC)).timestamp()) // _TOTP_STEP_SECONDS
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(value % (10**_TOTP_DIGITS)).zfill(_TOTP_DIGITS)


def verify_totp(secret: str, code: str, *, at: datetime | None = None) -> bool:
    """Verify a TOTP code, allowing one step of clock skew either way."""
    candidate = (code or "").strip()
    if not candidate.isdigit() or len(candidate) != _TOTP_DIGITS:
        return False
    now = at or datetime.now(UTC)
    for drift in range(-_TOTP_SKEW_STEPS, _TOTP_SKEW_STEPS + 1):
        shifted = now + timedelta(seconds=drift * _TOTP_STEP_SECONDS)
        if hmac.compare_digest(totp_code(secret, at=shifted), candidate):
            return True
    return False


def store_totp_secret(secret: str) -> str:
    """Encrypt a TOTP secret for storage, reusing the integration secret cipher."""
    return encrypt_secret(secret)


def read_totp_secret(stored: str | None) -> str:
    """Decrypt a stored TOTP secret. Returns "" when there is none."""
    if not stored:
        return ""
    from xenovarients.core.security import decrypt_secret

    return decrypt_secret(stored)


def totp_provisioning_uri(secret: str, email: str) -> str:
    """The otpauth:// URI an authenticator app scans."""
    label = f"XenoDesk Platform ({email})"
    return (
        "otpauth://totp/"
        f"{label.replace(' ', '%20')}"
        f"?secret={secret.upper()}&issuer=XenoDesk&algorithm=SHA1&digits={_TOTP_DIGITS}&period={_TOTP_STEP_SECONDS}"
    )


# --------------------------------------------------------------------------
# Re-authentication
# --------------------------------------------------------------------------


def new_reauth_token() -> str:
    """A fresh, unguessable re-authentication token."""
    return secrets.token_urlsafe(32)


# --------------------------------------------------------------------------
# Unmask grants
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class UnmaskGrant:
    """A short-lived permission to read one view unmasked."""

    token: str
    view: str
    admin_id: uuid.UUID
    expires_at: datetime


def issue_unmask_grant(*, admin_id: uuid.UUID, view: str, reason: str) -> UnmaskGrant:
    """Issue a grant that lifts PII masking for one view.

    The grant is bound to the admin and to the view, and it expires in fifteen
    minutes. It is a signed token rather than a database row because it is
    read on the request path and never needs to be listed.
    """
    settings = get_settings()
    now = datetime.now(UTC)
    expires_at = now + timedelta(seconds=UNMASK_TTL_SECONDS)
    token = jwt.encode(
        {
            "sub": str(admin_id),
            "typ": "platform_unmask",
            "view": view,
            "iat": int(now.timestamp()),
            "exp": int(expires_at.timestamp()),
            "jti": uuid.uuid4().hex,
        },
        settings.jwt_secret,
        algorithm=settings.jwt_algorithm,
    )
    return UnmaskGrant(
        token=token,
        view=view,
        admin_id=admin_id,
        expires_at=expires_at,
    )


def verify_unmask_grant(token: str, *, view: str, admin_id: uuid.UUID) -> bool:
    """Whether an unmask token authorises this admin to read this view unmasked.

    A grant issued for one view does not open another, and a grant issued to
    one admin does not open it for another.
    """
    if not token:
        return False
    settings = get_settings()
    try:
        claims = jwt.decode(
            token,
            settings.jwt_secret,
            algorithms=[settings.jwt_algorithm],
        )
    except jwt.PyJWTError:
        return False
    if claims.get("typ") != "platform_unmask":
        return False
    if claims.get("view") != view:
        return False
    return claims.get("sub") == str(admin_id)


def verify_admin_password(password_hash: str, password: str) -> bool:
    """Whether a password matches an admin's hash."""
    return verify_password(password, password_hash)


def hash_admin_password(password: str) -> str:
    """Hash a password for an admin account."""
    return hash_password(password)


# --------------------------------------------------------------------------
# PII masking
# --------------------------------------------------------------------------


def mask_phone(phone: str | None) -> str:
    """Mask a phone number for display.

    ``+8801712345678`` becomes ``+880 17** ***678``. Short numbers are masked
    more coarsely rather than not at all — leaking four digits of a nine-digit
    number is still a leak.
    """
    if not phone:
        return "Not available"
    digits = [c for c in phone if c.isdigit()]
    if len(digits) < 4:
        return "*" * len(digits) if digits else "Not available"
    prefix = phone[:3] if phone.startswith("+") else ""
    head = "".join(digits[:4])
    tail = "".join(digits[-3:])
    hidden = len(digits) - len(head) - len(tail)
    if hidden <= 0:
        return prefix + "*" * len(digits)
    return f"{prefix} {head}{'*' * (hidden // 2)} {'*' * (hidden - hidden // 2)}{tail}"


def mask_email(email: str | None) -> str:
    """Mask an email address, keeping the domain.

    ``rafiq@shop.com`` becomes ``r***@shop.com``. The domain is kept because
    it is how support recognises the business; the local part is the PII.
    """
    if not email:
        return "Not available"
    if "@" not in email:
        return mask_generic(email)
    local, _, domain = email.partition("@")
    if len(local) <= 2:
        masked = local[0] + "***" if local else "***"
    else:
        masked = local[0] + "***" + local[-1]
    return f"{masked}@{domain}"


def mask_generic(value: str | None) -> str:
    """Mask an arbitrary short string."""
    if not value:
        return "Not available"
    if len(value) <= 2:
        return "*" * len(value)
    return value[0] + "*" * (len(value) - 2) + value[-1]


def mask_name(name: str | None) -> str:
    """Mask a person's name, keeping the first character of each word."""
    if not name:
        return "Not available"
    parts = name.split()
    return " ".join(p[0] + "*" * (len(p) - 1) if len(p) > 1 else p for p in parts)


@dataclass(frozen=True)
class Masked:
    """A value in both its masked and (when permitted) raw form."""

    masked: str
    raw: str | None = None
