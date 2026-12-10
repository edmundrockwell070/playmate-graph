"""OpenAI-compatible Tool-Calling agent with deterministic local RAG fallback."""
import json
import re
from typing import Iterator, Optional

import httpx

from ai.config import LlmConfig, get_llm_config
from ai.tools import ASPECT_LABELS, TOOL_SCHEMAS, ToolExecutor
from models import consume_llm_daily_quota
from rag.retriever import RagIndexUnavailable, RagRetriever
from search_terms import LOCALIZED_NAMES, normalize_text

MAX_TOOL_ROUNDS = 4

_DOLLAR_RE = re.compile(r"(?:\$|usd\s*|美元\s*)(\d+(?:\.\d+)?)|(\d+(?:\.\d+)?)\s*(?:美元|刀|usd)", re.IGNORECASE)
_RMB_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:元|块|rmb|cny)", re.IGNORECASE)

_PROMPT_TAG_RULES: list[tuple[tuple[str, ...], tuple[str, ...]]] = [
    (("合作", "联机", "coop", "co-op"), ("Co-op", "Online Co-Op")),
    (("生存", "求生", "survival"), ("Survival", "Open World Survival Craft")),
    (("建造", "盖房", "基地", "建筑", "craft"), ("Building", "Base Building", "Crafting")),
    (("沙盒", "sandbox"), ("Sandbox",)),
    (("种田", "农场", "牧场", "耕种", "farm"), ("Farming", "Relaxing")),
    (("轻松", "休闲", "治愈", "养老", "解压"), ("Relaxing", "Casual")),
    (("恐怖", "惊悚", "吓人", "鬼"), ("Horror", "Psychological Horror")),
    (("肉鸽", "roguelike", "roguelite"), ("Roguelike", "Roguelite")),
    (("解谜", "解密", "益智", "puzzle"), ("Puzzle",)),
    (("射击", "枪战", "突突", "fps"), ("FPS", "Shooter")),
    (("策略", "战术", "烧脑", "strategy"), ("Strategy",)),
    (("角色扮演", "rpg"), ("RPG",)),
    (("搞笑", "欢乐", "派对", "友尽", "party"), ("Comedy", "Party")),
    (("竞速", "赛车", "开车"), ("Racing",)),
    (("体育", "运动", "球类"), ("Sports",)),
]
_NEG_PREFIX_RE = re.compile(r"(?:不要|别|不想玩|别选|排除|拒绝|别太)\s*([\u4e00-\u9fffa-z0-9]{1,8})", re.IGNORECASE)


def build_system_prompt(user_context: Optional[dict] = None) -> str:
    ctx = user_context or {}
    lines = [
        "你是「玩伴图谱 PlayMate Graph」的 AI 选游与评论避坑顾问。",
        "你的职责是结合 Steam 游戏知识图谱、目录价格和中文评论分析证据，帮用户选游戏、对比口碑或准备组队房间。",
        "",
        "必须遵守的事实约束：",
        "1. 任何游戏价格、联机支持、好评率、六方面情感数据都必须以工具返回结果为准，禁止编造。",
        "2. 引用玩家评论原话时，必须使用工具返回的 evidence 原文并附带编号 [#recommendationid]。",
        "3. 如果工具返回 has_deep_review 为 false，必须明确告知「该游戏暂未纳入 500 款深度中文评论样本，可在评论分析页发起最多 300 条按需采集」，禁止虚构方面评价。",
        "4. 如果用户表达想找人组队或建房一起玩，可调用 propose_team_or_room_draft 生成房间草稿。",
        "5. 回答简洁有条理，用中文回复，优先给出明确结论、风险提示与可核查依据。",
    ]
    if ctx.get("nickname") or ctx.get("username"):
        prefs = ctx.get("preferences") or {}
        lines.append("")
        lines.append("当前登录用户画像：")
        lines.append(f"- 昵称：{ctx.get('nickname') or ctx.get('username')}")
        if prefs.get("budget_usd") is not None:
            lines.append(f"- 个人预算上限：${prefs['budget_usd']:.2f} USD")
        if prefs.get("liked_tags"):
            lines.append(f"- 偏好标签：{', '.join(prefs['liked_tags'][:8])}")
        if prefs.get("avoid_aspects"):
            names = [ASPECT_LABELS.get(a, a) for a in prefs["avoid_aspects"]]
            lines.append(f"- 重点避坑方面：{', '.join(names)}")
        if ctx.get("owned_appids"):
            lines.append(f"- 已拥有游戏数：{len(ctx['owned_appids'])}（工具已自动标记 owned_by_user）")
        if ctx.get("ignored_appids"):
            lines.append(f"- 已屏蔽不感兴趣游戏数：{len(ctx['ignored_appids'])}（推荐时已自动排除）")
    return "\n".join(lines)


