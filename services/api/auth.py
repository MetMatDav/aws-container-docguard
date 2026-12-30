"""Cryptographic Bearer JWT (HS256) verification and RBAC dependencies for docguard-api.

Provides zero-dependency stdlib HS256 JWT validation (signature, exp, iss, aud,
sub, roles) for authenticated deployments and unit tests, plus explicit opt-in
local-lab bypass when DOCGUARD_AUTH_MODE=disabled.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
from dataclasses import dataclass
from typing import Protocol

from fastapi import HTTPException, status

ROLE_UPLOADER = "invoice_uploader"
ROLE_REVIEWER = "invoice_reviewer"


@dataclass(frozen=True)
class VerifiedPrincipal:
    subject: str
    roles: frozenset[str]


class TokenVerifier(Protocol):
    def verify_bearer_token(self, token: str) -> VerifiedPrincipal: ...


def _b64url_decode(segment: str) -> bytes:
    padding = "=" * (-len(segment) % 4)
    return base64.urlsafe_b64decode(segment + padding)


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def issue_hs256_token(
    *,
    subject: str,
    roles: list[str],
    secret: str,
    issuer: str = "docguard-auth",
    audience: str = "docguard-api",
    ttl_seconds: int = 3600,
    now: int | None = None,
) -> str:
    """Issue a compact HS256 JWT (used by tests and local authenticated tooling)."""
    iat = int(time.time()) if now is None else now
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {
        "sub": subject,
        "roles": roles,
        "iss": issuer,
        "aud": audience,
        "iat": iat,
        "exp": iat + ttl_seconds,
    }
    h_b64 = _b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    p_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{h_b64}.{p_b64}".encode("ascii")
    sig = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{h_b64}.{p_b64}.{_b64url_encode(sig)}"


class HS256JwtVerifier:
    """Verify HS256 JWTs with strict algorithm, signature, exp, iss, and aud checks."""

    def __init__(
        self,
        *,
        secret: str,
        issuer: str = "docguard-auth",
        audience: str = "docguard-api",
    ) -> None:
        if len(secret) < 16:
            raise ValueError("JWT signing secret must be at least 16 characters")
        self._secret = secret.encode("utf-8")
        self._issuer = issuer
        self._audience = audience

    def verify_bearer_token(self, token: str) -> VerifiedPrincipal:
        parts = token.split(".")
        if len(parts) != 3:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Malformed bearer token",
            )
        h_b64, p_b64, s_b64 = parts
        try:
            header = json.loads(_b64url_decode(h_b64))
            payload = json.loads(_b64url_decode(p_b64))
            provided_sig = _b64url_decode(s_b64)
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid token encoding",
            ) from exc

        if not isinstance(header, dict) or header.get("alg") != "HS256":
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Unsupported JWT algorithm",
            )

        expected_sig = hmac.new(
            self._secret,
            f"{h_b64}.{p_b64}".encode("ascii"),
            hashlib.sha256,
        ).digest()
        if not hmac.compare_digest(provided_sig, expected_sig):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid token signature",
            )

        if not isinstance(payload, dict):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid token claims",
            )

        now = int(time.time())
        exp = payload.get("exp")
        if not isinstance(exp, (int, float)) or exp <= now:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Token has expired",
            )
        if payload.get("iss") != self._issuer:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid token issuer",
            )
        aud = payload.get("aud")
        aud_ok = aud == self._audience or (isinstance(aud, list) and self._audience in aud)
        if not aud_ok:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid token audience",
            )

        subject = payload.get("sub")
        if not isinstance(subject, str) or not subject.strip():
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Token missing subject claim",
            )

        raw_roles = payload.get("roles", [])
        if not isinstance(raw_roles, list) or not all(isinstance(r, str) for r in raw_roles):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid token roles claim",
            )

        return VerifiedPrincipal(subject=subject.strip(), roles=frozenset(raw_roles))


def build_auth_verifier_from_env() -> tuple[bool, TokenVerifier | None]:
    """Resolve auth settings from environment; fails closed when DOCGUARD_AUTH_MODE=jwt."""
    mode = os.environ.get("DOCGUARD_AUTH_MODE", "disabled").strip().lower()
    if mode == "disabled":
        return False, None
    if mode == "jwt":
        secret = os.environ.get("DOCGUARD_JWT_SECRET", "")
        issuer = os.environ.get("DOCGUARD_JWT_ISSUER", "docguard-auth")
        audience = os.environ.get("DOCGUARD_JWT_AUDIENCE", "docguard-api")
        if not secret:
            raise RuntimeError("DOCGUARD_AUTH_MODE=jwt requires DOCGUARD_JWT_SECRET (>= 16 chars)")
        return True, HS256JwtVerifier(secret=secret, issuer=issuer, audience=audience)
    raise RuntimeError(f"Unsupported DOCGUARD_AUTH_MODE '{mode}'; expected 'jwt' or 'disabled'")
