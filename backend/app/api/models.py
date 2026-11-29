"""API endpoints for Local LLM Inference Management (Module 6.1)."""

import json
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from app.core.llm import llm
from app.core.config import get_default_domain
from app.core.embedding_warmup import get_embedding_readiness, ensure_embedding_ready

router = APIRouter(prefix="/api/models", tags=["models"])


class SelectModelRequest(BaseModel):
    model: str = Field(..., description="Name of local model to activate")


class LoadModelRequest(BaseModel):
    model: Optional[str] = Field(None, description="Model to load into memory (defaults to active/resolved model)")
    keep_alive: Optional[str] = Field("30m", description="Duration to keep model in memory (e.g. 5m, 30m, 1h, -1)")


class UnloadModelRequest(BaseModel):
    model: Optional[str] = Field(None, description="Model to unload from memory (defaults to active model)")


class PullModelRequest(BaseModel):
    model: str = Field(..., description="Model name or tag to pull from Ollama library (e.g. 'phi4-mini', 'qwen2.5:3b')")
    stream: Optional[bool] = Field(True, description="Whether to stream download progress")


class SetInferenceModeRequest(BaseModel):
    mode: str = Field(..., description="Inference mode: 'offline' or 'online'")
    privacy_acknowledged: Optional[bool] = Field(None, description="Explicit user consent when switching to online mode")


class OnlineConfigRequest(BaseModel):
    provider: Optional[str] = Field(None, description="Online provider preset: gemini, groq, openrouter, openai, custom")
    model: Optional[str] = Field(None, description="Cloud model identifier")
    base_url: Optional[str] = Field(None, description="Optional custom OpenAI-compatible base URL")
    api_key: Optional[str] = Field(None, description="API key (encrypted at rest via AES-256-GCM vault)")
    clear_api_key: bool = Field(False, description="Remove saved vault API key for the selected provider")
    fallback_to_local: Optional[bool] = Field(None, description="Fallback to local Ollama if cloud API fails")
    pii_redaction: Optional[bool] = Field(None, description="Redact CNIC, email, and phone numbers before cloud egress")
    privacy_acknowledged: Optional[bool] = Field(None, description="Record user privacy acknowledgement")


class OnlineTestRequest(BaseModel):
    provider: Optional[str] = None
    model: Optional[str] = None
    base_url: Optional[str] = None
    api_key: Optional[str] = None


