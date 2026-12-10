"""Read visible libraries using the server's Steam Web API key."""
import json
import os
import re
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import urlopen


class SteamLibraryError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def _api_key():
    if key := os.environ.get("STEAM_API_KEY", "").strip():
        return key
    project = Path(__file__).resolve().parents[1]
    configured = os.environ.get("PLAYMATE_STEAM_ENV_FILE")
    paths = [project / ".env"]
    if configured:
        paths.append(Path(configured))
    for path in paths:
        if path.is_file():
            for line in path.read_text(encoding="utf-8-sig").splitlines():
                name, _, value = line.partition("=")
                if name.strip() == "STEAM_API_KEY" and value.strip():
                    return value.strip().strip("\"'")
    raise SteamLibraryError(503, "网站尚未配置 Steam Web API 密钥，请联系网站管理员。")


def _request(method, key, **params):
    url = f"https://api.steampowered.com/{method}/v1/?" + urlencode(dict(params, key=key))
    try:
        with urlopen(url, timeout=12) as stream:
            payload = json.load(stream)
        response = payload.get("response") if isinstance(payload, dict) else None
        if isinstance(response, dict):
            return response
    except HTTPError as exc:
        if exc.code in (401, 403):
            raise SteamLibraryError(503, "Steam 拒绝了网站的接口凭据，请联系网站管理员。") from None
        if exc.code == 429:
            raise SteamLibraryError(429, "Steam 查询频率已达上限，请稍后再试。") from None
    except (OSError, URLError, ValueError):
        pass
    raise SteamLibraryError(502, "暂时无法读取 Steam 接口，请稍后再试。")


def read_library(account):
    account = account.strip()
    profile = re.fullmatch(
        r"(?:https?://)?steamcommunity\.com/(id|profiles)/([a-zA-Z0-9_-]+)/?(?:[?#][^\s]*)?",
        account, re.IGNORECASE)
    if profile and profile[1].lower() == "id":
        key = _api_key()
        resolved = _request("ISteamUser/ResolveVanityURL", key, vanityurl=profile[2])
        if resolved.get("success") != 1:
            raise SteamLibraryError(404, "找不到这个 Steam 个人主页，请检查链接。")
        steam_id = str(resolved.get("steamid", ""))
    else:
        steam_id = profile[2] if profile else account
        key = None
    if not re.fullmatch(r"[0-9]{17}", steam_id):
        raise SteamLibraryError(400, "请输入 17 位 SteamID64 或 Steam 社区个人主页链接。")
    response = _request("IPlayerService/GetOwnedGames", key or _api_key(),
                        steamid=steam_id, include_played_free_games=1)
    if "game_count" not in response:
        raise SteamLibraryError(404, "未能读取游戏库。请核对账号，并在 Steam 隐私设置中公开个人资料和游戏详情。")
    if response["game_count"] == 0:
        raise SteamLibraryError(422, "Steam 返回的游戏库为空，暂时无法生成历史推荐。")
    games = response.get("games")
    if not isinstance(games, list) or not games:
        raise SteamLibraryError(502, "Steam 返回的游戏列表不完整，请稍后再试。")
    try:
        library = {str(int(g["appid"])): max(0, int(g.get("playtime_forever") or 0)) for g in games}
    except (TypeError, ValueError, KeyError, AttributeError):
        raise SteamLibraryError(502, "Steam 返回的游戏记录无法读取，请稍后再试。") from None
    return steam_id, library
