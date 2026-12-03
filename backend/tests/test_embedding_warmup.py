import threading
from types import SimpleNamespace
from app.core.embedding_warmup import start_embedding_warmup


def test_warmup_is_background_and_reuses_shared_local_loader(monkeypatch):
    from app.ingestion import store
    release = threading.Event()
    entered = threading.Event()
    calls = []
    def load(model, *, local_only):
        calls.append((model, local_only))
        entered.set()
        assert release.wait(3)
        return SimpleNamespace(encode=lambda texts, **kw: calls.append(texts))
    monkeypatch.setattr(store, '_get_global_embedder', load)
    app = SimpleNamespace(state=SimpleNamespace())
    config = SimpleNamespace(embedding_prewarm_enabled=True, embedding_model='e5-test', embedding_device='cpu')
    worker = start_embedding_warmup(app, config)
    try:
        assert entered.wait(2)
        assert app.state.embedding_warmup['status'] == 'loading'
        assert worker.is_alive()
    finally:
        release.set()
        worker.join(3)
    assert app.state.embedding_warmup['status'] == 'ready'
    assert calls == [('e5-test', True), ['query: warmup']]


def test_failed_warmup_does_not_crash_startup(monkeypatch):
    from app.ingestion import store
    def fail(*a, **kw):
        raise OSError('cache missing')
    monkeypatch.setattr(store, '_get_global_embedder', fail)
    app = SimpleNamespace(state=SimpleNamespace())
    worker = start_embedding_warmup(app, SimpleNamespace(embedding_prewarm_enabled=True, embedding_model='missing', embedding_device='cpu'))
    worker.join(3)
    assert app.state.embedding_warmup['status'] == 'failed'