def _call_chat_completion(
    cfg: LlmConfig,
    messages: list[dict],
    *,
    tools: Optional[list[dict]] = None,
    stream: bool = False,
):
    headers = {"Content-Type": "application/json"}
    if cfg.api_key:
        headers["Authorization"] = f"Bearer {cfg.api_key}"
    payload: dict = {
        "model": cfg.model,
        "messages": messages,
        "temperature": 0.3,
        "max_tokens": cfg.max_tokens,
        "stream": stream,
    }
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"

    url = f"{cfg.base_url}/chat/completions"
    if not stream:
        with httpx.Client(timeout=cfg.timeout_seconds) as client:
            resp = client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            return resp.json()

    def _iter_stream():
        with httpx.Client(timeout=cfg.timeout_seconds) as client:
            with client.stream("POST", url, headers=headers, json=payload) as resp:
                resp.raise_for_status()
                for raw_line in resp.iter_lines():
                    if not raw_line:
                        continue
                    line = raw_line.strip()
                    if not line.startswith("data:"):
                        continue
                    data_part = line[5:].strip()
                    if data_part == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data_part)
                    except ValueError:
                        continue
                    choices = chunk.get("choices") or []
                    if not choices:
                        continue
                    delta = choices[0].get("delta") or {}
                    text = delta.get("content")
                    if text:
                        yield text

    return _iter_stream()


# ------------------------------------------------------------------
# Deterministic Local Fallback (works with zero external LLM key)
# ------------------------------------------------------------------
def _extract_budget_usd(question: str, user_context: Optional[dict]) -> Optional[float]:
    m = _DOLLAR_RE.search(question)
    if m:
        val = m.group(1) or m.group(2)
        return float(val)
    m_rmb = _RMB_RE.search(question)
    if m_rmb:
        return round(float(m_rmb.group(1)) / 7.2, 2)
    prefs = (user_context or {}).get("preferences") or {}
    return prefs.get("budget_usd")


def _detect_aspect(question: str) -> Optional[str]:
    checks = [
        ("performance", ("优化", "卡顿", "掉帧", "闪退", "崩溃", "帧率", "配置", "核显", "bug")),
        ("online", ("联机", "服务器", "外挂", "作弊", "延迟", "掉线", "匹配", "网络", "ping")),
        ("story", ("剧情", "故事", "叙事", "文案", "结局")),
        ("visual", ("画面", "画风", "美术", "风景", "建模")),
        ("value", ("价格", "性价比", "氪金", "内购", "付费", "值不值", "打折", "贵")),
        ("gameplay", ("玩法", "手感", "操作", "战斗", "耐玩", "肝", "难度", "独狼", "单人")),
    ]
    lowered = question.lower()
    for aspect, keywords in checks:
        if any(kw in lowered for kw in keywords):
            return aspect
    return None


def _find_mentioned_games(question: str, executor: ToolExecutor, limit: int = 3) -> list[dict]:
    norm_q = normalize_text(question).replace(" ", "")
    if not norm_q:
        return []
    matches: list[tuple[int, int, str]] = []
    for appid, g in executor.svc.games.items():
        candidates = [g["name"], *LOCALIZED_NAMES.get(appid, ())]
        best_len = 0
        for title in candidates:
            compact = normalize_text(title).replace(" ", "")
            if len(compact) >= 2 and compact in norm_q:
                best_len = max(best_len, len(compact))
        if best_len > 0:
            matches.append((best_len, g.get("review_total") or 0, appid))
    matches.sort(key=lambda x: (-x[0], -x[1]))

    picked = []
    seen = set()
    for _, _, aid in matches:
        if aid not in seen:
            seen.add(aid)
            picked.append(executor.svc.games[aid])
            if len(picked) >= limit:
                break
    return picked


def _format_price(card: dict) -> str:
    if card.get("is_free"):
        return "免费"
    p = card.get("price_usd")
    return f"${p:.2f} USD" if p is not None else "价格未知"


