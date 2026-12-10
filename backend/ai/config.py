"""Load LLM provider configuration from environment variables or local .env files."""
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

BACKEND_DIR = Path(__file__).resolve().parents[1]
PROJECT_ROOT = BACKEND_DIR.parent
WORKSPACE_ENV = PROJECT_ROOT.parent / ".env"


@dataclass(frozen=True)
class LlmConfig:
    api_key: str
    base_url: str
    model: str
    provider: str
    timeout_seconds: float = 45.0
    max_tokens: int = 1200
    daily_user_limit: int = 50
    daily_global_limit: int = 500
    allow_guest_llm: bool = False

    @property
    def is_configured(self) -> bool:
        if self.api_key:
            return True
        lowered = self.base_url.lower()
        return ("127.0.0.1" in lowered or "localhost" in lowered) and bool(self.model)


def _read_env_files() -> dict[str, str]:
    values: dict[str, str] = {}
    candidates = [PROJECT_ROOT / ".env", WORKSPACE_ENV]
    configured_steam_env = os.environ.get("PLAYMATE_STEAM_ENV_FILE", "").strip()
    if configured_steam_env:
        candidates.append(Path(configured_steam_env))
    configured_llm_env = os.environ.get("PLAYMATE_LLM_ENV_FILE", "").strip()
    if configured_llm_env:
        candidates.append(Path(configured_llm_env))

    seen: set[Path] = set()
    for path in candidates:
        try:
            resolved = path.resolve()
        except OSError:
            resolved = path
        if resolved in seen or not path.is_file():
            continue
        seen.add(resolved)
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or "=" not in stripped:
                continue
            name, _, val = stripped.partition("=")
            name = name.strip()
            val = val.strip().strip("\"'")
            if name and val and name not in values:
                values[name] = val
    return values


def get_llm_config() -> LlmConfig:
    file_env = _read_env_files()

    def pick(*keys: str) -> str:
        for k in keys:
            v = os.environ.get(k, "").strip()
            if v:
                return v
        for k in keys:
            v = file_env.get(k, "").strip()
            if v:
                return v
        return ""

    explicit_key = pick("LLM_API_KEY")
    deepseek_key = pick("DEEPSEEK_API_KEY")
    dashscope_key = pick("DASHSCOPE_API_KEY")
    openai_key = pick("OPENAI_API_KEY")

    api_key = explicit_key or deepseek_key or dashscope_key or openai_key
    base_url = pick("LLM_BASE_URL", "OPENAI_BASE_URL")
    model = pick("LLM_MODEL", "OPENAI_MODEL")

    if deepseek_key and not explicit_key and not base_url:
        base_url = "https://api.deepseek.com/v1"
        provider = "deepseek"
        model = model or "deepseek-chat"
    elif dashscope_key and not explicit_key and not base_url:
        base_url = "https://dashscope.aliyuncs.com/compatible-mode/v1"
        provider = "qwen"
        model = model or "qwen-plus"
    else:
        base_url = base_url or "https://api.openai.com/v1"
        if "deepseek" in base_url.lower():
            provider = "deepseek"
            model = model or "deepseek-chat"
        elif "dashscope" in base_url.lower():
            provider = "qwen"
            model = model or "qwen-plus"
        elif "127.0.0.1" in base_url or "localhost" in base_url.lower():
            provider = "local_openai"
            model = model or "qwen2.5:7b"
        else:
            provider = "openai_compatible"
            model = model or "gpt-4o-mini"

    timeout_raw = pick("LLM_TIMEOUT_SECONDS")
    try:
        timeout = max(5.0, float(timeout_raw)) if timeout_raw else 45.0
    except ValueError:
        timeout = 45.0

    def _int_opt(val: str, default: int, min_v: int, max_v: int) -> int:
        if not val:
            return default
        try:
            return max(min_v, min(max_v, int(val)))
        except ValueError:
            return default

    max_tokens = _int_opt(pick("LLM_MAX_TOKENS"), 1200, 128, 4096)
    daily_user_limit = _int_opt(pick("LLM_DAILY_USER_LIMIT"), 50, 0, 100_000)
    daily_global_limit = _int_opt(pick("LLM_DAILY_GLOBAL_LIMIT"), 500, 0, 1_000_000)
    allow_guest_llm = pick("LLM_ALLOW_GUEST").lower() in ("1", "true", "yes", "on")

    return LlmConfig(
        api_key=api_key,
        base_url=base_url.rstrip("/"),
        model=model,
        provider=provider,
        timeout_seconds=timeout,
        max_tokens=max_tokens,
        daily_user_limit=daily_user_limit,
        daily_global_limit=daily_global_limit,
        allow_guest_llm=allow_guest_llm,
    )
