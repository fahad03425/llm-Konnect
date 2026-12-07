import asyncio
import json
import logging
from typing import Generator, List, Dict, Any, Optional
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool
from app.rag.models import ChatRequest, ChatResponse
from app.rag.chat import rag_chat
from app.rag.history import session_manager

from app.core.llm import llm
from app.core.config import get_default_domain
from app.core.embedding_warmup import get_embedding_readiness
from app.ingestion.domain_scope import require_source_domain

router = APIRouter(prefix="/api/chat", tags=["chat"])
logger = logging.getLogger(__name__)
CHAT_KEEPALIVE_SECONDS = 15


async def _with_chat_keepalive(events: Generator[str, None, None]):
    """Send NDJSON keepalives while synchronous chat work is still running."""
    pending = None
    saw_data = False
    try:
        while True:
            if pending is None:
                pending = asyncio.create_task(run_in_threadpool(next, events, None))
            wait_sec = max(CHAT_KEEPALIVE_SECONDS, 0.05) if saw_data else CHAT_KEEPALIVE_SECONDS
            done, _ = await asyncio.wait({pending}, timeout=wait_sec)
            if not done:
                yield '{"type":"keepalive"}\n'
                continue
            event = pending.result()
            pending = None
            if event is None:
                return
            if '"type": "keepalive"' not in event and '"type":"keepalive"' not in event:
                saw_data = True
            yield event
    finally:
        # A thread already computing the next event cannot be interrupted.
        # Close the generator after that pull finishes, including on disconnect.
        if pending is not None and not pending.done():
            pending.add_done_callback(lambda _: events.close())
        else:
            events.close()

class SelectModelRequest(BaseModel):
    model: str = Field(..., description="Name of local model to activate")

class SaveSessionRequest(BaseModel):
    messages: List[Dict[str, Any]] = Field(..., description="Full list of messages in this chat session")
    domain: Optional[str] = Field("pharmacy", description="The domain/vertical")
    title: Optional[str] = Field(None, description="Optional custom session title")
    selected_file_ids: Optional[List[str]] = Field(None, description="Optional list of scoped file/table IDs")

class UpdateTitleRequest(BaseModel):
    title: str = Field(..., description="New session title")

@router.get("/models")
def list_chat_models(request: Request, domain: Optional[str] = Query(None)):
    """List all installed local models and the currently active model."""
    app_ref = getattr(request, "app", None)
    try:
        models = llm.list_installed_models()
        readiness = llm.get_readiness(domain=domain, app=app_ref, installed=list(models))
        online_cfg = llm.get_online_config() if hasattr(llm, "get_online_config") else {"mode": "offline"}
        is_online = online_cfg.get("mode") == "online"
        return {
            "mode": online_cfg.get("mode", "offline"),
            "online": online_cfg,
            "models": models,
            "active_model": online_cfg.get("model") if is_online else llm.model,
            "ollama": llm.get_status(installed=models),
            "embeddings": readiness.get("embeddings", get_embedding_readiness(app_ref)),
            "readiness": readiness,
        }
    except Exception as e:
        emb = get_embedding_readiness(app_ref)
        online_cfg = llm.get_online_config() if hasattr(llm, "get_online_config") else {"mode": "offline"}
        is_online = online_cfg.get("mode") == "online"
        return {
            "mode": online_cfg.get("mode", "offline"),
            "online": online_cfg,
            "models": [],
            "active_model": online_cfg.get("model") if is_online else llm.model,
            "ollama": {"available": False, "resolved_model": None, "error": str(e)},
            "embeddings": emb,
        }

@router.post("/models/select")
def select_chat_model(payload: SelectModelRequest):
    """Set active model for chat inference."""
    try:
        active = llm.set_active_model(payload.model)
        return {"status": "ok", "active_model": active}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

def require_session_domain(session_id: str, domain: Optional[str] = None):
    target_domain = (domain or get_default_domain()).strip().lower()
    session = session_manager.get_session(session_id)
    if target_domain == "ecommerce":
        exists = (
            session_manager.session_exists(session_id)
            if hasattr(session_manager, "session_exists")
            else bool(isinstance(session, dict) and session.get("messages"))
        )
        if exists and isinstance(session, dict):
            if session.get("legacy_unverified") or (session.get("domain") or "pharmacy") != "ecommerce":
                raise HTTPException(404, "Chat session not found in the selected domain.")
        return session
    if isinstance(session, dict) and session.get("messages") and (
        session.get("domain") or "pharmacy"
    ) != target_domain:
        raise HTTPException(404, "Chat session not found in the selected domain.")
    return session


def validate_chat_scope(request: ChatRequest):
    require_session_domain(request.session_id, request.domain)
    if str(request.domain or "").casefold() == "ecommerce":
        from app.rag.ecommerce_chat import validate_ecommerce_chat_scope
        validate_ecommerce_chat_scope(request)
        return
    for file_id in request.file_ids or []:
        require_source_domain(request.domain, file_id=file_id)
    for path in request.source_files or []:
        require_source_domain(request.domain, path=path)


