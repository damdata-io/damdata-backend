"""
Security and Cryptographic Utilities for API Key & JWT Session Management.
"""

import base64
import contextlib
import datetime
import hashlib
import hmac
import ipaddress
import json
import secrets
import socket
import urllib.parse

import bcrypt
from fastapi import HTTPException, status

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


# ------------------------------------------------------------------------------
# 5. SSRF (Server-Side Request Forgery) Prevention & Safe URL Validation
# ------------------------------------------------------------------------------
def is_safe_webhook_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """
    Evaluates whether an IP address is a safe public endpoint for outbound webhooks.
    Blocks:
    - Loopback (127.0.0.0/8, ::1)
    - Private addresses (RFC 1918: 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, fc00::/7)
    - Link-local (169.254.0.0/16, fe80::/10)
    - Multicast (224.0.0.0/4, ff00::/8)
    - Reserved (240.0.0.0/4)
    - Unspecified (0.0.0.0, ::)
    - Carrier-Grade NAT (100.64.0.0/10)
    - Current network (0.0.0.0/8)
    - Cloud instance metadata service (169.254.169.254)
    - Any non-global IP address
    """
    if not ip.is_global:
        return False
    if ip.is_loopback or ip.is_private or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified:
        return False

    # Explicit subnet filters for defense-in-depth
    cgnat_network = ipaddress.ip_network("100.64.0.0/10")
    if ip.version == 4 and ip in cgnat_network:
        return False

    current_network = ipaddress.ip_network("0.0.0.0/8")
    if ip.version == 4 and ip in current_network:
        return False

    # Block AWS/GCP/Azure/OpenStack link-local metadata endpoints explicitly
    metadata_network = ipaddress.ip_network("169.254.0.0/16")
    return not (ip.version == 4 and ip in metadata_network)


def validate_safe_webhook_url(url: str) -> str:
    """
    Validates that a webhook URL is safe against Server-Side Request Forgery (SSRF).
    Resolves hostname to IP addresses and rejects private, loopback, link-local,
    multicast, and cloud metadata destinations.

    Raises:
        HTTPException(status_code=400): If URL format is invalid, protocol is not HTTP/HTTPS,
        domain resolution fails, or destination points to an internal/private resource.

    Returns:
        str: Cleaned and validated URL.
    """
    if not url or not isinstance(url, str):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Adres URL webhooka jest wymagany.",
        )

    clean_url = url.strip()
    try:
        parsed = urllib.parse.urlsplit(clean_url)
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Niepoprawny format adresu URL: {e}",
        ) from e

    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Adres webhooka musi używać protokołu HTTP lub HTTPS.",
        )

    hostname = parsed.hostname
    if not hostname:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Niepoprawny adres URL: brak poprawnej nazwy hosta.",
        )

    hostname_lower = hostname.lower().strip("[]")

    # Fast reject known local / private hostnames and pseudo-domains
    if hostname_lower in ("localhost", "localhost.localdomain") or hostname_lower.endswith(
        (".local", ".internal", ".lan", ".home.arpa")
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Adres webhooka nie może wskazywać na zasoby sieci lokalnej, pętli zwrotnej ani metadanych chmurowych (SSRF Protection).",
        )

    # Check if hostname is an IP address directly (dotted decimal, integer, or hex)
    direct_ip: ipaddress.IPv4Address | ipaddress.IPv6Address | None = None
    try:
        if hostname_lower.isdigit():
            direct_ip = ipaddress.ip_address(int(hostname_lower))
        elif hostname_lower.startswith("0x") and len(hostname_lower) <= 10:
            with contextlib.suppress(ValueError):
                direct_ip = ipaddress.ip_address(int(hostname_lower, 16))
        else:
            direct_ip = ipaddress.ip_address(hostname_lower)
    except ValueError:
        direct_ip = None

    if direct_ip is not None:
        if not is_safe_webhook_ip(direct_ip):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Adres webhooka nie może wskazywać na zasoby sieci lokalnej, pętli zwrotnej ani metadanych chmurowych (SSRF Protection).",
            )
        return clean_url

    # Resolve domain via DNS
    target_port = parsed.port or (443 if scheme == "https" else 80)
    try:
        addr_info = socket.getaddrinfo(hostname_lower, target_port, proto=socket.IPPROTO_TCP)
    except socket.gaierror as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Nie można rozwiązać podanego adresu URL (błąd rozpoznawania nazwy DNS hosta). Upewnij się, że domena istnieje i jest dostępna w internecie.",
        ) from e
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Błąd podczas sprawdzania adresu hosta docelowego: {e}",
        ) from e

    if not addr_info:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Brak przypisanych adresów IP dla podanej domeny webhooka.",
        )

    # Verify all resolved IPs
    for entry in addr_info:
        sockaddr = entry[4]
        ip_str = sockaddr[0]
        try:
            resolved_ip = ipaddress.ip_address(ip_str)
            if not is_safe_webhook_ip(resolved_ip):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Adres webhooka nie może wskazywać na zasoby sieci lokalnej, pętli zwrotnej ani metadanych chmurowych (SSRF Protection).",
                )
        except ValueError as e:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Wykryto nieprawidłowy adres IP podczas rozpoznawania domeny webhooka.",
            ) from e

    return clean_url


def check_safe_webhook_url(url: str) -> tuple[bool, str | None]:
    """
    Non-raising helper that validates a webhook URL against SSRF vulnerabilities.
    Useful for background delivery dispatchers and asynchronous queues.

    Returns:
        tuple[bool, str | None]: (is_safe, error_message)
    """
    try:
        validate_safe_webhook_url(url)
        return True, None
    except HTTPException as exc:
        return False, str(exc.detail)
    except Exception as exc:
        return False, str(exc)