def run_local_fallback(question: str, executor: ToolExecutor, reason_note: str = "") -> str:
    budget = _extract_budget_usd(question, executor.user_context)
    only_coop = any(k in question for k in ("联机", "合作", "一起玩", "双人", "三人", "四人", "组队", "开黑", "搭子"))
    want_room = any(k in question for k in ("建房", "组队", "开黑", "找搭子", "拉人"))
    want_similar = any(k in question for k in ("类似", "像", "差不多", "替代"))
    aspect = _detect_aspect(question)
    mentioned = _find_mentioned_games(question, executor, limit=3)

    lines: list[str] = []
    if reason_note:
        lines.append(f"> 说明：{reason_note}")
        lines.append("")

    if len(mentioned) >= 2:
        comp = executor.execute("compare_games_reviews", {"games": [g["appid"] for g in mentioned], "concern": question})
        lines.append("### 游戏口碑与规格对比")
        for entry in comp.get("games", []):
            g = entry.get("game") or {}
            title = f"{g.get('name')}" + (f"（{g['zh_name']}）" if g.get("zh_name") else "")
            coop_txt = "支持联机" if (g.get("coop") or g.get("multiplayer")) else "单机为主"
            rate_txt = f"{round(g['positive_rate'] * 100)}%" if isinstance(g.get("positive_rate"), (int, float)) else "未知"
            lines.append(f"- **{title}**：{_format_price(g)} · {coop_txt} · 目录好评率 {rate_txt}")
            if entry.get("has_deep_review"):
                axes = entry.get("absa_axes") or []
                if axes:
                    axis_bits = [
                        f"{ax['name']} 正向{round(ax['positive_share'] * 100)}%({ax['positive']}/{ax['positive']+ax['negative']})"
                        for ax in axes
                        if ax.get("positive_share") is not None
                    ]
                    if axis_bits:
                        lines.append(f"  - 六方面概览：{'；'.join(axis_bits[:4])}")
                for ev in (entry.get("evidence") or [])[:2]:
                    pol = "正向" if ev["polarity"] == "positive" else "负向"
                    lines.append(f"  - [{pol}·{ev['aspect_name']}] “{ev['evidence']}” `[#{ev['recommendationid']}]`")
            else:
                lines.append("  - 暂未纳入 500 款深度中文评论样本，可在详情/评价页发起最多 300 条按需采集。")

    elif len(mentioned) == 1 and want_similar:
        seed = mentioned[0]
        rec = executor.execute(
            "recommend_similar_games",
            {"game_query": seed["appid"], "topk": 5, "only_coop": only_coop, "max_price_usd": budget},
        )
        lines.append(f"### 与《{seed['name']}》相似的游戏推荐")
        for item in rec.get("items", []):
            lines.append(
                f"- **{item['name']}**（{_format_price(item)}）：{item['reason']}（匹配分 {item['score']}）"
            )
            if item.get("has_deep_review"):
                ev_res = executor.execute(
                    "get_game_review_evidence",
                    {"game_query": item["appid"], "concern": question, "aspect": aspect, "topk": 2},
                )
                for ev in (ev_res.get("evidence") or [])[:1]:
                    lines.append(f"  - 玩家反馈：“{ev['evidence']}” `[#{ev['recommendationid']}]`")

    elif len(mentioned) == 1:
        target = mentioned[0]
        ev_res = executor.execute(
            "get_game_review_evidence",
            {"game_query": target["appid"], "concern": question, "aspect": aspect, "topk": 5},
        )
        g = ev_res.get("game") or target
        lines.append(f"### 《{g['name']}》评价与证据分析")
        lines.append(f"- **基础信息**：{_format_price(g)} · {'支持联机' if (g.get('coop') or g.get('multiplayer')) else '单机为主'}")
        if ev_res.get("has_deep_review"):
            axes = ev_res.get("absa_axes") or []
            if axes:
                lines.append("- **方面情感统计**：" + "；".join(
                    f"{ax['name']} 正{ax['positive']}/负{ax['negative']}"
                    + (f"({round(ax['positive_share']*100)}%)" if ax.get("positive_share") is not None else "")
                    for ax in axes
                ))
            evs = ev_res.get("evidence") or []
            if evs:
                lines.append("- **相关玩家原话**：")
                for ev in evs:
                    pol = "正向" if ev["polarity"] == "positive" else "负向"
                    lines.append(f"  - [{pol}·{ev['aspect_name']}] “{ev['evidence']}” `[#{ev['recommendationid']}]`")
            else:
                lines.append("- 当前筛选条件下未检索到匹配的原话片段，可换个关键词重试。")
        else:
            lines.append(f"- {ev_res.get('message')}")

    else:
        search_res = executor.execute(
            "search_games",
            {"query": question, "max_price_usd": budget, "only_coop": only_coop, "limit": 5},
        )
        items = search_res.get("items", [])
        if not items:
            lines.append("当前筛选条件下暂未找到完全匹配的游戏，建议放宽预算或更换玩法关键词再试。")
        else:
            lines.append("### 为你检索到的候选游戏")
            for item in items:
                title = f"{item['name']}" + (f"（{item['zh_name']}）" if item.get("zh_name") else "")
                lines.append(
                    f"- **{title}**：{_format_price(item)} · {'支持联机' if (item.get('coop') or item.get('multiplayer')) else '单机为主'} · 标签：{', '.join(item.get('tags', [])[:4])}"
                )
                if item.get("has_deep_review"):
                    ev_res = executor.execute(
                        "get_game_review_evidence",
                        {"game_query": item["appid"], "concern": question, "aspect": aspect, "topk": 2},
                    )
                    for ev in (ev_res.get("evidence") or [])[:1]:
                        lines.append(f"  - 评论依据：“{ev['evidence']}” `[#{ev['recommendationid']}]`")

    if want_room:
        candidate_ids = list(executor.cited_games.keys())[:3]
        executor.execute(
            "propose_team_or_room_draft",
            {
                "title": "AI 推荐联机开黑房",
                "max_members": 3,
                "budget_usd": budget,
                "candidate_appids": candidate_ids,
            },
        )
        lines.append("")
        lines.append("已为你生成组队房间草稿，可直接点击下方按钮创建房间。")

    return "\n".join(lines)


