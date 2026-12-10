"""AI game-selection & review-evidence assistant API endpoints (JSON and SSE)."""
import json
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from ai.agent import resolve_llm_execution_mode, run_assistant_turn
from ai.config import get_llm_config
from db import get_conn
from models import (
    append_ai_message,
    create_ai_session,
    delete_ai_session,
    get_ai_session,
    get_llm_daily_usage,
    get_user_row_by_id,
    list_ai_messages,
    list_ai_sessions,
    list_user_game_states,
    serialize_user_bundle,
)
from rag.retriever import RagRetriever
from rate_limit import require_rate_limit
from security import get_current_user, get_optional_user

router = APIRouter(tags=["assistant"])


class CreateSessionRequest(BaseModel):
    title: str = Field(default="新对话", max_length=40)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    session_id: Optional[int] = Field(default=None, ge=1)
    stream: bool = False
    mode: Literal["auto", "local"] = "auto"


def _load_user_context(user: Optional[dict]) -> Optional[dict]:
    if not user:
        return None
    with get_conn() as conn:
        row = get_user_row_by_id(conn, user["id"])
        if not row:
            return None
        bundle = serialize_user_bundle(conn, row)
        states = list_user_game_states(conn, user["id"])
    return {
        "id": bundle["id"],
        "username": bundle["username"],
        "nickname": bundle["nickname"],
        "preferences": bundle["preferences"],
        "owned_appids": [s["appid"] for s in states if s["status"] == "owned"],
        "ignored_appids": [s["appid"] for s in states if s["status"] == "ignored"],
    }


def _ensure_session(session_id: Optional[int], user: Optional[dict], first_message: str) -> tuple[int, list[dict]]:
    uid = user["id"] if user else None
    with get_conn() as conn:
        if session_id is None:
            session = create_ai_session(conn, uid, title=first_message[:24])
            return session["id"], []
        session = get_ai_session(conn, session_id)
        if not session:
            raise HTTPException(status_code=404, detail="对话会话不存在")
        if session["user_id"] is not None and session["user_id"] != uid:
            raise HTTPException(status_code=403, detail="无权访问该对话会话")
        history = list_ai_messages(conn, session_id, limit=20)
        return session_id, history


def _sse_line(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@router.get("/api/ai/config")
def ai_config(current_user: Optional[dict] = Depends(get_optional_user)):
    cfg = get_llm_config()
    rag = RagRetriever().status()
    uid = current_user["id"] if current_user else None
    with get_conn() as conn:
        usage = get_llm_daily_usage(
            conn,
            uid,
            user_limit=cfg.daily_user_limit,
            global_limit=cfg.daily_global_limit,
        )
    return {
        "ok": True,
        "data": {
            "configured": cfg.is_configured,
            "provider": cfg.provider,
            "model": cfg.model if cfg.is_configured else "playmate-rag-local",
            "base_url": cfg.base_url if cfg.is_configured else None,
            "fallback_ready": bool(rag.get("ready")),
            "rag": rag,
            "limits": {
                "max_tokens": cfg.max_tokens,
                "allow_guest_llm": cfg.allow_guest_llm,
                "daily_user_limit": cfg.daily_user_limit,
                "daily_global_limit": cfg.daily_global_limit,
                "user_used_today": usage["user_used"] if uid is not None else 0,
                "global_used_today": usage["global_used"],
                "usage_date": usage["usage_date"],
            },
        },
    }


@router.get("/api/ai/sessions")
def get_sessions(current_user: dict = Depends(get_current_user)):
    with get_conn() as conn:
        items = list_ai_sessions(conn, current_user["id"])
    return {"ok": True, "data": items}


@router.post("/api/ai/sessions")
def new_session(body: CreateSessionRequest, current_user: Optional[dict] = Depends(get_optional_user)):
    uid = current_user["id"] if current_user else None
    with get_conn() as conn:
        session = create_ai_session(conn, uid, title=body.title)
    return {"ok": True, "data": session}


@router.get("/api/ai/sessions/{session_id}/messages")
def session_messages(session_id: int, current_user: Optional[dict] = Depends(get_optional_user)):
    uid = current_user["id"] if current_user else None
    with get_conn() as conn:
        session = get_ai_session(conn, session_id)
        if not session:
            raise HTTPException(status_code=404, detail="对话会话不存在")
        if session["user_id"] is not None and session["user_id"] != uid:
            raise HTTPException(status_code=403, detail="无权查看该对话")
        messages = list_ai_messages(conn, session_id)
    return {"ok": True, "data": {"session": session, "messages": messages}}


@router.delete("/api/ai/sessions/{session_id}")
def remove_session(session_id: int, current_user: dict = Depends(get_current_user)):
    with get_conn() as conn:
        deleted = delete_ai_session(conn, session_id, current_user["id"])
    if not deleted:
        raise HTTPException(status_code=404, detail="对话会话不存在或无权删除")
    return {"ok": True, "data": {"session_id": session_id, "deleted": True}}


@router.post("/api/ai/chat", dependencies=[Depends(require_rate_limit("ai_chat"))])
def ai_chat(body: ChatRequest, current_user: Optional[dict] = Depends(get_optional_user)):
    question = body.message.strip()
    if not question:
        raise HTTPException(status_code=400, detail="请输入提问内容")

    user_context = _load_user_context(current_user)
    session_id, history = _ensure_session(body.session_id, current_user, question)
    uid = current_user["id"] if current_user else None
    cfg = get_llm_config()

    with get_conn() as conn:
        append_ai_message(conn, session_id, "user", question)
        effective_mode, fallback_reason = resolve_llm_execution_mode(conn, cfg, body.mode, uid)

    if not body.stream:
        result = run_assistant_turn(
            question,
            history,
            user_context,
            mode=effective_mode,
            stream=False,
            fallback_reason=fallback_reason,
        )
        with get_conn() as conn:
            saved = append_ai_message(
                conn,
                session_id,
                "assistant",
                result["answer"],
                cited_games=result["cited_games"],
                cited_reviews=result["cited_reviews"],
                room_draft=result["room_draft"],
                tool_traces=result["tool_traces"],
            )
        return {
            "ok": True,
            "data": {
                "session_id": session_id,
                "message_id": saved["id"],
                **result,
            },
        }

    event_iter = run_assistant_turn(
        question,
        history,
        user_context,
        mode=effective_mode,
        stream=True,
        fallback_reason=fallback_reason,
    )

    def _sse_generator():
        yield _sse_line("session", {"session_id": session_id})
        final_payload = None
        for ev_name, ev_data in event_iter:
            if ev_name == "final":
                final_payload = ev_data
            else:
                yield _sse_line(ev_name, ev_data)
        if final_payload is not None:
            with get_conn() as conn:
                saved = append_ai_message(
                    conn,
                    session_id,
                    "assistant",
                    final_payload["answer"],
                    cited_games=final_payload["cited_games"],
                    cited_reviews=final_payload["cited_reviews"],
                    room_draft=final_payload["room_draft"],
                    tool_traces=final_payload["tool_traces"],
                )
            yield _sse_line(
                "citations",
                {
                    "cited_games": final_payload["cited_games"],
                    "cited_reviews": final_payload["cited_reviews"],
                    "room_draft": final_payload["room_draft"],
                    "tool_traces": final_payload["tool_traces"],
                },
            )
            yield _sse_line(
                "done",
                {
                    "session_id": session_id,
                    "message_id": saved["id"],
                    "mode": final_payload["mode"],
                    "model": final_payload["model"],
                },
            )

    return StreamingResponse(_sse_generator(), media_type="text/event-stream")