@router.get("/suggestions")
def get_chat_suggestions(
    domain: Optional[str] = Query(None),
    file_ids: Optional[List[str]] = Query(None),
):
    """Return executable starter prompts grounded in the selected snapshot's capabilities."""
    target_domain = (domain or get_default_domain()).strip().lower()
    if target_domain != "ecommerce":
        return {"domain": target_domain, "suggestions": []}
    if not file_ids:
        return {"domain": "ecommerce", "suggestions": []}
    from app.rag.ecommerce_chat import (
        _load_scoped_ecommerce_frame,
        suggest_ecommerce_questions,
        validate_ecommerce_chat_scope,
    )
    probe_req = ChatRequest(question="What can I ask?", session_id="_suggestions", domain="ecommerce", file_ids=file_ids)
    scope = validate_ecommerce_chat_scope(probe_req)
    records = _load_scoped_ecommerce_frame(rag_chat, probe_req, scope)
    return {
        "domain": "ecommerce",
        "suggestions": suggest_ecommerce_questions(records),
    }


@router.post("", response_model=ChatResponse)
def chat(request: ChatRequest):
    """Non-streaming chat endpoint."""
    validate_chat_scope(request)
    try:
        response = rag_chat.ask(request)
        return response
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.post("/stream")
def chat_stream(request: ChatRequest):
    """Streaming chat endpoint for interactive UI with keepalive heartbeats."""
    import queue
    import threading
    from app.home.contention import foreground_tracker

    validate_chat_scope(request)

    def stream_events():
        out_q: "queue.Queue[tuple[str, Any]]" = queue.Queue()
        stop_event = threading.Event()

        def _producer():
            try:
                with foreground_tracker.track_chat():
                    for item in rag_chat.ask_stream(request):
                        if stop_event.is_set():
                            break
                        out_q.put(("data", item))
            except Exception as exc:
                logger.exception("chat_stream failed for session %s", request.session_id)
                out_q.put(("data", json.dumps({"error": str(exc), "code": "stream_error"}) + "\n"))
            finally:
                out_q.put(("done", None))

        worker = threading.Thread(target=_producer, daemon=True, name="chat-stream-worker")
        worker.start()
        try:
            while True:
                try:
                    kind, payload = out_q.get(timeout=5.0)
                except queue.Empty:
                    yield '{"type":"keepalive"}\n'
                    continue
                if kind == "done":
                    break
                yield payload
        except GeneratorExit:
            stop_event.set()
            raise
        finally:
            stop_event.set()

    try:
        return StreamingResponse(
            _with_chat_keepalive(stream_events()),
            media_type="application/x-ndjson",
            headers={
                "Cache-Control": "no-cache, no-transform",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no"
            }
        )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/sessions")
def list_sessions(domain: Optional[str] = Query(None, description="Optional filter by domain")):
    """List all saved chat sessions metadata."""
    try:
        sessions = session_manager.list_sessions(domain=domain or get_default_domain())
        return {"sessions": sessions}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/sessions/{session_id}")
def get_session(session_id: str, domain: Optional[str] = None):
    """Get full session data including all messages."""
    return require_session_domain(session_id, domain)

@router.post("/sessions/{session_id}/save")
def save_session(session_id: str, payload: SaveSessionRequest):
    """Save or update full conversation messages and metadata."""
    require_session_domain(session_id, payload.domain)
    for file_id in payload.selected_file_ids or []:
        require_source_domain(payload.domain, file_id=file_id)
    try:
        saved = session_manager.save_session(
            session_id=session_id,
            messages=payload.messages,
            domain=payload.domain or "pharmacy",
            title=payload.title,
            selected_file_ids=payload.selected_file_ids
        )
        return {"status": "ok", "session": saved}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.patch("/sessions/{session_id}/title")
def update_session_title(session_id: str, payload: UpdateTitleRequest, domain: Optional[str] = None):
    """Update title of a conversation session."""
    require_session_domain(session_id, domain)
    try:
        ok = session_manager.update_title(session_id, payload.title)
        return {"status": "ok" if ok else "error"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.delete("/sessions/{session_id}")
def delete_session(session_id: str, domain: Optional[str] = None):
    """Delete a specific session."""
    require_session_domain(session_id, domain)
    try:
        ok = session_manager.delete_session(session_id)
        return {"status": "ok" if ok else "error", "message": "Session deleted"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.delete("/sessions")
def clear_all_sessions(domain: Optional[str] = None):
    """Clear all saved chat sessions."""
    try:
        deleted_count = sum(bool(session_manager.delete_session(item["id"]))
                            for item in session_manager.list_sessions(domain=domain or get_default_domain()))
        return {"status": "ok", "deleted_count": deleted_count}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# Backward compatibility endpoints
@router.post("/session")
def start_session():
    """Start a new chat session and return its ID."""
    session_id = session_manager.start_session()
    return {"session_id": session_id}

@router.get("/session/{session_id}/history")
def get_session_history(session_id: str, domain: Optional[str] = None):
    """Get the prompt history of a session."""
    require_session_domain(session_id, domain)
    history = session_manager.get_history(session_id)
    return {"session_id": session_id, "history": history}

@router.delete("/session/{session_id}")
def reset_session(session_id: str, domain: Optional[str] = None):
    """Reset a chat session."""
    require_session_domain(session_id, domain)
    session_manager.reset_session(session_id)
    return {"message": "Session reset successfully"}