def resolve_llm_execution_mode(
    conn,
    cfg: LlmConfig,
    requested_mode: str,
    user_id: Optional[int],
) -> tuple[str, str]:
    """Decide whether to call external LLM or downgrade gracefully to local RAG mode."""
    if requested_mode == "local" or not cfg.is_configured:
        return requested_mode, ""
    if user_id is None and not cfg.allow_guest_llm:
        return (
            "local",
            "游客暂不消耗外部大模型额度，已为你使用本地 RAG 检索与规则助手模式；登录后即可体验大模型。",
        )
    allowed, reason = consume_llm_daily_quota(
        conn,
        user_id,
        user_limit=cfg.daily_user_limit,
        global_limit=cfg.daily_global_limit,
    )
    if not allowed:
        return "local", reason or "今日大模型调用额度已达上限，已自动切换为本地 RAG 兜底模式。"
    return "auto", ""


def run_assistant_turn(
    question: str,
    history: list[dict],
    user_context: Optional[dict] = None,
    *,
    mode: str = "auto",
    stream: bool = False,
    fallback_reason: str = "",
):
    """Run one turn and return either a result dict (stream=False) or an event generator (stream=True)."""
    cfg = get_llm_config()
    executor = ToolExecutor(user_context=user_context)

    use_llm = (mode != "local") and cfg.is_configured

    if not stream:
        if not use_llm:
            note = fallback_reason or (
                "当前未配置外部大模型 API Key，已使用本地 RAG 检索与规则助手模式作答。" if mode != "local" else ""
            )
            answer = run_local_fallback(question, executor, reason_note=note)
            return {
                "mode": "local_fallback",
                "model": "playmate-rag-local",
                "answer": answer,
                "quota_notice": fallback_reason or None,
                "cited_games": list(executor.cited_games.values()),
                "cited_reviews": list(executor.cited_reviews.values()),
                "room_draft": executor.room_draft,
                "tool_traces": executor.tool_traces,
            }
        try:
            answer = _run_llm_loop(cfg, question, history, executor, user_context)
            return {
                "mode": "llm",
                "model": cfg.model,
                "answer": answer,
                "quota_notice": None,
                "cited_games": list(executor.cited_games.values()),
                "cited_reviews": list(executor.cited_reviews.values()),
                "room_draft": executor.room_draft,
                "tool_traces": executor.tool_traces,
            }
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            answer = run_local_fallback(
                question,
                executor,
                reason_note=f"外部模型调用失败（{exc.__class__.__name__}），已自动降级为本地 RAG 助手。",
            )
            return {
                "mode": "local_fallback",
                "model": "playmate-rag-local",
                "answer": answer,
                "quota_notice": None,
                "cited_games": list(executor.cited_games.values()),
                "cited_reviews": list(executor.cited_reviews.values()),
                "room_draft": executor.room_draft,
                "tool_traces": executor.tool_traces,
            }

    def _stream_events() -> Iterator[tuple[str, dict]]:
        if not use_llm:
            note = fallback_reason or (
                "当前未配置外部大模型 API Key，已使用本地 RAG 检索与规则助手模式作答。" if mode != "local" else ""
            )
            yield ("meta", {"mode": "local_fallback", "model": "playmate-rag-local"})
            answer = run_local_fallback(question, executor, reason_note=note)
            for trace in executor.tool_traces:
                yield ("tool", trace)
            for i in range(0, len(answer), 48):
                yield ("delta", {"content": answer[i : i + 48]})
            yield (
                "final",
                {
                    "mode": "local_fallback",
                    "model": "playmate-rag-local",
                    "answer": answer,
                    "quota_notice": fallback_reason or None,
                    "cited_games": list(executor.cited_games.values()),
                    "cited_reviews": list(executor.cited_reviews.values()),
                    "room_draft": executor.room_draft,
                    "tool_traces": executor.tool_traces,
                },
            )
            return

        yield ("meta", {"mode": "llm", "model": cfg.model})
        try:
            messages = _build_llm_messages(question, history, user_context)
            final_answer = None
            for _ in range(MAX_TOOL_ROUNDS):
                resp = _call_chat_completion(cfg, messages, tools=TOOL_SCHEMAS, stream=False)
                choice = (resp.get("choices") or [{}])[0]
                msg = choice.get("message") or {}
                tool_calls = msg.get("tool_calls") or []
                if not tool_calls:
                    final_answer = msg.get("content") or ""
                    break
                messages.append(msg)
                for tc in tool_calls:
                    fn = tc.get("function") or {}
                    name = fn.get("name", "")
                    try:
                        args = json.loads(fn.get("arguments") or "{}")
                    except ValueError:
                        args = {}
                    result = executor.execute(name, args)
                    yield ("tool", {"name": name, "arguments": args, "ok": "error" not in result})
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc.get("id", name),
                            "content": json.dumps(result, ensure_ascii=False),
                        }
                    )

            if final_answer is not None:
                for i in range(0, len(final_answer), 48):
                    yield ("delta", {"content": final_answer[i : i + 48]})
            else:
                chunks = []
                for delta_text in _call_chat_completion(cfg, messages, tools=None, stream=True):
                    chunks.append(delta_text)
                    yield ("delta", {"content": delta_text})
                final_answer = "".join(chunks)

            yield (
                "final",
                {
                    "mode": "llm",
                    "model": cfg.model,
                    "answer": final_answer,
                    "cited_games": list(executor.cited_games.values()),
                    "cited_reviews": list(executor.cited_reviews.values()),
                    "room_draft": executor.room_draft,
                    "tool_traces": executor.tool_traces,
                },
            )
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            answer = run_local_fallback(
                question,
                executor,
                reason_note=f"外部模型调用失败（{exc.__class__.__name__}），已自动降级为本地 RAG 助手。",
            )
            for trace in executor.tool_traces:
                yield ("tool", trace)
            for i in range(0, len(answer), 48):
                yield ("delta", {"content": answer[i : i + 48]})
            yield (
                "final",
                {
                    "mode": "local_fallback",
                    "model": "playmate-rag-local",
                    "answer": answer,
                    "cited_games": list(executor.cited_games.values()),
                    "cited_reviews": list(executor.cited_reviews.values()),
                    "room_draft": executor.room_draft,
                    "tool_traces": executor.tool_traces,
                },
            )

    return _stream_events()


