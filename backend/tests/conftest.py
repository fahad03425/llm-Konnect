import sys
import os
import pytest

backend_dir = os.path.abspath(os.path.dirname(os.path.dirname(__file__)))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)


@pytest.fixture(autouse=True)
def _isolate_offline_llm_mode_for_tests(monkeypatch):
    """Ensure unit tests default to Offline Mode regardless of saved local workspace settings.

    Tests that explicitly exercise Online Cloud Mode (e.g. test_online_llm_mode.py,
    test_online_dynamic_reporting.py) patch `llm.is_online_mode` or swap `llm._online`
    directly inside the test.
    """
    try:
        from app.core.llm import llm
        online_mgr = getattr(llm, "_online", None)
        if online_mgr is not None:
            monkeypatch.setattr(online_mgr, "is_online", lambda: False)
    except Exception:
        pass
