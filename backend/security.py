"""Password hashing, HS256 JWT tokens, SteamID parsing, and auth dependencies."""
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SECRET_FILE = PROJECT_ROOT / "data" / ".jwt_secret"
DEFAULT_TTL_SECONDS = 7 * 24 * 3600

_BEARER = HTTPBearer(auto_error=False)
_EPHEMERAL_SECRET: Optional[str] = None
_STEAM_URL_RE = re.compile(
    r"^(?:https?://)?steamcommunity\.com/(id|profiles)/([a-zA-Z0-9_-]+)/?(?:[?#][^\s]*)?$",
    re.IGNORECASE,
)
_STEAM_ID64_RE = re.compile(r"^[0-9]{17}$")
_USERNAME_RE = re.compile(r"^[a-zA-Z0-9_.-]{3,32}$")


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


def _jwt_secret() -> bytes:
    global _EPHEMERAL_SECRET
    env_secret = (os.environ.get("PLAYMATE_JWT_SECRET") or os.environ.get("JWT_SECRET") or "").strip()
    if env_secret:
        return env_secret.encode("utf-8")
    if SECRET_FILE.is_file():
        saved = SECRET_FILE.read_text(encoding="utf-8").strip()
        if saved:
            return saved.encode("utf-8")
    try:
        SECRET_FILE.parent.mkdir(parents=True, exist_ok=True)
        generated = secrets.token_urlsafe(48)
        SECRET_FILE.write_text(generated, encoding="utf-8")
        return generated.encode("utf-8")
    except OSError:
        if _EPHEMERAL_SECRET is None:
            _EPHEMERAL_SECRET = secrets.token_urlsafe(48)
        return _EPHEMERAL_SECRET.encode("utf-8")


def hash_password(password: str) -> str:
    n, r, p = 16384, 8, 1
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=32)
    return f"scrypt${n}${r}${p}${_b64url_encode(salt)}${_b64url_encode(digest)}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        scheme, n_str, r_str, p_str, salt_b64, digest_b64 = stored_hash.split("$")
        if scheme != "scrypt":
            return False
        salt = _b64url_decode(salt_b64)
        expected = _b64url_decode(digest_b64)
        actual = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=int(n_str),
            r=int(r_str),
            p=int(p_str),
            dklen=len(expected),
        )
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


def create_access_token(user_id: int, username: str, ttl_seconds: int = DEFAULT_TTL_SECONDS) -> str:
    now = int(time.time())
    header = _b64url_encode(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode("utf-8"))
    payload = _b64url_encode(
        json.dumps(
            {"sub": str(user_id), "username": username, "iat": now, "exp": now + ttl_seconds},
            separators=(",", ":"),
        ).encode("utf-8")
    )
    signing_input = f"{header}.{payload}".encode("ascii")
    sig = hmac.new(_jwt_secret(), signing_input, hashlib.sha256).digest()
    return f"{header}.{payload}.{_b64url_encode(sig)}"


def decode_access_token(token: str) -> dict:
    parts = token.split(".")
    if len(parts) != 3:
        raise ValueError("Invalid token format")
    header_b64, payload_b64, sig_b64 = parts
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    expected_sig = hmac.new(_jwt_secret(), signing_input, hashlib.sha256).digest()
    try:
        actual_sig = _b64url_decode(sig_b64)
    except Exception as exc:
        raise ValueError("Invalid token signature encoding") from exc
    if not hmac.compare_digest(actual_sig, expected_sig):
        raise ValueError("Invalid token signature")
    try:
        header = json.loads(_b64url_decode(header_b64).decode("utf-8"))
        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
    except Exception as exc:
        raise ValueError("Invalid token payload") from exc
    if header.get("alg") != "HS256":
        raise ValueError("Unsupported token algorithm")
    exp = payload.get("exp")
    if not isinstance(exp, int) or exp < int(time.time()):
        raise ValueError("Token expired")
    if not payload.get("sub"):
        raise ValueError("Missing token subject")
    return payload


def parse_steam_account_input(raw: str) -> tuple[str, str]:
    """Classify an account input into steam_id, vanity_url, invalid_steam_url, or username."""
    value = raw.strip()
    if _STEAM_ID64_RE.fullmatch(value):
        return "steam_id", value
    match = _STEAM_URL_RE.fullmatch(value)
    if match:
        kind, ident = match.group(1).lower(), match.group(2)
        if kind == "profiles":
            if _STEAM_ID64_RE.fullmatch(ident):
                return "steam_id", ident
            return "invalid_steam_url", value
        return "vanity_url", value
    if "steamcommunity.com" in value.lower():
        return "invalid_steam_url", value
    return "username", value


def validate_username(username: str) -> bool:
    return bool(_USERNAME_RE.fullmatch(username))


def active_ban_until(user: dict) -> Optional[str]:
    moderation = user.get("moderation") or {}
    raw = moderation.get("banned_until") or user.get("banned_until")
    if not raw:
        return None
    try:
        expires = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=timezone.utc)
        if expires > datetime.now(timezone.utc):
            return str(raw)
    except (TypeError, ValueError):
        return None
    return None


def ensure_not_banned(user: dict) -> None:
    until = active_ban_until(user)
    if until:
        raise HTTPException(status_code=403, detail=f"账号已被封禁至 {until}，如有疑问请联系管理员")


def _load_user_from_credentials(credentials: Optional[HTTPAuthorizationCredentials]):
    if credentials is None:
        return None
    if credentials.scheme.lower() != "bearer" or not credentials.credentials:
        raise HTTPException(status_code=401, detail="无效的认证凭据格式")
    try:
        payload = decode_access_token(credentials.credentials)
        user_id = int(payload["sub"])
    except (ValueError, TypeError):
        raise HTTPException(status_code=401, detail="登录状态已过期或无效，请重新登录") from None

    from db import get_conn
    from models import get_user_by_id

    with get_conn() as conn:
        user = get_user_by_id(conn, user_id, include_moderation=True)
    if not user:
        raise HTTPException(status_code=401, detail="账号不存在或已被移除")
    ensure_not_banned(user)
    return user


def get_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(_BEARER),
) -> dict:
    user = _load_user_from_credentials(credentials)
    if user is None:
        raise HTTPException(status_code=401, detail="请先登录后再执行此操作")
    return user


def get_optional_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(_BEARER),
) -> Optional[dict]:
    return _load_user_from_credentials(credentials)
