"""Security primitives: username normalization, Argon2id hashing, session tokens, CSRF, and origin checks."""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import re
import secrets
from functools import lru_cache
from urllib.parse import urlparse

from argon2 import PasswordHasher, Type as Argon2Type
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from fastapi import Request

from app.core.config import Settings
from app.core.errors import ApiError

USERNAME_PATTERN = re.compile(r"^[a-z0-9](?:[a-z0-9._-]{1,30}[a-z0-9])?$")

_DUMMY_SECRET = "aura-dummy-timing-equalizer-secret-placeholder-only"


def normalize_username(raw_username: str) -> str:
    """Trim whitespace, fold to ASCII lowercase, and enforce AURA username rules."""
    normalized = raw_username.strip().lower()
    if not USERNAME_PATTERN.fullmatch(normalized):
        raise ApiError(
            status_code=422,
            code="INVALID_USERNAME",
            message=(
                "Username must be 3-32 characters of lowercase letters, digits, dots, "
                "underscores, or hyphens, starting and ending with a letter or digit."
            ),
        )
    return normalized


def validate_password_policy(password: str, settings: Settings) -> str:
    """Validate password bounds without trimming or silently truncating characters."""
    if "\x00" in password:
        raise ApiError(
            status_code=422,
            code="INVALID_PASSWORD",
            message="Password contains unsupported NUL bytes.",
        )
    if len(password) < settings.password_min_length:
        raise ApiError(
            status_code=422,
            code="PASSWORD_TOO_SHORT",
            message=f"Password must be at least {settings.password_min_length} characters long.",
        )
    if len(password) > settings.password_max_length:
        raise ApiError(
            status_code=422,
            code="PASSWORD_TOO_LONG",
            message=f"Password must be at most {settings.password_max_length} characters long.",
        )
    return password


@lru_cache(maxsize=8)
def _build_password_hasher(
    time_cost: int, memory_cost: int, parallelism: int
) -> PasswordHasher:
    return PasswordHasher(
        time_cost=time_cost,
        memory_cost=memory_cost,
        parallelism=parallelism,
        hash_len=32,
        salt_len=16,
        type=Argon2Type.ID,
    )


def get_password_hasher(settings: Settings) -> PasswordHasher:
    """Return an OWASP-calibrated Argon2id PasswordHasher matching active settings."""
    return _build_password_hasher(
        settings.argon2_time_cost,
        settings.argon2_memory_cost,
        settings.argon2_parallelism,
    )


@lru_cache(maxsize=8)
def _get_dummy_hash(time_cost: int, memory_cost: int, parallelism: int) -> str:
    return _build_password_hasher(time_cost, memory_cost, parallelism).hash(_DUMMY_SECRET)


def hash_password(password: str, settings: Settings) -> str:
    """Hash a validated password with Argon2id (never truncated)."""
    validate_password_policy(password, settings)
    return get_password_hasher(settings).hash(password)


def verify_password(
    password: str, stored_hash: str, settings: Settings
) -> tuple[bool, bool]:
    """Verify password against Argon2id hash; return `(is_valid, needs_rehash)`."""
    if "\x00" in password or len(password) > settings.password_max_length:
        return False, False
    hasher = get_password_hasher(settings)
    try:
        hasher.verify(stored_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False, False
    return True, hasher.check_needs_rehash(stored_hash)


def equalize_login_timing(password: str, settings: Settings) -> None:
    """Perform constant-cost Argon2id work when a username lookup misses."""
    dummy_hash = _get_dummy_hash(
        settings.argon2_time_cost,
        settings.argon2_memory_cost,
        settings.argon2_parallelism,
    )
    try:
        get_password_hasher(settings).verify(dummy_hash, password[: settings.password_max_length])
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return


def generate_session_token() -> str:
    """Return a cryptographically random opaque session bearer cookie value."""
    return secrets.token_urlsafe(32)


def hash_session_token(raw_token: str) -> str:
    """Compute SHA-256 hex digest persisted in `sessions.token_hash`."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _sign_csrf_payload(subject: str, nonce: str, settings: Settings) -> str:
    secret = settings.auth_secret_key.get_secret_value().encode("utf-8")
    message = f"{subject}:{nonce}".encode("utf-8")
    return hmac.new(secret, message, hashlib.sha256).hexdigest()


def create_csrf_token(subject: str, settings: Settings) -> str:
    """Mint an HMAC-bound CSRF token tied to a session ID or `'anon'`."""
    nonce = secrets.token_hex(16)
    signature = _sign_csrf_payload(subject, nonce, settings)
    return f"{subject}.{nonce}.{signature}"


def verify_csrf_token(
    token: str, *, expected_subjects: tuple[str, ...], settings: Settings
) -> bool:
    """Validate format, allowed subject binding, and HMAC-SHA256 signature."""
    parts = token.split(".")
    if len(parts) != 3:
        return False
    subject, nonce, provided_sig = parts
    if subject not in expected_subjects or not nonce or not provided_sig:
        return False
    expected_sig = _sign_csrf_payload(subject, nonce, settings)
    return hmac.compare_digest(provided_sig, expected_sig)


def _normalize_origin(raw_url: str) -> str | None:
    parsed = urlparse(raw_url.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return None
    return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"


def validate_trusted_origin(request: Request, settings: Settings) -> None:
    """Reject cross-site state-changing requests based on Sec-Fetch-Site, Origin, and Referer."""
    sec_fetch_site = (request.headers.get("sec-fetch-site") or "").strip().lower()
    if sec_fetch_site == "cross-site":
        raise ApiError(
            status_code=403,
            code="CSRF_CROSS_SITE_REJECTED",
            message="Cross-site state-changing requests are not permitted.",
        )

    trusted = settings.trusted_origin_set
    origin = request.headers.get("origin")
    if origin is not None:
        normalized_origin = _normalize_origin(origin)
        if not normalized_origin or normalized_origin not in trusted:
            raise ApiError(
                status_code=403,
                code="UNTRUSTED_ORIGIN",
                message="Request origin is not in the configured trusted origins list.",
            )
        return

    referer = request.headers.get("referer")
    if referer is not None:
        normalized_referer = _normalize_origin(referer)
        if not normalized_referer or normalized_referer not in trusted:
            raise ApiError(
                status_code=403,
                code="UNTRUSTED_REFERER",
                message="Request referer origin is not in the configured trusted origins list.",
            )


def _parse_ip(raw_ip: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        return ipaddress.ip_address(raw_ip.strip())
    except ValueError:
        return None


def extract_client_ip(request: Request, settings: Settings) -> str:
    """Return authenticated client IP, honoring X-Forwarded-For only from configured proxies."""
    peer_host = request.client.host if request.client and request.client.host else "127.0.0.1"
    peer_ip = _parse_ip(peer_host)
    if peer_ip is None:
        return "unknown"

    trusted_nets: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
    for cidr in settings.trusted_proxy_cidr_list:
        try:
            trusted_nets.append(ipaddress.ip_network(cidr, strict=False))
        except ValueError:
            continue

    is_trusted_proxy = any(peer_ip in net for net in trusted_nets)
    if not is_trusted_proxy:
        return str(peer_ip)

    xff = request.headers.get("x-forwarded-for", "")
    candidates = [item.strip() for item in xff.split(",") if item.strip()]
    for raw_candidate in reversed(candidates):
        parsed = _parse_ip(raw_candidate)
        if parsed is None:
            continue
        if not any(parsed in net for net in trusted_nets):
            return str(parsed)
    return str(peer_ip)
