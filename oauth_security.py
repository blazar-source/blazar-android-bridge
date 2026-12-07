"""Security primitives for the opt-in BLAZAR owner OAuth 2.1 authority.

No routes, client registration or credential issuing live in this module.
Only a future isolated OAuth issuer may call these functions; the existing
Bearer Gateway is deliberately not modified by importing this file.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import re
import secrets
from urllib.parse import urlsplit

_PKCE = re.compile(r"^[A-Za-z0-9._~-]{43,128}$")
_TOKEN = re.compile(r"^[A-Za-z0-9_-]{32,512}$")
_HOST = re.compile(r"^[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?$")


def new_opaque_token() -> str:
    """Generate a 384-bit unguessable credential for codes, sessions or tokens."""
    return secrets.token_urlsafe(48)


def digest_token(value: str) -> str:
    if not isinstance(value, str) or not _TOKEN.fullmatch(value):
        raise ValueError("invalid opaque credential syntax")
    return hashlib.sha256(value.encode("ascii")).hexdigest()


def token_matches(value: str, expected_sha256: str) -> bool:
    """Never persist plaintext credentials in the OAuth data store."""
    if not isinstance(expected_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", expected_sha256):
        return False
    try:
        actual = digest_token(value)
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(actual, expected_sha256)


def validate_s256_challenge(challenge: str, method: str) -> None:
    if method != "S256" or not isinstance(challenge, str) or not _PKCE.fullmatch(challenge):
        raise ValueError("PKCE S256 is mandatory")


def verify_s256(verifier: str, challenge: str) -> bool:
    if not isinstance(verifier, str) or not _PKCE.fullmatch(verifier):
        return False
    try:
        validate_s256_challenge(challenge, "S256")
    except ValueError:
        return False
    actual = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
    return hmac.compare_digest(actual, challenge)


def validate_redirect_uri(uri: str) -> str:
    """Validate a redirect URI before storing it in a registered client.

    Public HTTPS is required; loopback HTTP is permitted for native clients
    under RFC 8252. No wildcard, fragments, userinfo or non-loopback HTTP.
    Exact registered redirect string matching is enforced separately.
    """
    if not isinstance(uri, str) or not 12 <= len(uri) <= 2048:
        raise ValueError("invalid redirect URI")
    if any(ord(c) <= 32 or ord(c) == 127 or c == "\\" for c in uri):
        raise ValueError("redirect URI has forbidden characters")
    try:
        uri.encode("ascii")
        u = urlsplit(uri)
        host = u.hostname
        port = u.port
    except (UnicodeError, ValueError):
        raise ValueError("invalid redirect URI syntax") from None
    if not host or u.username is not None or u.password is not None or u.fragment:
        raise ValueError("redirect URI cannot contain userinfo or fragments")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        if not _HOST.fullmatch(host) or "." not in host or "*" in host:
            raise ValueError("invalid redirect host") from None
        loopback = host == "localhost"
        if host.endswith((".local", ".internal", ".lan", ".localhost")) and not loopback:
            raise ValueError("redirect URI has private hostname")
    else:
        loopback = ip.is_loopback
        if not ip.is_global and not loopback:
            raise ValueError("redirect URI has nonpublic IP")
    if u.scheme == "https":
        if port is not None and port not in range(1, 65536):
            raise ValueError("invalid redirect port")
    elif u.scheme == "http" and loopback:
        if port is None:
            raise ValueError("native HTTP loopback redirect needs port")
    else:
        raise ValueError("redirect must use HTTPS or native HTTP loopback")
    return uri


def redirect_is_registered(requested: str, registered: list[str]) -> bool:
    """Exact-match redirect, except dynamic port for loopback native apps.

    Prevent attacker-controlled URL parameters or wildcard matching.
    """
    try:
        validate_redirect_uri(requested)
    except ValueError:
        return False
    for allowed in registered:
        try:
            validate_redirect_uri(allowed)
        except ValueError:
            continue
        if hmac.compare_digest(requested, allowed):
            return True
        ru, au = urlsplit(requested), urlsplit(allowed)
        if (ru.scheme == au.scheme == "http" and ru.hostname == au.hostname
                and ru.hostname in {"127.0.0.1", "::1", "localhost"}
                and ru.path == au.path and ru.query == au.query):
            return True
    return False


def resource_is_expected(resource: str | None, canonical: str) -> bool:
    """RFC 8707 audience-bound token requests must target only our MCP URL."""
    return isinstance(resource, str) and hmac.compare_digest(resource, canonical)