def _build_llm_messages(question: str, history: list[dict], user_context: Optional[dict]) -> list[dict]:
    messages = [{"role": "system", "content": build_system_prompt(user_context)}]
    for item in history[-8:]:
        role = item.get("role")
        content = item.get("content")
        if role in ("user", "assistant") and content:
            messages.append({"role": role, "content": content})
    messages.append({"role": "user", "content": question})
    return messages


def _run_llm_loop(
    cfg: LlmConfig,
    question: str,
    history: list[dict],
    executor: ToolExecutor,
    user_context: Optional[dict],
) -> str:
    messages = _build_llm_messages(question, history, user_context)
    for _ in range(MAX_TOOL_ROUNDS):
        resp = _call_chat_completion(cfg, messages, tools=TOOL_SCHEMAS, stream=False)
        choice = (resp.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        tool_calls = msg.get("tool_calls") or []
        if not tool_calls:
            return msg.get("content") or ""
        messages.append(msg)
        for tc in tool_calls:
            fn = tc.get("function") or {}
            name = fn.get("name", "")
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except ValueError:
                args = {}
            result = executor.execute(name, args)
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tc.get("id", name),
                    "content": json.dumps(result, ensure_ascii=False),
                }
            )
    resp = _call_chat_completion(cfg, messages, tools=None, stream=False)
    choice = (resp.get("choices") or [{}])[0]
    return (choice.get("message") or {}).get("content") or ""


