"""Unit & integration tests for Online Cloud LLM Mode & Offline Isolation."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx
import pytest

from app.core.config import settings
from app.core.llm import LLMService
from app.core.online_llm import (
    ONLINE_PROVIDERS,
    OnlineLLMManager,
    redact_pii_messages,
    redact_pii_text,
)


def _make_manager(tmp_path: Path) -> OnlineLLMManager:
    with patch.object(settings, "storage_dir", str(tmp_path)):
        mgr = OnlineLLMManager()
    return mgr


def test_default_mode_is_offline_and_requires_privacy_consent(tmp_path: Path):
    with patch.object(settings, "storage_dir", str(tmp_path)):
        mgr = OnlineLLMManager()
        assert mgr.mode == "offline"
        assert mgr.is_online() is False

        with pytest.raises(ValueError, match="Privacy acknowledgement"):
            mgr.set_mode("online")

        cfg = mgr.set_mode("online", privacy_acknowledged=True)
        assert cfg["mode"] == "online"
        assert cfg["privacy_acknowledged"] is True

        # Switch back to offline cleanly
        cfg2 = mgr.set_mode("offline")
        assert cfg2["mode"] == "offline"


def test_api_key_is_encrypted_at_rest_and_never_returned_in_plaintext(tmp_path: Path):
    secret = "sk-test-super-secret-key-987654"
    with patch.object(settings, "storage_dir", str(tmp_path)):
        mgr = OnlineLLMManager()
        pub = mgr.update_config(provider="gemini", model="gemini-2.5-flash", api_key=secret)

        assert pub["api_key_configured"] is True
        assert pub["api_key_source"] == "vault"
        assert pub["api_key_hint"] == "••••7654"
        assert secret not in json.dumps(pub)

        raw_file = (tmp_path / "online_llm_settings.json").read_text(encoding="utf-8")
        assert secret not in raw_file
        assert "enc:" in raw_file

        # Decrypts accurately internally
        resolved, source = mgr._resolve_api_key_for_provider("gemini")
        assert resolved == secret
        assert source == "vault"


def test_pii_redaction_preserves_financial_metrics_and_dates():
    text = (
        "Customer Ali (CNIC 35202-1234567-1, phone +92 300 1234567, 0321-7654321, "
        "email ali@example.com) paid PKR 59,495,608.03 on 2026-03-15 for INV-20260315."
    )
    redacted = redact_pii_text(text)
    assert "35202-1234567-1" not in redacted
    assert "+92 300 1234567" not in redacted
    assert "0321-7654321" not in redacted
    assert "ali@example.com" not in redacted
    assert "[REDACTED_CNIC]" in redacted
    assert "[REDACTED_PHONE]" in redacted
    assert "[REDACTED_EMAIL]" in redacted
    # Financial figures, dates, and invoice IDs must remain intact
    assert "PKR 59,495,608.03" in redacted
    assert "2026-03-15" in redacted
    assert "INV-20260315" in redacted

    msgs = redact_pii_messages([{"role": "user", "content": text}])
    assert "[REDACTED_CNIC]" in msgs[0]["content"]


def test_online_chat_and_stream_dispatch_and_offline_isolation(tmp_path: Path):
    with patch.object(settings, "storage_dir", str(tmp_path)):
        svc = LLMService()
        assert svc.is_online_mode() is False

        # Enable online mode with Groq preset
        svc.update_online_config(provider="groq", model="llama-3.3-70b-versatile", api_key="gsk_test_12345678")
        svc.set_mode("online", privacy_acknowledged=True)
        assert svc.is_online_mode() is True
        assert svc.resolve_chat_model("roman_urdu", domain="pharmacy") == "llama-3.3-70b-versatile"

        # Mock non-streaming chat response
        fake_resp = MagicMock()
        fake_resp.status_code = 200
        fake_resp.json.return_value = {
            "choices": [{"message": {"content": "Total sales are PKR 125,000."}}],
            "usage": {"prompt_tokens": 20, "completion_tokens": 10},
        }
        mock_client = MagicMock()
        mock_client.__enter__.return_value = mock_client
        mock_client.post.return_value = fake_resp

        with patch("app.core.online_llm.httpx.Client", return_value=mock_client):
            out = svc.chat([{"role": "user", "content": "Aaj ki sale?"}], format="json")
            assert out == "Total sales are PKR 125,000."
            called_url = mock_client.post.call_args[0][0]
            assert called_url == f"{ONLINE_PROVIDERS['groq']['base_url']}/chat/completions"

        # Mock streaming SSE response
        sse_lines = [
            'data: {"choices":[{"delta":{"content":"Hello "}}]}',
            'data: {"choices":[{"delta":{"content":"world!"}}]}',
            "data: [DONE]",
        ]
        stream_resp = MagicMock()
        stream_resp.status_code = 200
        stream_resp.iter_lines.return_value = iter(sse_lines)
        stream_ctx = MagicMock()
        stream_ctx.__enter__.return_value = stream_resp
        mock_stream_client = MagicMock()
        mock_stream_client.__enter__.return_value = mock_stream_client
        mock_stream_client.stream.return_value = stream_ctx

        with patch("app.core.online_llm.httpx.Client", return_value=mock_stream_client):
            tokens = list(svc.chat_stream([{"role": "user", "content": "Hi"}]))
            assert "".join(tokens) == "Hello world!"


def test_online_fallback_to_local_when_enabled(tmp_path: Path):
    with patch.object(settings, "storage_dir", str(tmp_path)):
        svc = LLMService()
        svc.update_online_config(
            provider="gemini",
            model="gemini-2.5-flash",
            api_key="AIza_test_key_1234",
            fallback_to_local=True,
        )
        svc.set_mode("online", privacy_acknowledged=True)

        fake_ollama = MagicMock()
        fake_ollama.list.return_value = {"models": [{"model": "qwen2.5:3b"}]}
        fake_ollama.chat.return_value = {"message": {"content": "Local fallback answer"}}

        with (
            patch("app.core.online_llm.httpx.Client", side_effect=httpx.ConnectError("offline")),
            patch.object(svc, "_get_client", return_value=fake_ollama),
        ):
            svc.model = "qwen2.5:3b"
            result = svc.chat([{"role": "user", "content": "Hello"}])
            assert result == "Local fallback answer"


def test_security_status_reflects_online_vs_offline_mode(tmp_path: Path):
    from app.api.security import get_security_status
    from app.core.llm import llm as global_llm

    orig_online = global_llm._online
    try:
        with patch.object(settings, "storage_dir", str(tmp_path)):
            global_llm._online = OnlineLLMManager()
            offline_status = get_security_status()
            assert offline_status.never_leaves_machine is True

            global_llm._online.set_mode("online", privacy_acknowledged=True)
            online_status = get_security_status()
            assert online_status.never_leaves_machine is False
            assert "Online Cloud LLM mode active" in online_status.status_summary
    finally:
        global_llm._online = orig_online


def test_resolve_endpoint_uses_target_provider_defaults_when_switching(tmp_path: Path):
    with patch.object(settings, "storage_dir", str(tmp_path)):
        mgr = OnlineLLMManager()
        mgr.update_config(provider="gemini", model="gemini-3.1-flash-lite", api_key="AIza_test_key_1234")
        mgr.update_config(provider="groq", model="qwen/qwen3.8-27b", api_key="gsk_test_key_5678")
        # Active provider is groq; resolving gemini without explicit model must use gemini default, not groq's model
        prov, _, base_url, model, key = mgr._resolve_endpoint(provider="gemini")
        assert prov == "gemini"
        assert base_url == ONLINE_PROVIDERS["gemini"]["base_url"]
        assert model == ONLINE_PROVIDERS["gemini"]["default_model"]
        assert key == "AIza_test_key_1234"


def test_dynamic_sql_routes_to_online_llm_when_online_mode_enabled(tmp_path: Path):
    from app.analytics import dynamic_sql_analyst
    from app.core.llm import llm as global_llm

    orig_online = global_llm._online
    try:
        with patch.object(settings, "storage_dir", str(tmp_path)):
            global_llm._online = OnlineLLMManager()
            global_llm._online.update_config(provider="groq", model="qwen/qwen3.8-27b", api_key="gsk_test_key_5678")
            global_llm._online.set_mode("online", privacy_acknowledged=True)

            with patch.object(global_llm, "generate", return_value="SELECT 1;") as mock_gen:
                out = dynamic_sql_analyst._call_ollama("Write SQL", model="qwen/qwen3.8-27b", num_predict=200)
                assert out == "SELECT 1;"
                mock_gen.assert_called_once()
    finally:
        global_llm._online = orig_online


def test_offline_mode_never_calls_online_client(tmp_path: Path):
    with patch.object(settings, "storage_dir", str(tmp_path)):
        svc = LLMService()
        svc.update_online_config(provider="groq", model="qwen/qwen3.8-27b", api_key="gsk_test_key_5678")
        assert svc.is_online_mode() is False

        fake_ollama = MagicMock()
        fake_ollama.list.return_value = {"models": [{"model": "qwen2.5:3b"}]}
        fake_ollama.chat.return_value = {"message": {"content": "Offline local answer"}}

        with (
            patch("app.core.online_llm.httpx.Client", side_effect=AssertionError("Online API must not be called in offline mode")),
            patch.object(svc, "_get_client", return_value=fake_ollama),
        ):
            svc.model = "qwen2.5:3b"
            assert svc.chat([{"role": "user", "content": "Hello"}]) == "Offline local answer"
            assert svc.generate("Hello") == "Offline local answer"


def test_online_router_single_pass_decisions_and_offline_bypass(tmp_path: Path):
    from app.core.llm import llm as global_llm
    from app.core.online_router import route_and_answer_online

    orig_online = global_llm._online
    try:
        with patch.object(settings, "storage_dir", str(tmp_path)):
            global_llm._online = OnlineLLMManager()
            # Offline mode must immediately return None without calling LLM
            assert route_and_answer_online("best suppliers?", domain="pharmacy", file_ids=None, source_files=None) is None

            global_llm._online.update_config(provider="groq", model="qwen/qwen3.8-27b", api_key="gsk_test_key_5678")
            global_llm._online.set_mode("online", privacy_acknowledged=True)

            with patch.object(global_llm, "chat", return_value='{"action": "chat", "sql": "", "answer": "I can analyze sales and stock."}'):
                res = route_and_answer_online("what can you answer?", domain="pharmacy", file_ids=None, source_files=None)
                assert res is not None
                assert res["action"] == "chat"
                assert "sales and stock" in res["answer"]

            with patch.object(global_llm, "chat", return_value='{"action": "clarify", "sql": "", "answer": "Pick a metric"}'):
                res = route_and_answer_online("best suppliers?", domain="pharmacy", file_ids=None, source_files=None)
                assert res is not None
                assert res["action"] == "clarify"
                assert res["values"]["status"] == "needs_clarification"

            with patch.object(global_llm, "chat", return_value='{"action": "rag", "sql": "", "answer": ""}'):
                res = route_and_answer_online("what is the return policy?", domain="pharmacy", file_ids=None, source_files=None)
                assert res is None
    finally:
        global_llm._online = orig_online
