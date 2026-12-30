from __future__ import annotations

import base64
from dataclasses import dataclass
import hashlib
import hmac
import json
import os
import time
from typing import Optional

PBKDF2_ROUNDS = 600_000
MIN_SECRET_BYTES = 32
# Every value this repository has ever shipped as a default. Anyone can read them.
PUBLISHED_SECRETS = frozenset(
    {
        "stockpulse-v2-dev-jwt-secret-change-in-prod",
        "stockpulse-v2-dev-secret-change-in-production",
        "ci-stockpulse-v2-secret",
    }
)

ROLE_RANK = {
    "VIEWER": 0,
    "PLANNER": 1,
    "SUPPLY_ADMIN": 2,
}


@dataclass(frozen=True)
class AuthClaims:
    user_id: int
    email: str
    full_name: str
    role: str
    exp: int


def get_jwt_secret() -> str:
    secret = os.getenv("JWT_SECRET", "").strip()
    if secret in PUBLISHED_SECRETS or len(secret.encode("utf-8")) < MIN_SECRET_BYTES:
        raise RuntimeError(
            f"JWT_SECRET must be set to a private value of at least {MIN_SECRET_BYTES} bytes, "
            "for example the output of: openssl rand -hex 32"
        )
    return secret


def role_has_at_least(actual: str, required: str) -> bool:
    a = ROLE_RANK.get(actual, -1)
    r = ROLE_RANK.get(required, -1)
    return a >= 0 and r >= 0 and a >= r


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ROUNDS, dklen=32)
    return f"pbkdf2_sha256${PBKDF2_ROUNDS}${salt.hex()}${dk.hex()}"


def needs_rehash(stored_hash: str) -> bool:
    return not stored_hash.startswith(f"pbkdf2_sha256${PBKDF2_ROUNDS}$")


# Checked when an email is unknown, so that the answer takes as long as for a known one.
UNKNOWN_USER_HASH = f"pbkdf2_sha256${PBKDF2_ROUNDS}${'00' * 16}${'00' * 32}"


def verify_password(password: str, stored_hash: str) -> bool:
    if not stored_hash:
        return False
    parts = stored_hash.split("$")
    if len(parts) != 4 or parts[0] != "pbkdf2_sha256":
        return False
    try:
        rounds = int(parts[1])
        if rounds <= 0:
            return False
        salt = bytes.fromhex(parts[2])
        expected = bytes.fromhex(parts[3])
    except ValueError:
        return False
    if not salt or len(expected) != 32:
        return False
    actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, rounds, dklen=32)
    return hmac.compare_digest(actual, expected)


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(raw: str) -> bytes:
    pad = "=" * ((4 - len(raw) % 4) % 4)
    return base64.urlsafe_b64decode(raw + pad)


def sign_jwt(
    user_id: int,
    email: str,
    full_name: str,
    role: str,
    secret: str,
    ttl_seconds: int = 12 * 3600,
) -> str:
    if ttl_seconds <= 0:
        ttl_seconds = 12 * 3600
    header = _b64url_encode(b'{"alg":"HS256","typ":"JWT"}')
    payload_obj = {
        "sub": user_id,
        "email": email,
        "fullName": full_name,
        "role": role,
        "exp": int(time.time()) + ttl_seconds,
    }
    payload = _b64url_encode(json.dumps(payload_obj, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{header}.{payload}"
    sig = hmac.new(secret.encode("utf-8"), signing_input.encode("ascii"), hashlib.sha256).digest()
    return f"{signing_input}.{_b64url_encode(sig)}"


def verify_jwt(
    token: Optional[str],
    secret: str,
    now_unix: Optional[int] = None,
) -> Optional[AuthClaims]:
    if not token or not token.strip():
        return None
    parts = token.strip().split(".")
    if len(parts) != 3:
        return None
    try:
        provided_sig = _b64url_decode(parts[2])
    except Exception:
        return None

    signing_input = f"{parts[0]}.{parts[1]}"
    expected_sig = hmac.new(
        secret.encode("utf-8"), signing_input.encode("utf-8"), hashlib.sha256
    ).digest()
    if not hmac.compare_digest(provided_sig, expected_sig):
        return None

    try:
        payload = json.loads(_b64url_decode(parts[1]).decode("utf-8"))
        exp = int(payload["exp"])
        now = int(time.time()) if now_unix is None else now_unix
        if exp <= now:
            return None
        role = str(payload["role"])
        if role not in ROLE_RANK:
            return None
        return AuthClaims(
            user_id=int(payload["sub"]),
            email=str(payload["email"]),
            full_name=str(payload["fullName"]),
            role=role,
            exp=exp,
        )
    except Exception:
        return None