@router.get("")
@router.get("/")
def list_models(
    request: Request,
    detailed: bool = Query(False, description="Include detailed model metadata (size, parameter count, etc.)"),
    domain: Optional[str] = Query(None, description="Optional business domain (pharmacy or ecommerce)"),
):
    """List all installed local models, active model, running models, embedding status, and readiness overview."""
    app_ref = getattr(request, "app", None)
    try:
        if detailed:
            models = llm.list_installed_models_detailed()
        else:
            models = llm.list_installed_models()

        installed_names = [item["name"] for item in models] if detailed else list(models)
        hw = llm.detect_hardware()
        ollama_status = llm.get_status(installed=installed_names)
        readiness = llm.get_readiness(domain=domain, app=app_ref, installed=installed_names)
        running_models = readiness.get("chat_model", {}).get("running_models", [])
        loaded_models = readiness.get("chat_model", {}).get("loaded_models", [])
        embeddings = readiness.get("embeddings", get_embedding_readiness(app_ref))

        online_cfg = llm.get_online_config()
        return {
            "mode": online_cfg.get("mode", "offline"),
            "online": online_cfg,
            "active_model": online_cfg.get("model") if online_cfg.get("mode") == "online" else llm.model,
            "local_active_model": llm.model,
            "models": models,
            "running_models": running_models,
            "loaded_models": loaded_models,
            "hardware": hw,
            "ollama": ollama_status,
            "embeddings": embeddings,
            "readiness": readiness,
        }
    except Exception as e:
        hw = llm.detect_hardware()
        emb = get_embedding_readiness(app_ref)
        online_cfg = llm.get_online_config()
        is_online = online_cfg.get("mode") == "online"
        online_ready = bool(online_cfg.get("ready"))
        ollama_err = {"available": False, "resolved_model": None, "error": str(e)}
        rec_models = hw.get("recommended_models") if isinstance(hw, dict) else None
        primary_rec = (rec_models[0] if isinstance(rec_models, list) and rec_models else "phi4-mini")
        return {
            "mode": online_cfg.get("mode", "offline"),
            "online": online_cfg,
            "active_model": online_cfg.get("model") if is_online else llm.model,
            "local_active_model": llm.model,
            "models": [],
            "running_models": [],
            "loaded_models": [],
            "hardware": hw,
            "ollama": ollama_err,
            "embeddings": emb,
            "readiness": {
                "overall_ready": bool(online_ready and emb.get("ready")) if is_online else False,
                "mode": "online" if is_online else "offline",
                "online": online_cfg,
                "domain": (domain or get_default_domain() or "pharmacy").strip().lower(),
                "ollama": {
                    **ollama_err,
                    "host": llm.host,
                    "executable_found": bool(llm.find_ollama_executable()),
                    "executable_path": llm.find_ollama_executable(),
                    "models_dir": llm.resolve_ollama_models_dir(),
                },
                "chat_model": {
                    "ready": online_ready if is_online else False,
                    "active_model": online_cfg.get("model") if is_online else llm.model,
                    "resolved_model": online_cfg.get("model") if is_online else None,
                    "installed_models": [],
                    "compatible_models": [],
                    "running_models": [],
                    "loaded_models": [],
                    "is_active_downloaded": is_online,
                    "is_active_loaded": online_ready if is_online else False,
                    "recommended_model": primary_rec,
                    "error": None if (is_online and online_ready) else str(e),
                },
                "embeddings": emb,
                "hardware": hw,
                "can_continue_without_model": True,
                "features_available_without_model": [
                    "Dashboard KPIs, revenue trends, and deterministic sales forecasts",
                    "Connecting and validating CSV, Excel, SQL, and Shopify data sources",
                    "Exact record lookups, invoice searches, and deterministic tabular calculations",
                    "Verified report KPI tables, anomaly detection, and static charts",
                ],
                "features_requiring_setup": [
                    "Open-ended AI chat narration and multi-record conversational explanations",
                    "AI-written executive report narratives (reports use deterministic verified summaries until a chat model is ready)",
                ],
            },
        }


@router.get("/online")
def get_online_config():
    """Return current inference mode, online provider presets, and masked key status."""
    return llm.get_online_config()


@router.post("/mode")
def set_inference_mode(payload: SetInferenceModeRequest):
    """Switch between 'offline' (local Ollama) and 'online' (cloud OpenAI-compatible API) mode."""
    try:
        cfg = llm.set_mode(payload.mode, privacy_acknowledged=payload.privacy_acknowledged)
        return {"status": "ok", "mode": cfg["mode"], "online": cfg}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/online/config")
def update_online_config(payload: OnlineConfigRequest):
    """Save online provider settings (API keys are encrypted at rest via AES-256-GCM)."""
    try:
        cfg = llm.update_config(
            provider=payload.provider,
            model=payload.model,
            base_url=payload.base_url,
            api_key=payload.api_key,
            clear_api_key=payload.clear_api_key,
            fallback_to_local=payload.fallback_to_local,
            pii_redaction=payload.pii_redaction,
            privacy_acknowledged=payload.privacy_acknowledged,
        ) if hasattr(llm, "update_config") else llm.update_online_config(
            provider=payload.provider,
            model=payload.model,
            base_url=payload.base_url,
            api_key=payload.api_key,
            clear_api_key=payload.clear_api_key,
            fallback_to_local=payload.fallback_to_local,
            pii_redaction=payload.pii_redaction,
            privacy_acknowledged=payload.privacy_acknowledged,
        )
        return {"status": "ok", "online": cfg}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/online/test")
