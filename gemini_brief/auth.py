"""Env-var single-user authentication with HMAC-signed HttpOnly session cookies."""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import time
from typing import TYPE_CHECKING

from fastapi import Request

from gemini_brief.config import EnvConfig

if TYPE_CHECKING:
    from gemini_brief.db import Database

SESSION_COOKIE_NAME = "gemini_brief_session"
SESSION_TTL_SECONDS = 60 * 60 * 24 * 30  # 30 days
_DB_SECRET_KEY = "_auth_session_secret"


class AuthManager:
    """Validates credentials against env vars and signs/verifies session cookies."""

    def __init__(self, env: EnvConfig, db: "Database") -> None:
        self.env = env
        self.db = db
        self._signing_key: bytes | None = None

    @property
    def enabled(self) -> bool:
        return self.env.auth_enabled

    @property
    def username(self) -> str:
        return self.env.effective_auth_username

    def _get_signing_key(self) -> bytes:
        if self._signing_key is not None:
            return self._signing_key

        base_secret = self.env.auth_secret
        if not base_secret:
            base_secret = self.db.get_or_create_internal_value(
                _DB_SECRET_KEY, lambda: secrets.token_hex(32)
            )

        # Bind signing key to configured credentials so changing AUTH_USERNAME or
        # AUTH_PASSWORD immediately invalidates all existing session cookies.
        material = f"{base_secret}:{self.username}:{self.env.auth_password}".encode("utf-8")
        self._signing_key = hashlib.sha256(material).digest()
        return self._signing_key

    def verify_credentials(self, username: str, password: str) -> bool:
        if not self.enabled:
            return True
        user_ok = hmac.compare_digest(username.strip(), self.username)
        pass_ok = hmac.compare_digest(password, self.env.auth_password)
        return user_ok and pass_ok

    def create_session_token(self, now: int | None = None) -> str:
        issued_at = int(time.time()) if now is None else now
        expires_at = issued_at + SESSION_TTL_SECONDS
        user_b64 = base64.urlsafe_b64encode(self.username.encode("utf-8")).decode("ascii")
        payload = f"{user_b64}.{expires_at}"
        sig = hmac.new(self._get_signing_key(), payload.encode("ascii"), hashlib.sha256).hexdigest()
        return f"{payload}.{sig}"

    def verify_session_token(self, token: str | None, now: int | None = None) -> str | None:
        if not self.enabled:
            return None
        if not token:
            return None

        parts = token.split(".")
        if len(parts) != 3:
            return None
        user_b64, exp_str, provided_sig = parts
        payload = f"{user_b64}.{exp_str}"

        expected_sig = hmac.new(
            self._get_signing_key(), payload.encode("ascii"), hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(provided_sig, expected_sig):
            return None

        try:
            expires_at = int(exp_str)
            decoded_user = base64.urlsafe_b64decode(user_b64.encode("ascii")).decode("utf-8")
        except Exception:
            return None

        current = int(time.time()) if now is None else now
        if current > expires_at:
            return None
        if not hmac.compare_digest(decoded_user, self.username):
            return None
        return decoded_user

    def is_request_authenticated(self, request: Request) -> bool:
        if not self.enabled:
            return True
        token = request.cookies.get(SESSION_COOKIE_NAME)
        return self.verify_session_token(token) is not None

    @staticmethod
    def should_use_secure_cookie(request: Request) -> bool:
        forwarded_proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
        if forwarded_proto:
            return forwarded_proto == "https"
        return request.url.scheme == "https"