# ------------------------------------------------------------------
# In-Room AI Group Advisor (Direction 1 x Direction 2 Fusion)
# ------------------------------------------------------------------
def extract_room_prompt_constraints(prompt: str) -> dict:
    text = (prompt or "").strip()
    lowered = text.lower()
    budget_usd = None
    m_dollar = _DOLLAR_RE.search(text)
    if m_dollar:
        budget_usd = float(m_dollar.group(1) or m_dollar.group(2))
    else:
        m_rmb = _RMB_RE.search(text)
        if m_rmb:
            budget_usd = round(float(m_rmb.group(1)) / 7.2, 2)
        elif any(k in text for k in ("免费", "白嫖", "0元")):
            budget_usd = 0.0

    excluded_tags: list[str] = []
    excluded_chunks: list[str] = []
    for neg_m in _NEG_PREFIX_RE.finditer(text):
        chunk = neg_m.group(1).lower()
        excluded_chunks.append(chunk)
        for kws, tags in _PROMPT_TAG_RULES:
            if any(kw in chunk for kw in kws):
                for t in tags:
                    if t not in excluded_tags:
                        excluded_tags.append(t)

    cleaned_for_positive = _NEG_PREFIX_RE.sub(" ", lowered)
    desired_tags: list[str] = []
    desired_groups: list[list[str]] = []
    for kws, tags in _PROMPT_TAG_RULES:
        if any(kw in cleaned_for_positive for kw in kws):
            group = [t for t in tags if t not in excluded_tags]
            if group:
                desired_groups.append(group)
            for t in group:
                if t not in desired_tags:
                    desired_tags.append(t)

    ownership = "any"
    if any(k in text for k in ("大家都有", "全员已有", "全员拥有", "都有的")):
        ownership = "all_owned"
    elif any(k in text for k in ("都没玩过", "没人有", "新游戏")):
        ownership = "none"

    return {
        "budget_usd": budget_usd,
        "desired_tags": desired_tags,
        "desired_groups": desired_groups,
        "excluded_tags": excluded_tags,
        "ownership": ownership,
    }


def select_room_candidates_for_prompt(
    svc,
    room: dict,
    members: list[dict],
    *,
    strategy: str = "average",
    explicit_max_price: Optional[float] = None,
    prompt: str = "",
    limit: int = 8,
) -> tuple[list[dict], dict]:
    """Select team candidates honoring both member libraries/tags and custom prompt constraints."""
    constraints = extract_room_prompt_constraints(prompt)
    effective_budget = (
        explicit_max_price
        if explicit_max_price is not None
        else (constraints["budget_usd"] if constraints["budget_usd"] is not None else room.get("budget_usd"))
    )
    desired_tags = constraints["desired_tags"]
    excluded_set = set(constraints["excluded_tags"])
    merged_tags = list(dict.fromkeys([*desired_tags, *(room.get("target_tags") or [])]))

    rec = svc.recommend_for_room_members(
        members,
        strategy=strategy,
        topk=40,
        ownership=constraints["ownership"],
        max_price_usd=effective_budget,
        target_tags=merged_tags,
    )
    by_appid: dict[str, dict] = {item["appid"]: dict(item, _prompt_hits=0, _rag_rank=999) for item in rec["items"]}

    # Supplement with RAG semantic search when user gave a custom prompt
    if prompt.strip():
        ignored_union = set().union(*(m.get("ignored_set") or () for m in members))
        try:
            rag_hits = RagRetriever().search_games(
                prompt,
                max_price=effective_budget,
                only_coop=True,
                topk=15,
            )
        except RagIndexUnavailable:
            rag_hits = []

        for rank_idx, rh in enumerate(rag_hits):
            aid = rh["appid"]
            if aid in ignored_union or aid not in svc.games:
                continue
            g = svc.games[aid]
            if not (g.get("coop") or g.get("multiplayer")):
                continue
            if aid in by_appid:
                by_appid[aid]["_rag_rank"] = min(by_appid[aid]["_rag_rank"], rank_idx)
            else:
                member_rows = []
                owner_count = 0
                for m in members:
                    owned = aid in (m.get("owned_map") or {})
                    if owned:
                        owner_count += 1
                    member_rows.append(
                        {
                            "user_id": m["user_id"],
                            "name": m["nickname"],
                            "score": None,
                            "shared_tags": [],
                            "owned": owned,
                        }
                    )
                if constraints["ownership"] == "all_owned" and owner_count != len(members):
                    continue
                if constraints["ownership"] == "none" and owner_count > 0:
                    continue
                by_appid[aid] = {
                    "appid": aid,
                    "name": g["name"],
                    "name_zh": g.get("name_zh"),
                    "score": 0.35,
                    "average_score": 0.35,
                    "min_score": 0.35,
                    "price_usd": g.get("price_usd"),
                    "is_free": g.get("is_free", 0),
                    "members": member_rows,
                    "tags": g["tags_list"][:8],
                    "coop": g.get("coop", 0),
                    "multiplayer": g.get("multiplayer", 0),
                    "positive_rate": g.get("positive_rate"),
                    "review_total": g.get("review_total"),
                    "owner_count": owner_count,
                    "matched_member_count": 0,
                    "team_tags": [],
                    "reason": f"语义匹配需求「{prompt.strip()[:18]}」",
                    "_prompt_hits": 0,
                    "_rag_rank": rank_idx,
                }

    desired_set = set(desired_tags)
    desired_groups = constraints.get("desired_groups") or []
    filtered: list[dict] = []
    for aid, item in by_appid.items():
        g = svc.games.get(aid, {})
        all_tags = set(g.get("tags_list") or item.get("tags") or [])
        if excluded_set and (all_tags & excluded_set):
            continue
        matched_desired = sorted(all_tags & desired_set)
        group_hits = sum(1 for grp in desired_groups if any(t in all_tags for t in grp))
        item["_prompt_hits"] = group_hits
        item["_tag_hits"] = len(matched_desired)
        if matched_desired:
            item["reason"] = f"符合要求({' / '.join(matched_desired[:3])})" + (
                f"；{item['reason']}" if item.get("reason") and not item["reason"].startswith("符合要求") else ""
            )
        filtered.append(item)

    if desired_set:
        # Prioritize games matching more distinct requested concept groups, then semantic RAG hits + team score
        strict_matches = [x for x in filtered if x["_prompt_hits"] > 0 or x["_rag_rank"] < 999]
        pool = strict_matches if strict_matches else filtered
        pool.sort(
            key=lambda x: (
                -x["_prompt_hits"],
                -x["_tag_hits"],
                x["_rag_rank"],
                -float(x.get("score") or 0.0),
                -int(x.get("owner_count") or 0),
                x["appid"],
            )
        )
    elif prompt.strip():
        filtered.sort(
            key=lambda x: (
                0 if x["_rag_rank"] < 999 else 1,
                x["_rag_rank"],
                -float(x.get("score") or 0.0),
                x["appid"],
            )
        )
        pool = filtered
    else:
        filtered.sort(key=lambda x: (-float(x.get("score") or 0.0), -int(x.get("owner_count") or 0), x["appid"]))
        pool = filtered

    cleaned = []
    for item in pool[:limit]:
        item.pop("_prompt_hits", None)
        item.pop("_tag_hits", None)
        item.pop("_rag_rank", None)
        cleaned.append(item)
    return cleaned, {**constraints, "effective_budget": effective_budget}