def test_online_connection(payload: OnlineTestRequest):
    """Test connectivity and latency to the configured or supplied online LLM provider."""
    result = llm.test_online_connection(
        provider=payload.provider,
        model=payload.model,
        base_url=payload.base_url,
        api_key=payload.api_key,
    )
    return result


@router.get("/readiness")
def get_readiness_info(
    request: Request,
    domain: Optional[str] = Query(None, description="Optional business domain (pharmacy or ecommerce)"),
    refresh: bool = Query(False, description="Force hardware re-scan"),
    autostart: bool = Query(False, description="Deprecated and ignored. Readiness is passive."),
):
    """Comprehensive first-run & runtime readiness check for Ollama, compatible chat model, and local embeddings."""
    app_ref = getattr(request, "app", None)
    from app.core.offline_policy import strict_offline
    return {**llm.get_readiness(domain=domain, app=app_ref, force_hw_refresh=refresh),
            "strict_offline": strict_offline()}


@router.post("/start")
def start_ollama():
    """Explicitly start the configured local Ollama service."""
    if not llm.ensure_ollama_running():
        raise HTTPException(status_code=503, detail="Ollama did not become available.")
    return {"status": "ok"}


@router.post("/embeddings/warmup")
def warmup_embeddings_endpoint(
    request: Request,
    domain: Optional[str] = Query(None, description="Optional business domain"),
):
    """Verify or warm the local embedding model and return updated readiness."""
    app_ref = getattr(request, "app", None)
    emb = ensure_embedding_ready(app=app_ref, local_only=False)
    readiness = llm.get_readiness(domain=domain, app=app_ref)
    return {
        "status": "ok" if emb.get("ready") else "failed",
        "embeddings": emb,
        "readiness": readiness,
    }


@router.get("/hardware")
def get_hardware_info(refresh: bool = Query(False, description="Force hardware re-scan")):
    """Inspect GPU, VRAM, and CPU to return recommended models (e.g. Phi-4-mini vs Qwen 2.5)."""
    try:
        hw = llm.detect_hardware(force_refresh=refresh)
        return {
            "hardware": hw,
            "active_model": llm.model
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/running")
def list_running_models():
    """List all models currently loaded into memory/VRAM with their memory footprint."""
    try:
        running = llm.get_running_models()
        return {
            "running_models": running,
            "ollama": llm.get_status(),
            "count": len(running)
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/info/{model_name:path}")
def get_model_info(model_name: str):
    """Retrieve detailed parameters and architecture information for a specific model."""
    try:
        return llm.get_model_info(model_name)
    except Exception as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.post("/select")
def select_model(payload: SelectModelRequest):
    """Switch active LLM model used across the application."""
    try:
        active = llm.set_active_model(payload.model)
        return {
            "status": "ok",
            "active_model": active,
            "message": f"Active model successfully switched to '{active}'"
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/load")
def load_model(payload: LoadModelRequest):
    """Explicitly pre-warm / load a model into VRAM/RAM for fast inference."""
    try:
        res = llm.load_model(model_name=payload.model, keep_alive=payload.keep_alive or "30m")
        return res
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/unload")
def unload_model(payload: UnloadModelRequest):
    """Explicitly evict / unload a model from memory to free VRAM/RAM."""
    try:
        res = llm.unload_model(model_name=payload.model)
        return res
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/pull")
def pull_model(payload: PullModelRequest):
    """Pull a model from Ollama library with streaming progress (NDJSON) or synchronous return."""
    if payload.stream:
        def _stream_generator():
            for progress in llm.pull_model_stream(payload.model):
                yield json.dumps(progress) + "\n"

        return StreamingResponse(_stream_generator(), media_type="application/x-ndjson")
    else:
        try:
            return llm.pull_model(payload.model)
        except Exception as e:
            raise HTTPException(status_code=500, detail=str(e))


@router.delete("/{model_name:path}")
def delete_model(model_name: str):
    """Delete a local model from Ollama storage."""
    try:
        success = llm.delete_model(model_name)
        return {"status": "ok", "deleted": model_name, "success": success}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
