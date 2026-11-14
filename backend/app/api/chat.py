import json
import logging
from typing import List, Dict, Any, Optional
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from app.rag.models import ChatRequest, ChatResponse
from app.rag.chat import rag_chat
from app.rag.history import session_manager

from app.core.llm import llm
from app.core.config import get_default_domain
from app.core.embedding_warmup import get_embedding_readiness
from app.ingestion.domain_scope import require_source_domain

router = APIRouter(prefix="/api/chat", tags=["chat"])
logger = logging.getLogger(__name__)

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
        return {
            "models": models,
            "active_model": llm.model,
            "ollama": llm.get_status(installed=models),
            "embeddings": readiness.get("embeddings", get_embedding_readiness(app_ref)),
            "readiness": readiness,
        }
    except Exception as e:
        emb = get_embedding_readiness(app_ref)
        return {
            "models": [],
            "active_model": llm.model,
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
    session = session_manager.get_session(session_id)
    if isinstance(session, dict) and session.get("messages") and (
        session.get("domain") or "pharmacy"
    ) != (domain or get_default_domain()):
        raise HTTPException(404, "Chat session not found in the selected domain.")
    return session


def validate_chat_scope(request: ChatRequest):
    require_session_domain(request.session_id, request.domain)
    for file_id in request.file_ids or []:
        require_source_domain(request.domain, file_id=file_id)
    for path in request.source_files or []:
        require_source_domain(request.domain, path=path)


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
    """Streaming chat endpoint for interactive UI."""
    validate_chat_scope(request)
    def stream_events():
        from app.home.contention import foreground_tracker
        with foreground_tracker.track_chat():
            try:
                yield from rag_chat.ask_stream(request)
            except GeneratorExit:
                raise
            except Exception as exc:
                logger.exception("chat_stream failed for session %s", request.session_id)
                yield json.dumps({"error": str(exc), "code": "stream_error"}) + "\n"

    try:
        return StreamingResponse(
            stream_events(),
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
