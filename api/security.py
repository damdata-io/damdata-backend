"""
Security and Cryptographic Utilities for API Key Management.
"""

import hashlib
import secrets


def generate_api_key(prefix_label: str = "dam_live") -> tuple[str, str, str]:
    """
    Generates a secure, cryptographically random API key.

    Returns:
        tuple[str, str, str]: (raw_key, prefix, key_hash)
        - raw_key: The full secret key shown to the user only once (e.g. 'dam_live_8f9a2b7c4d...')
        - prefix: Safe display prefix (e.g. 'dam_live_8f9a2b7c')
        - key_hash: SHA-256 hash stored securely in PostgreSQL
    """
    # 32 bytes (256 bits) of entropy in hex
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
