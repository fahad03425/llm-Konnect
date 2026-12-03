"""Load the shared cached embedder in the background, without database reads."""
import logging
import threading
import time
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)


def start_embedding_warmup(app, settings):
    state = {'status': 'disabled' if not settings.embedding_prewarm_enabled else 'loading'}
    app.state.embedding_warmup = state
    if not settings.embedding_prewarm_enabled:
        return None

    def warm():
        start = time.monotonic()
        try:
            from app.ingestion.store import _get_global_embedder
            embedder = _get_global_embedder(settings.embedding_model, local_only=True)
            prefix = 'query: ' if 'e5' in settings.embedding_model.lower() else ''
            embedder.encode([prefix + 'warmup'], normalize_embeddings=True)
            state.update(status='ready', seconds=round(time.monotonic() - start, 2), error=None)
            logger.info('Embedding warm-up ready: model=%s device=%s seconds=%s', settings.embedding_model, settings.embedding_device, state['seconds'])
        except Exception as exc:
            state.update(status='failed', seconds=round(time.monotonic() - start, 2), error=str(exc))
            logger.warning('Cached embedding warm-up failed (%s); retrieval will retry on demand.', type(exc).__name__)

    worker = threading.Thread(target=warm, name='EmbeddingWarmup', daemon=True)
    worker.start()
    return worker


def get_embedding_readiness(app: Any = None, config: Any = None) -> Dict[str, Any]:
    """Return structured readiness for the local embedding model."""
    from app.core.config import settings as default_settings
    from app.ingestion.store import inspect_local_embedding_cache

    cfg = config or default_settings
    model_name = getattr(cfg, 'embedding_model', 'intfloat/multilingual-e5-small')
    device = getattr(cfg, 'embedding_device', 'cpu')

    warmup_state: Optional[Dict[str, Any]] = None
    if app is not None and hasattr(app, 'state'):
        warmup_state = getattr(app.state, 'embedding_warmup', None)
    if warmup_state is None:
        try:
            from app.main import app as main_app
            warmup_state = getattr(main_app.state, 'embedding_warmup', None)
        except Exception:
            warmup_state = None

    cache_info = inspect_local_embedding_cache(model_name)
    warmup_status = warmup_state.get('status') if isinstance(warmup_state, dict) else None

    if cache_info.get('loaded_in_memory') or warmup_status == 'ready':
        return {
            'ready': True,
            'status': 'ready',
            'model': model_name,
            'device': device,
            'loaded_in_memory': True,
            'provisioned': bool(cache_info.get('provisioned')),
            'resolved_source': cache_info.get('resolved_source'),
            'error': None,
        }

    if warmup_status == 'loading':
        return {
            'ready': bool(cache_info.get('available')),
            'status': 'loading',
            'model': model_name,
            'device': device,
            'loaded_in_memory': False,
            'provisioned': bool(cache_info.get('provisioned')),
            'resolved_source': cache_info.get('resolved_source'),
            'error': None,
        }

    if warmup_status == 'failed':
        err = warmup_state.get('error') if isinstance(warmup_state, dict) else None
        return {
            'ready': False,
            'status': 'missing',
            'model': model_name,
            'device': device,
            'loaded_in_memory': False,
            'provisioned': bool(cache_info.get('provisioned')),
            'resolved_source': cache_info.get('resolved_source'),
            'error': err or f"Local embedding model '{model_name}' is not available in the local cache.",
        }

    if cache_info.get('available'):
        return {
            'ready': True,
            'status': 'ready',
            'model': model_name,
            'device': device,
            'loaded_in_memory': bool(cache_info.get('loaded_in_memory')),
            'provisioned': bool(cache_info.get('provisioned')),
            'resolved_source': cache_info.get('resolved_source'),
            'error': None,
        }

    return {
        'ready': False,
        'status': 'missing',
        'model': model_name,
        'device': device,
        'loaded_in_memory': False,
        'provisioned': False,
        'resolved_source': cache_info.get('resolved_source'),
        'error': f"Local embedding model '{model_name}' was not found in the local cache or provisioned assets.",
    }


def ensure_embedding_ready(app: Any = None, config: Any = None, *, local_only: bool = False) -> Dict[str, Any]:
    """Synchronously verify or warm the local embedding model and update app state."""
    from app.core.config import settings as default_settings
    from app.ingestion.store import _get_global_embedder

    cfg = config or default_settings
    model_name = getattr(cfg, 'embedding_model', 'intfloat/multilingual-e5-small')
    target_app = app
    if target_app is None:
        try:
            from app.main import app as main_app
            target_app = main_app
        except Exception:
            target_app = None

    start = time.monotonic()
    try:
        embedder = _get_global_embedder(model_name, local_only=local_only)
        prefix = 'query: ' if 'e5' in model_name.lower() else ''
        embedder.encode([prefix + 'warmup'], normalize_embeddings=True)
        seconds = round(time.monotonic() - start, 2)
        if target_app is not None and hasattr(target_app, 'state'):
            target_app.state.embedding_warmup = {'status': 'ready', 'seconds': seconds, 'error': None}
        return get_embedding_readiness(target_app, cfg)
    except Exception as exc:
        seconds = round(time.monotonic() - start, 2)
        if target_app is not None and hasattr(target_app, 'state'):
            target_app.state.embedding_warmup = {'status': 'failed', 'seconds': seconds, 'error': str(exc)}
        res = get_embedding_readiness(target_app, cfg)
        res['ready'] = False
        res['status'] = 'missing'
        res['error'] = str(exc)
        return res