def advise_team_room(
    *,
    room: dict,
    members: list[dict],
    candidates: list[dict],
    prompt: str = "",
    mode: str = "auto",
    fallback_reason: str = "",
) -> dict:
    """Analyze team recommendation candidates with RAG review evidence for a game room."""
    cfg = get_llm_config()
    executor = ToolExecutor()
    concern = (prompt or "").strip()
    aspect_hint = _detect_aspect(concern) if concern else None

    avoid_union: list[str] = []
    for m in members:
        for asp in m.get("avoid_aspects") or []:
            if asp not in avoid_union:
                avoid_union.append(asp)

    top_candidates = candidates[:3]
    enriched_proposals: list[dict] = []
    cited_reviews: list[dict] = []

    for item in top_candidates:
        aid = item["appid"]
        ev_query = concern or "联机 优化 卡顿 玩法"
        ev_res = executor.execute(
            "get_game_review_evidence",
            {
                "game_query": aid,
                "concern": ev_query,
                "aspect": aspect_hint,
                "topk": 3,
            },
        )
        axes = ev_res.get("absa_axes") or []
        warnings = []
        for ax in axes:
            share = ax.get("positive_share")
            total = (ax.get("positive") or 0) + (ax.get("negative") or 0)
            if total >= 5 and isinstance(share, (int, float)) and share < 0.5:
                flag = "（成员重点避坑）" if ax["aspect"] in avoid_union else ""
                warnings.append(f"{ax['name']}正向占比仅 {round(share * 100)}%{flag}")

        owned_names = [m["name"] for m in item.get("members", []) if m.get("owned")]
        missing_names = [m["name"] for m in item.get("members", []) if not m.get("owned")]
        evs = ev_res.get("evidence") or []
        cited_reviews.extend(
            {
                "appid": aid,
                "game_name": item["name"],
                **ev,
            }
            for ev in evs[:2]
        )
        enriched_proposals.append(
            {
                "appid": aid,
                "name": item["name"],
                "name_zh": item.get("name_zh"),
                "price_usd": item.get("price_usd"),
                "is_free": bool(item.get("is_free")),
                "score": item.get("score"),
                "owner_count": item.get("owner_count", 0),
                "owned_members": owned_names,
                "missing_members": missing_names,
                "reason": item.get("reason", ""),
                "has_deep_review": bool(ev_res.get("has_deep_review")),
                "absa_warnings": warnings,
                "evidence": evs[:2],
            }
        )

    use_llm = (mode != "local") and cfg.is_configured and bool(enriched_proposals)
    if use_llm:
        try:
            summary_text = _run_team_llm_advice(cfg, room, members, enriched_proposals, avoid_union, concern)
            return {
                "mode": "llm",
                "model": cfg.model,
                "summary": summary_text,
                "quota_notice": None,
                "proposals": enriched_proposals,
                "cited_reviews": cited_reviews,
            }
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            note = f"外部模型调用失败（{exc.__class__.__name__}），已自动使用本地 RAG 组队参谋。"
    else:
        note = fallback_reason

    summary_text = _build_local_team_advice(room, members, enriched_proposals, avoid_union, concern, note)
    return {
        "mode": "local_fallback",
        "model": "playmate-rag-local",
        "summary": summary_text,
        "quota_notice": fallback_reason or None,
        "proposals": enriched_proposals,
        "cited_reviews": cited_reviews,
    }


