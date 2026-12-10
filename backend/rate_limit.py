"""In-memory sliding-window rate limiting and failed-login brute-force protection."""
import os
import threading
import time
from collections import deque
from typing import Optional

from fastapi import HTTPException, Request

from security import decode_access_token

# rule_name -> (default_limit, default_window_seconds, env_var, message_template)
DEFAULT_RULES: dict[str, tuple[int, int, str, str]] = {
    "auth_register": (30, 300, "PLAYMATE_LIMIT_REGISTER", "注册请求过于频繁，请在 {wait} 秒后重试"),
    "auth_login": (40, 60, "PLAYMATE_LIMIT_LOGIN", "登录请求过于频繁，请在 {wait} 秒后重试"),
    "password_change": (10, 300, "PLAYMATE_LIMIT_PASSWORD", "修改密码过于频繁，请在 {wait} 秒后重试"),
    "steam_sync": (20, 60, "PLAYMATE_LIMIT_STEAM", "Steam 同步请求过于频繁，请在 {wait} 秒后重试"),
    "ai_chat": (20, 60, "PLAYMATE_LIMIT_AI", "AI 顾问请求过于频繁，请在 {wait} 秒后重试"),
    "room_write": (80, 60, "PLAYMATE_LIMIT_ROOM", "房间操作或发言过于频繁，请在 {wait} 秒后重试"),
    "community_write": (60, 60, "PLAYMATE_LIMIT_COMMUNITY", "社区操作过于频繁，请在 {wait} 秒后重试"),
    "social_write": (60, 60, "PLAYMATE_LIMIT_SOCIAL", "好友或聊天操作过于频繁，请在 {wait} 秒后重试"),
}


def is_rate_limit_enabled() -> bool:
    return os.environ.get("PLAYMATE_RATE_LIMIT_ENABLED", "1").strip().lower() not in (
        "0",
        "false",
        "no",
        "off",
    )


def _parse_rule(rule_name: str) -> tuple[int, int, str]:
    default_limit, default_window, env_name, msg_tpl = DEFAULT_RULES[rule_name]
    raw = os.environ.get(env_name, "").strip()
    if raw and "/" in raw:
        left, _, right = raw.partition("/")
        try:
            lim = max(1, int(left.strip()))
            win = max(1, int(right.strip()))
            return lim, win, msg_tpl
        except ValueError:
            pass
    return default_limit, default_window, msg_tpl


def extract_client_ip(request: Request) -> str:
    if os.environ.get("PLAYMATE_TRUST_PROXY", "").strip() == "1":
        xff = request.headers.get("x-forwarded-for", "").strip()
        if xff:
            first = xff.split(",")[0].strip()
            if first:
                return first
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def extract_actor_key(request: Request) -> str:
    auth = request.headers.get("authorization", "").strip()
    if auth.lower().startswith("bearer "):
        token = auth[7:].strip()
        if token:
            try:
                payload = decode_access_token(token)
                return f"user:{payload['sub']}"
            except ValueError:
                pass
    return f"ip:{extract_client_ip(request)}"


class SlidingWindowLimiter:
    """Thread-safe in-memory sliding-window rate limiter."""

    def __init__(self) -> None:
        self._buckets: dict[tuple[str, str], deque[float]] = {}
        self._lock = threading.Lock()

    def check(self, rule_name: str, key: str) -> None:
        if not is_rate_limit_enabled():
            return
        limit, window, msg_tpl = _parse_rule(rule_name)
        now = time.monotonic()
        cutoff = now - window
        bucket_key = (rule_name, key)
        with self._lock:
            q = self._buckets.get(bucket_key)
            if q is None:
                q = deque()
                self._buckets[bucket_key] = q
            while q and q[0] <= cutoff:
                q.popleft()
            if len(q) >= limit:
                wait_sec = max(1, int(window - (now - q[0])) + 1)
                raise HTTPException(
                    status_code=429,
                    detail=msg_tpl.format(wait=wait_sec),
                    headers={"Retry-After": str(wait_sec)},
                )
            q.append(now)

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()


class LoginBruteForceGuard:
    """Track consecutive failed login attempts per (ip, account) and enforce cooldown."""

    def __init__(self) -> None:
        self._failures: dict[tuple[str, str], tuple[int, float]] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _cfg() -> tuple[int, int]:
        try:
            max_fail = max(2, int(os.environ.get("PLAYMATE_LOGIN_MAX_FAILURES", "6")))
        except ValueError:
            max_fail = 6
        try:
            cooldown = max(5, int(os.environ.get("PLAYMATE_LOGIN_COOLDOWN_SEC", "60")))
        except ValueError:
            cooldown = 60
        return max_fail, cooldown

    def assert_allowed(self, ip: str, account: str) -> None:
        if not is_rate_limit_enabled():
            return
        key = (ip, account.strip().lower())
        now = time.monotonic()
        with self._lock:
            entry = self._failures.get(key)
            if not entry:
                return
            count, blocked_until = entry
            if blocked_until > now:
                wait_sec = max(1, int(blocked_until - now) + 1)
                raise HTTPException(
                    status_code=429,
                    detail=f"连续登录失败次数过多，请在 {wait_sec} 秒后重试",
                    headers={"Retry-After": str(wait_sec)},
                )
            if blocked_until > 0 and blocked_until <= now:
                self._failures.pop(key, None)

    def record_failure(self, ip: str, account: str) -> None:
        if not is_rate_limit_enabled():
            return
        max_fail, cooldown = self._cfg()
        key = (ip, account.strip().lower())
        now = time.monotonic()
        with self._lock:
            count, blocked_until = self._failures.get(key, (0, 0.0))
            if blocked_until > 0 and blocked_until <= now:
                count = 0
            count += 1
            next_block = now + cooldown if count >= max_fail else 0.0
            self._failures[key] = (count, next_block)

    def record_success(self, ip: str, account: str) -> None:
        key = (ip, account.strip().lower())
        with self._lock:
            self._failures.pop(key, None)

    def reset(self) -> None:
        with self._lock:
            self._failures.clear()


rate_limiter = SlidingWindowLimiter()
login_guard = LoginBruteForceGuard()


def require_rate_limit(rule_name: str, *, by_ip_only: bool = False):
    """Build a FastAPI dependency that enforces the named sliding-window limit."""

    def _dep(request: Request) -> None:
        key = f"ip:{extract_client_ip(request)}" if by_ip_only else extract_actor_key(request)
        rate_limiter.check(rule_name, key)

    return _dep


def reset_all_limiters() -> None:
    rate_limiter.reset()
    login_guard.reset()
