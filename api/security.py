"""
Security and Cryptographic Utilities for API Key & JWT Session Management.
"""

import base64
import datetime
import hashlib
import hmac
import json
import secrets

import bcrypt

from api.config import get_settings


# ------------------------------------------------------------------------------
# 1. API Key Generation & Verification
# ------------------------------------------------------------------------------
def generate_api_key(prefix_label: str = "dam_live") -> tuple[str, str, str]:
    """
    Generates a secure, cryptographically random API key.

    Returns:
        tuple[str, str, str]: (raw_key, prefix, key_hash)
        - raw_key: The full secret key shown to the user only once (e.g. 'dam_live_8f9a2b7c4d...')
        - prefix: Safe display prefix (e.g. 'dam_live_8f9a2b7c')
        - key_hash: SHA-256 hash stored securely in PostgreSQL
    """
    # 24 bytes (192 bits) of entropy in hex
    secret_part = secrets.token_hex(24)
    raw_key = f"{prefix_label}_{secret_part}"

    # Prefix consists of label + first 8 characters of secret
    prefix = f"{prefix_label}_{secret_part[:8]}"
    key_hash = hash_api_key(raw_key)

    return raw_key, prefix, key_hash


def hash_api_key(raw_key: str) -> str:
    """Computes SHA-256 hex digest of a raw API key."""
    if not raw_key:
        return ""
    return hashlib.sha256(raw_key.strip().encode("utf-8")).hexdigest()


# ------------------------------------------------------------------------------
# 2. Password Hashing (bcrypt)
# ------------------------------------------------------------------------------
def hash_password(password: str) -> str:
    """Hashes password using bcrypt with automatic salt generation."""
    salt = bcrypt.gensalt()
    return bcrypt.hashpw(password.encode("utf-8"), salt).decode("utf-8")


def verify_password(password: str, hashed_password: str) -> bool:
    """Verifies a plaintext password against a stored bcrypt hash."""
    try:
        return bcrypt.checkpw(password.encode("utf-8"), hashed_password.encode("utf-8"))
    except Exception:
        return False


# ------------------------------------------------------------------------------
# 3. JWT Access Token Management (RFC 7519 standard HMAC-SHA256)
# ------------------------------------------------------------------------------
def _b64encode(data: bytes) -> str:
    """URL-safe Base64 encode without padding."""
    return base64.urlsafe_b64encode(data).decode("utf-8").rstrip("=")


def _b64decode(data: str) -> bytes:
    """URL-safe Base64 decode with proper padding recovery."""
    padding = len(data) % 4
    if padding:
        data += "=" * (4 - padding)
    return base64.urlsafe_b64decode(data.encode("utf-8"))


def create_access_token(data: dict, expires_delta: datetime.timedelta | None = None) -> str:
    """Creates a signed JWT access token for web session authentication."""
    settings = get_settings()
    header = {"alg": "HS256", "typ": "JWT"}
    header_b64 = _b64encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))

    to_encode = data.copy()
    now = datetime.datetime.now(datetime.UTC)
    if expires_delta:
        expire = now + expires_delta
    else:
        expire = now + datetime.timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)

    to_encode["iat"] = int(now.timestamp())
    to_encode["exp"] = int(expire.timestamp())
    payload_b64 = _b64encode(json.dumps(to_encode, separators=(",", ":")).encode("utf-8"))

    message = f"{header_b64}.{payload_b64}".encode()
    signature = hmac.new(settings.JWT_SECRET.encode("utf-8"), message, hashlib.sha256).digest()
    sig_b64 = _b64encode(signature)

    return f"{header_b64}.{payload_b64}.{sig_b64}"


def decode_access_token(token: str) -> dict | None:
    """Decodes and validates a signed JWT access token."""
    if not token or not token.strip():
        return None

    settings = get_settings()
    parts = token.strip().split(".")
    if len(parts) != 3:
        return None

    header_b64, payload_b64, sig_b64 = parts

    # Cryptographically verify HMAC-SHA256 signature
    message = f"{header_b64}.{payload_b64}".encode()
    expected_sig = hmac.new(settings.JWT_SECRET.encode("utf-8"), message, hashlib.sha256).digest()
    expected_sig_b64 = _b64encode(expected_sig)

    if not hmac.compare_digest(sig_b64, expected_sig_b64):
        return None

    try:
        payload_json = _b64decode(payload_b64).decode("utf-8")
        payload = json.loads(payload_json)

        # Check expiration timestamp
        exp = payload.get("exp")
        if exp and exp < datetime.datetime.now(datetime.UTC).timestamp():
            return None

        return payload
    except Exception:
        return None


def create_featurebase_jwt(
    user_id: str | int,
    email: str,
    name: str | None = None,
    custom_fields: dict | None = None,
) -> str | None:
    """
    Creates a cryptographically signed HS256 JWT for Featurebase Single Sign-On.
    Follows https://help.featurebase.app/articles/5257986-creating-and-signing-a-jwt.
    Returns None if FEATUREBASE_JWT_SECRET is not configured.
    """
    settings = get_settings()
    secret = getattr(settings, "FEATUREBASE_JWT_SECRET", None)
    if not secret or not secret.strip():
        return None

    header = {"alg": "HS256", "typ": "JWT"}
    header_b64 = _b64encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))

    payload = {
        "id": str(user_id),
        "email": email.strip().lower(),
        "name": name.strip() if name else email.split("@")[0],
    }
    if custom_fields:
        for k, v in custom_fields.items():
            if v is not None:
                payload[k] = v

    payload_b64 = _b64encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    message = f"{header_b64}.{payload_b64}".encode()
    signature = hmac.new(secret.strip().encode("utf-8"), message, hashlib.sha256).digest()
    sig_b64 = _b64encode(signature)

    return f"{header_b64}.{payload_b64}.{sig_b64}"


# ------------------------------------------------------------------------------
# 4. Long-Lived Refresh Tokens
# ------------------------------------------------------------------------------
def generate_refresh_token() -> tuple[str, str]:
    """
    Generates a secure 30-day refresh token.

    Returns:
        tuple[str, str]: (raw_refresh_token, token_hash)
    """
    raw_token = f"dam_refresh_{secrets.token_urlsafe(36)}"
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    return raw_token, token_hash


def generate_unsubscribe_token(email: str) -> str:
    """Creates a cryptographic token for 1-click newsletter and marketing unsubscribe."""
    return create_access_token(
        data={"sub": email.lower().strip(), "type": "unsubscribe"},
        expires_delta=datetime.timedelta(days=365 * 5),
    )