def _run_team_llm_advice(
    cfg: LlmConfig,
    room: dict,
    members: list[dict],
    proposals: list[dict],
    avoid_union: list[str],
    concern: str,
) -> str:
    sys_prompt = (
        "你是「玩伴图谱」组队房间内的 AI 选游参谋。请严格基于下面给出的队伍画像、候选游戏与 Steam 中文评论证据，"
        "给出清晰、可落地的 2–3 款开黑对比建议。必须遵守：\n"
        "1. 只能引用提供的数据中的价格、拥有名单、方面统计与 [#recommendationid] 评论原文。\n"
        "2. 重点提醒拥有情况（谁已有/谁需购买）与成员忌口方面的口碑风险。\n"
        "3. 如果 has_deep_review 为 false，明确说明暂无深度中文评论分析，不要编造口碑。\n"
        "4. 用中文分点作答，总长度控制在 400 字以内。"
    )
    context_payload = {
        "room": {
            "title": room["title"],
            "budget_usd": room.get("budget_usd"),
            "schedule_slot": room.get("schedule_slot"),
            "target_tags": room.get("target_tags"),
        },
        "members": [
            {
                "nickname": m["nickname"],
                "owned_count": m["owned_count"],
                "liked_tags": m["liked_tags"][:5],
                "avoid_aspects": m["avoid_aspects"],
            }
            for m in members
        ],
        "team_avoid_aspects": [ASPECT_LABELS.get(a, a) for a in avoid_union],
        "extra_request": concern or "无额外限制，按全队口味和联机稳定性综合推荐",
        "candidates": proposals,
    }
    resp = _call_chat_completion(
        cfg,
        [
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": json.dumps(context_payload, ensure_ascii=False)},
        ],
        tools=None,
        stream=False,
    )
    choice = (resp.get("choices") or [{}])[0]
    return (choice.get("message") or {}).get("content") or ""


def _build_local_team_advice(
    room: dict,
    members: list[dict],
    proposals: list[dict],
    avoid_union: list[str],
    concern: str,
    note: str = "",
) -> str:
    if not proposals:
        return "当前条件下没有找到满足所有成员预算或联机要求的游戏，建议放宽房间预算或让成员补充偏好标签。"

    lines: list[str] = []
    if note:
        lines.append(f"> {note}")
    member_names = "、".join(m["nickname"] for m in members)
    lines.append(f"综合 **{member_names}** 的游戏库与偏好" + (f"（需求：{concern}）" if concern else "") + "，为你推荐以下方案：")
    if avoid_union:
        lines.append("重点避坑维度：" + "、".join(ASPECT_LABELS.get(a, a) for a in avoid_union))

    for idx, p in enumerate(proposals, 1):
        price_txt = "免费" if p["is_free"] else (f"${p['price_usd']:.2f}" if p["price_usd"] is not None else "价格未知")
        owned_txt = f"已有：{'、'.join(p['owned_members'])}" if p["owned_members"] else "暂无成员拥有"
        missing_txt = f"；需购：{'、'.join(p['missing_members'])}" if p["missing_members"] else "；全员已有可直接开玩！"
        lines.append(f"\n{idx}. **{p['name']}**（{price_txt} · 匹配分 {p['score']}）")
        lines.append(f"   - 拥有情况：{owned_txt}{missing_txt}")
        lines.append(f"   - 推荐理由：{p['reason']}")
        if p["absa_warnings"]:
            lines.append(f"   - 风险提示：{'；'.join(p['absa_warnings'])}")
        if p["has_deep_review"] and p["evidence"]:
            ev = p["evidence"][0]
            pol = "正向" if ev["polarity"] == "positive" else "负向"
            lines.append(f"   - 玩家依据：[{pol}·{ev['aspect_name']}] “{ev['evidence']}” `[#{ev['recommendationid']}]`")
        elif not p["has_deep_review"]:
            lines.append("   - 口碑提示：暂未纳入 500 款深度中文评论样本，可在详情页发起按需采集。")

    lines.append("\n可将心仪游戏加入右侧投票池，选定后发起锁定确认，其余队员过半同意即可成队。")
    return "\n".join(lines)
