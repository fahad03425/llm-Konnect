import os
import sys
import asyncio

import socket

# Fix for Windows Python asyncio Proactor bug (WinError 10054 ConnectionResetError
# on client disconnect / connection_lost).
# Ensures self._sock.close() and server._detach(self) are ALWAYS executed even if
# shutdown() raises ConnectionResetError or OSError.
if sys.platform == 'win32':
    try:
        from asyncio.proactor_events import _ProactorBasePipeTransport
        def _safe_call_connection_lost(self, exc=None):
            if self._called_connection_lost:
                return
            try:
                self._protocol.connection_lost(exc)
            finally:
                if hasattr(self._sock, 'shutdown') and self._sock.fileno() != -1:
                    try:
                        self._sock.shutdown(socket.SHUT_RDWR)
                    except (ConnectionResetError, OSError):
                        pass
                if self._sock is not None:
                    try:
                        self._sock.close()
                    except (ConnectionResetError, OSError):
                        pass
                    self._sock = None
                server = self._server
                if server is not None:
                    try:
                        server._detach(self)
                    except Exception:
                        pass
                    self._server = None
                self._called_connection_lost = True

        _ProactorBasePipeTransport._call_connection_lost = _safe_call_connection_lost
    except Exception:
        pass

import threading
from contextlib import asynccontextmanager
from fastapi import FastAPI
from app.core.config import settings
from app.core.offline_policy import OfflinePolicyError, install_socket_guard

install_socket_guard()
if settings.strict_offline:
    os.environ["ANONYMIZED_TELEMETRY"] = "False"
import app.schema  # ensures all domain packs (pharmacy, etc.) register on startup
from app.api import routes, kb, chat, analytics, report, files, anomaly, security, models, speech
from app.home import router as home_router
from fastapi.middleware.cors import CORSMiddleware

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Warm cached embeddings in the background; API startup does not wait.
    from app.core.embedding_warmup import start_embedding_warmup
    start_embedding_warmup(app, settings)
    # Start Ollama in the background for the sidebar status, but defer model load.
    def _start_ollama():
        try:
            from app.core.llm import llm
            if settings.strict_offline or os.getenv("KONNECT_DISABLE_OLLAMA_AUTOSTART") == "1":
                available = llm.is_ollama_alive(timeout=2.0)
            else:
                available = llm.ensure_ollama_running(wait_timeout=6.0)
            if available:
                print("[Startup] Ollama is available; chat models will load on first use.")
        except Exception as e:
            print(f"[Startup] Ollama auto-start / model pre-warm notice: {e}")

    threading.Thread(target=_start_ollama, daemon=True).start()

    # Clean up any stale processing tasks left behind by previous crashes or server reloads
    try:
        from app.ingestion.registry import file_registry
        file_registry.cleanup_stale_processing()
    except Exception as e:
        print(f"[Startup] Cleanup stale processing notice: {e}")

    # Start real-time sync worker
    from app.ingestion.sync_worker import sync_worker
    sync_worker.start()

    # Start Home materialization worker and reconcile revisions
    from app.home import router as home_router, home_worker, home_revision_tracker
    home_worker.start()
    home_revision_tracker.reconcile_on_restart()

    yield

    # Shutdown Home materialization worker
    home_worker.stop()

    # Shutdown real-time sync worker
    sync_worker.stop()

    # Release lazily-started offline speech workers if any were used
    speech.shutdown_speech_services()


app = FastAPI(title=settings.app_name, version="0.1.0", lifespan=lifespan)

from starlette.responses import JSONResponse


@app.exception_handler(OfflinePolicyError)
async def offline_policy_error(request, exc):
    return JSONResponse({"detail": str(exc)}, status_code=403)


from app.core.workload import AnalyticsAdmissionMiddleware
app.add_middleware(AnalyticsAdmissionMiddleware)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://127.0.0.1:5500", "http://localhost:5500", "http://127.0.0.1:5173", "http://localhost:5173", "*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(routes.router)
app.include_router(kb.router)
app.include_router(chat.router)
app.include_router(analytics.router)
app.include_router(report.router)
app.include_router(files.router)
app.include_router(anomaly.router)
app.include_router(security.router)
app.include_router(models.router)
app.include_router(speech.router)
app.include_router(home_router)
from app.api import regulatory
app.include_router(regulatory.router)

@app.get("/")
def read_root():
    return {"message": "Welcome to LLM-Konnect API. Visit /docs for Swagger UI."}

@app.get("/api/health")
async def health():
    return {"status": "ok", "app": settings.app_name,
            "embeddings": getattr(app.state, "embedding_warmup", {"status": "not_started"}).copy()}

@app.get("/api/ollama/status")
async def ollama_status():
    import httpx
    from app.core.offline_policy import require_ollama_endpoint

    try:
        require_ollama_endpoint(settings.ollama_host)
        async with httpx.AsyncClient(timeout=3.0, trust_env=False) as client:
            response = await client.get(settings.ollama_host.rstrip('/') + '/api/tags')
            response.raise_for_status()
        return {"available": True}
    except Exception:
        return {"available": False}

@app.get("/api/domains")
@app.get("/domains")
def get_domains():
    from app.schema.domain import registry
    from app.core.config import get_default_domain
    return {
        "default_domain": get_default_domain(),
        "active_domain": get_default_domain(),
        "domains": registry.available_domains(),
        "domain_details": registry.get_domain_details(),
    }
