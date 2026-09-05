"""
Unit tests for Featurebase SSO JWT minting and cryptographic signature validation.
"""

import base64
import hashlib
import hmac
import json
import unittest
from unittest.mock import patch

from api.security import create_featurebase_jwt


def _decode_jwt_segment(seg: str) -> dict:
    padding = len(seg) % 4
    if padding:
        seg += "=" * (4 - padding)
    return json.loads(base64.urlsafe_b64decode(seg.encode("utf-8")).decode("utf-8"))


class TestFeaturebaseJWT(unittest.TestCase):
    def test_returns_none_when_no_secret(self):
        with patch("api.security.get_settings") as mock_settings:
            mock_settings.return_value.FEATUREBASE_JWT_SECRET = None
            token = create_featurebase_jwt(
                user_id="user_123",
                email="test@example.com",
                name="Test User",
            )
            self.assertIsNone(token)

    def test_returns_none_when_empty_secret(self):
        with patch("api.security.get_settings") as mock_settings:
            mock_settings.return_value.FEATUREBASE_JWT_SECRET = "   "
            token = create_featurebase_jwt(
                user_id="user_123",
                email="test@example.com",
            )
            self.assertIsNone(token)

    def test_creates_valid_hs256_token(self):
        secret = "test_featurebase_secret_key_12345"
        with patch("api.security.get_settings") as mock_settings:
            mock_settings.return_value.FEATUREBASE_JWT_SECRET = secret
            token = create_featurebase_jwt(
                user_id="usr_abc",
                email="Jan.Kowalski@Domain.PL ",
                name="Jan Kowalski",
                custom_fields={"tier": "PRO", "company": "DamData Sp. z o.o."},
            )
            self.assertIsNotNone(token)
            parts = token.split(".")
            self.assertEqual(len(parts), 3)

            # 1. Header verification
            header = _decode_jwt_segment(parts[0])
            self.assertEqual(header, {"alg": "HS256", "typ": "JWT"})

            # 2. Payload verification
            payload = _decode_jwt_segment(parts[1])
            self.assertEqual(payload["id"], "usr_abc")
            self.assertEqual(payload["email"], "jan.kowalski@domain.pl")
            self.assertEqual(payload["name"], "Jan Kowalski")
            self.assertEqual(payload["tier"], "PRO")
            self.assertEqual(payload["company"], "DamData Sp. z o.o.")

            # 3. Cryptographic signature verification
            message = f"{parts[0]}.{parts[1]}".encode()
            expected_sig = hmac.new(secret.encode("utf-8"), message, hashlib.sha256).digest()
            expected_sig_b64 = base64.urlsafe_b64encode(expected_sig).decode("utf-8").rstrip("=")
            self.assertEqual(parts[2], expected_sig_b64)


if __name__ == "__main__":
    unittest.main()
