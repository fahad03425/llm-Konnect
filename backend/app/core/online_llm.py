"""Online Cloud LLM Provider Manager (OpenAI-Compatible Universal Client).

Supports Google Gemini (AI Studio), Groq, OpenRouter, OpenAI, and any custom
OpenAI-compatible endpoint while keeping offline Ollama paths completely intact.
API keys saved through the UI are encrypted at rest with the existing AES-256-GCM
vault (`app.security.crypto`). Keys may also be supplied via environment variables
or `backend/.env`.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Dict, Generator, List, Optional, Tuple

import httpx

from app.core.config import BACKEND_ROOT, settings
from app.security.crypto import decrypt_string, encrypt_string

logger = logging.getLogger(__name__)


ONLINE_PROVIDERS: Dict[str, Dict[str, Any]] = {
    "gemini": {
        "id": "gemini",
        "label": "Google Gemini (AI Studio)",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "default_model": "gemini-3.1-flash-lite",
        "models": [
            "gemini-3.1-flash-lite",
            "gemini-3-flash-preview",
            "gemini-3.1-pro-preview",
            "gemini-flash-latest",
        ],
        "env_vars": ("KONNECT_GEMINI_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY"),
        "docs_url": "https://aistudio.google.com/apikey",
    },
    "groq": {
        "id": "groq",
        "label": "Groq (Ultra-Fast)",
        "base_url": "https://api.groq.com/openai/v1",
        "default_model": "qwen/qwen3.8-27b",
        "models": [
            "qwen/qwen3.8-27b",
            "openai/gpt-oss-120b",
            "openai/gpt-oss-20b",
        ],
        "env_vars": ("KONNECT_GROQ_API_KEY", "GROQ_API_KEY"),
        "docs_url": "https://console.groq.com/keys",
    },
    "openrouter": {
        "id": "openrouter",
        "label": "OpenRouter",
        "base_url": "https://openrouter.ai/api/v1",
        "default_model": "meta-llama/llama-3.3-70b-instruct:free",
        "models": [
            "meta-llama/llama-3.3-70b-instruct:free",
            "google/gemma-3-27b-it:free",
            "qwen/qwen3-235b-a22b:free",
            "deepseek/deepseek-r1-0528:free",
        ],
        "env_vars": ("KONNECT_OPENROUTER_API_KEY", "OPENROUTER_API_KEY"),
        "docs_url": "https://openrouter.ai/keys",
    },
    "openai": {
        "id": "openai",
        "label": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "default_model": "gpt-4o-mini",
        "models": [
            "gpt-4o-mini",
            "gpt-4.1-mini",
            "gpt-4.1",
            "gpt-4o",
        ],
        "env_vars": ("KONNECT_OPENAI_API_KEY", "OPENAI_API_KEY"),
        "docs_url": "https://platform.openai.com/api-keys",
    },
    "custom": {
        "id": "custom",
        "label": "Custom OpenAI-Compatible",
        "base_url": "",
        "default_model": "",
        "models": [],
        "env_vars": ("KONNECT_ONLINE_API_KEY", "OPENAI_API_KEY"),
        "docs_url": "",
    },
}

VALID_MODES = ("offline", "online")

# PII patterns chosen to avoid false positives on ISO dates, invoice IDs, or PKR currency amounts.
_RE_CNIC = re.compile(r"\b\d{5}-\d{7}-\d\b")
_RE_EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_RE_PK_MOBILE = re.compile(r"(?<!\d)(?:\+92|0092|0)3\d{2}[-\s]?\d{7}(?!\d)")
_RE_PK_LANDLINE = re.compile(r"(?<!\d)0(?:21|42|51|61|71|81|91|41|52|55|48)[-\s]?\d{7,8}(?!\d)")
_RE_INTL_PHONE = re.compile(r"(?<!\d)\+\d{1,3}[-\s]?\(?\d{2,4}\)?[-\s]?\d{3,4}[-\s]?\d{3,4}(?!\d)")
_RE_IBAN = re.compile(r"\bPK\d{2}[A-Z]{4}\d{16}\b", re.IGNORECASE)


def redact_pii_text(text: str) -> str:
    """Mask CNIC numbers, emails, phone numbers, and IBANs before cloud egress."""
    if not text or not isinstance(text, str):
        return text
    out = _RE_CNIC.sub("[REDACTED_CNIC]", text)
    out = _RE_EMAIL.sub("[REDACTED_EMAIL]", out)
    out = _RE_PK_MOBILE.sub("[REDACTED_PHONE]", out)
    out = _RE_PK_LANDLINE.sub("[REDACTED_PHONE]", out)
    out = _RE_INTL_PHONE.sub("[REDACTED_PHONE]", out)
    out = _RE_IBAN.sub("[REDACTED_IBAN]", out)
    return out


def redact_pii_messages(messages: List[Dict[str, str]]) -> List[Dict[str, str]]:
    """Return a copy of chat messages with PII masked in message content."""
    redacted: List[Dict[str, str]] = []
    for msg in messages:
        if not isinstance(msg, dict):
            redacted.append(msg)
            continue
        content = msg.get("content")
        if isinstance(content, str):
            redacted.append({**msg, "content": redact_pii_text(content)})
        else:
            redacted.append(dict(msg))
    return redacted


def _mask_key(key: Optional[str]) -> Optional[str]:
    if not key:
        return None
    clean = key.strip()
    if len(clean) <= 6:
        return "••••"
    return f"••••{clean[-4:]}"


def _read_dotenv_vars() -> Dict[str, str]:
    """Parse KEY=VALUE pairs from backend/.env and backend/asaan-pilot.env without mutating os.environ."""
    result: Dict[str, str] = {}
    for candidate in (BACKEND_ROOT / "asaan-pilot.env", BACKEND_ROOT / ".env"):
        if not candidate.is_file():
            continue
        try:
            for raw_line in candidate.read_text(encoding="utf-8", errors="ignore").splitlines():
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip()
                v = v.strip().strip('"').strip("'")
                if k and v:
                    result[k] = v
        except OSError:
            continue
    return result


def _format_http_error(provider_label: str, status_code: int, body_text: str, model: str) -> str:
    detail = ""
    try:
        parsed = json.loads(body_text)
        err = parsed.get("error")
        if isinstance(err, dict):
            detail = str(err.get("message") or err.get("code") or "")
        elif isinstance(err, str):
            detail = err
    except Exception:
        detail = (body_text or "").strip()[:240]

    if status_code == 401:
        return f"{provider_label} authentication failed (401). Please check your API key. {detail}".strip()
    if status_code in (402, 403):
        return f"{provider_label} access denied or quota/credits exhausted ({status_code}). {detail}".strip()
    if status_code == 404:
        return f"{provider_label} model '{model}' or endpoint was not found (404). {detail}".strip()
    if status_code == 429:
        return f"{provider_label} rate limit exceeded (429). Wait a moment or switch provider/model. {detail}".strip()
    return f"{provider_label} API error ({status_code}): {detail or 'Unexpected response'}"


class OnlineLLMManager:
    """Manages online provider config, encrypted API keys, and OpenAI-compatible inference."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._state: Dict[str, Any] = self._load_state()

    @staticmethod
    def _settings_path() -> Path:
        base = Path(settings.storage_dir)
        if not base.is_absolute():
            base = Path(__file__).resolve().parents[3] / base
        return base / "online_llm_settings.json"

    @staticmethod
    def _default_state() -> Dict[str, Any]:
        initial_mode = str(getattr(settings, "llm_mode", "offline") or "offline").strip().lower()
        if initial_mode not in VALID_MODES:
            initial_mode = "offline"
        return {
            "mode": initial_mode,
            "provider": "gemini",
            "model": ONLINE_PROVIDERS["gemini"]["default_model"],
            "base_url": "",
            "provider_models": {},
            "provider_base_urls": {},
            "fallback_to_local": True,
            "pii_redaction": True,
            "privacy_acknowledged": False,
            "api_keys": {},  # provider_id -> encrypted string ("enc:...")
        }

    def _load_state(self) -> Dict[str, Any]:
        state = self._default_state()
        path = self._settings_path()
        try:
            if path.is_file():
                raw = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    mode = str(raw.get("mode", state["mode"])).strip().lower()
                    if mode in VALID_MODES:
                        state["mode"] = mode
                    provider = str(raw.get("provider", state["provider"])).strip().lower()
                    if provider in ONLINE_PROVIDERS:
                        state["provider"] = provider
                    if isinstance(raw.get("model"), str) and raw["model"].strip():
                        state["model"] = raw["model"].strip()
                    else:
                        state["model"] = ONLINE_PROVIDERS[state["provider"]]["default_model"]
                    if isinstance(raw.get("base_url"), str):
                        state["base_url"] = raw["base_url"].strip()
                    if isinstance(raw.get("provider_models"), dict):
                        state["provider_models"] = {
                            str(k).strip().lower(): str(v).strip()
                            for k, v in raw["provider_models"].items()
                            if isinstance(k, str) and isinstance(v, str) and v.strip()
                        }
                    if isinstance(raw.get("provider_base_urls"), dict):
                        state["provider_base_urls"] = {
                            str(k).strip().lower(): str(v).strip()
                            for k, v in raw["provider_base_urls"].items()
                            if isinstance(k, str) and isinstance(v, str) and v.strip()
                        }
                    state["fallback_to_local"] = bool(raw.get("fallback_to_local", True))
                    state["pii_redaction"] = bool(raw.get("pii_redaction", True))
                    state["privacy_acknowledged"] = bool(raw.get("privacy_acknowledged", False))
                    if isinstance(raw.get("api_keys"), dict):
                        state["api_keys"] = {
                            str(k): str(v)
                            for k, v in raw["api_keys"].items()
                            if isinstance(k, str) and isinstance(v, str) and v.strip()
                        }
        except Exception as exc:
            logger.warning("Failed to read online LLM settings from %s: %s", path, exc)
        # Keep per-provider maps in sync with the primary provider/model/base_url
        if state["provider"] not in state["provider_models"] and state["model"]:
            state["provider_models"][state["provider"]] = state["model"]
        if state["provider"] not in state["provider_base_urls"] and state["base_url"]:
            state["provider_base_urls"][state["provider"]] = state["base_url"]
        return state

    def _save_state_locked(self) -> None:
        path = self._settings_path()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(self._state, indent=2), encoding="utf-8")
        except Exception as exc:
            logger.warning("Failed to persist online LLM settings to %s: %s", path, exc)

    @property
    def mode(self) -> str:
        with self._lock:
            return str(self._state.get("mode", "offline"))

    def is_online(self) -> bool:
        return self.mode == "online"

    def get_active_model(self) -> str:
        with self._lock:
            provider = self._state.get("provider", "gemini")
            model = str(self._state.get("model") or "").strip()
            return model or ONLINE_PROVIDERS.get(provider, {}).get("default_model", "")

    def get_provider(self) -> str:
        with self._lock:
            return str(self._state.get("provider", "gemini"))

    def should_fallback_to_local(self) -> bool:
        with self._lock:
            return bool(self._state.get("fallback_to_local", False))

    def _resolve_api_key_for_provider(self, provider: str) -> Tuple[Optional[str], str]:
        """Return (plaintext_key, source) where source is 'vault', 'env', or 'none'."""
        encrypted = self._state.get("api_keys", {}).get(provider)
        if encrypted:
            try:
                plain = decrypt_string(encrypted, allow_passthrough=True)
                if plain and plain.strip():
                    return plain.strip(), "vault"
            except Exception as exc:
                logger.warning("Could not decrypt saved API key for provider %s: %s", provider, exc)

        spec = ONLINE_PROVIDERS.get(provider, {})
        env_vars = spec.get("env_vars", ())
        dotenv_vars = _read_dotenv_vars()

        # Check pydantic settings fields, then os.environ, then .env files
        settings_attr = {
            "gemini": "gemini_api_key",
            "groq": "groq_api_key",
            "openrouter": "openrouter_api_key",
            "openai": "openai_api_key",
            "custom": "online_api_key",
        }.get(provider)
        if settings_attr:
            val = getattr(settings, settings_attr, None)
            if isinstance(val, str) and val.strip():
                return val.strip(), "env"

        for var_name in env_vars:
            val = os.environ.get(var_name) or dotenv_vars.get(var_name)
            if val and val.strip():
                return val.strip(), "env"

        return None, "none"

    def _resolve_endpoint(
        self,
        provider: Optional[str] = None,
        model: Optional[str] = None,
        base_url: Optional[str] = None,
        api_key: Optional[str] = None,
    ) -> Tuple[str, str, str, str, str]:
        """Resolve (provider_id, provider_label, effective_base_url, effective_model, effective_api_key)."""
        with self._lock:
            saved_provider = (self._state.get("provider") or "gemini").strip().lower()
            eff_provider = (provider or saved_provider).strip().lower()
            if eff_provider not in ONLINE_PROVIDERS:
                raise ValueError(f"Unsupported online provider '{eff_provider}'.")
            spec = ONLINE_PROVIDERS[eff_provider]
            same_provider = eff_provider == saved_provider
            saved_provider_model = (self._state.get("provider_models") or {}).get(eff_provider)
            saved_provider_base_url = (self._state.get("provider_base_urls") or {}).get(eff_provider)
            eff_model = (
                model
                or saved_provider_model
                or (self._state.get("model") if same_provider else None)
                or spec["default_model"]
                or ""
            ).strip()
            eff_base_url = (
                base_url
                if base_url is not None and base_url.strip()
                else (
                    saved_provider_base_url
                    or (self._state.get("base_url") if same_provider else "")
                    or spec["base_url"]
                    or ""
                )
            ).strip().rstrip("/")
            if api_key is not None and api_key.strip():
                eff_key = api_key.strip()
            else:
                eff_key, _ = self._resolve_api_key_for_provider(eff_provider)

        if not eff_base_url:
            raise ValueError(f"Base URL is required for provider '{spec['label']}'.")
        if not eff_model:
            raise ValueError(f"Model name is required for provider '{spec['label']}'.")
        if not eff_key:
            raise ValueError(
                f"No API key configured for {spec['label']}. Add it in Settings or backend/.env."
            )
        return eff_provider, spec["label"], eff_base_url, eff_model, eff_key

    def get_public_config(self) -> Dict[str, Any]:
        """Return safe, frontend-ready configuration without exposing raw secrets."""
        with self._lock:
            provider = self._state.get("provider", "gemini")
            spec = ONLINE_PROVIDERS.get(provider, ONLINE_PROVIDERS["gemini"])
            active_key, active_source = self._resolve_api_key_for_provider(provider)
            effective_base_url = (self._state.get("base_url") or spec["base_url"] or "").strip()
            active_model = str(self._state.get("model") or spec["default_model"] or "").strip()

            provider_models = self._state.get("provider_models") or {}
            provider_base_urls = self._state.get("provider_base_urls") or {}
            providers_out: List[Dict[str, Any]] = []
            any_fallback_ready = False
            for pid, pspec in ONLINE_PROVIDERS.items():
                pkey, psource = self._resolve_api_key_for_provider(pid)
                p_selected_model = (
                    provider_models.get(pid)
                    or (active_model if pid == provider else "")
                    or pspec["default_model"]
                    or ""
                ).strip()
                p_custom_base = (
                    provider_base_urls.get(pid)
                    or (self._state.get("base_url", "") if pid == provider else "")
                ).strip()
                p_eff_base = (p_custom_base or pspec["base_url"] or "").strip()
                if pid in ("groq", "gemini", provider) and pkey and p_selected_model and p_eff_base:
                    any_fallback_ready = True
                providers_out.append({
                    "id": pid,
                    "label": pspec["label"],
                    "base_url": pspec["base_url"],
                    "default_model": pspec["default_model"],
                    "selected_model": p_selected_model,
                    "custom_base_url": p_custom_base,
                    "models": list(pspec["models"]),
                    "docs_url": pspec.get("docs_url", ""),
                    "api_key_configured": bool(pkey),
                    "api_key_source": psource,
                    "api_key_hint": _mask_key(pkey),
                })

            ready = bool((active_key and active_model and effective_base_url) or any_fallback_ready)
            return {
                "mode": self._state.get("mode", "offline"),
                "provider": provider,
                "provider_label": spec["label"],
                "model": active_model,
                "base_url": self._state.get("base_url", ""),
                "effective_base_url": effective_base_url,
                "api_key_configured": bool(active_key),
                "api_key_source": active_source,
                "api_key_hint": _mask_key(active_key),
                "fallback_to_local": bool(self._state.get("fallback_to_local", False)),
                "pii_redaction": bool(self._state.get("pii_redaction", True)),
                "privacy_acknowledged": bool(self._state.get("privacy_acknowledged", False)),
                "ready": ready,
                "providers": providers_out,
            }

    def set_mode(self, mode: str, privacy_acknowledged: Optional[bool] = None) -> Dict[str, Any]:
        clean_mode = str(mode or "").strip().lower()
        if clean_mode not in VALID_MODES:
            raise ValueError(f"Invalid mode '{mode}'. Must be 'offline' or 'online'.")

        with self._lock:
            if clean_mode == "online":
                ack = (
                    bool(privacy_acknowledged)
                    if privacy_acknowledged is not None
                    else bool(self._state.get("privacy_acknowledged", False))
                )
                if not ack:
                    raise ValueError(
                        "Privacy acknowledgement is required before enabling Online Mode."
                    )
                self._state["privacy_acknowledged"] = True
            self._state["mode"] = clean_mode
            self._save_state_locked()
        return self.get_public_config()

    def update_config(
        self,
        *,
        provider: Optional[str] = None,
        model: Optional[str] = None,
        base_url: Optional[str] = None,
        api_key: Optional[str] = None,
        clear_api_key: bool = False,
        fallback_to_local: Optional[bool] = None,
        pii_redaction: Optional[bool] = None,
        privacy_acknowledged: Optional[bool] = None,
    ) -> Dict[str, Any]:
        with self._lock:
            target_provider = self._state.get("provider", "gemini")
            if provider is not None:
                clean_provider = provider.strip().lower()
                if clean_provider not in ONLINE_PROVIDERS:
                    raise ValueError(f"Unsupported provider '{provider}'.")
                if clean_provider != target_provider:
                    target_provider = clean_provider
                    self._state["provider"] = clean_provider
                    # Restore saved per-provider model/base_url or fall back to provider default
                    if model is None:
                        saved_m = (self._state.get("provider_models") or {}).get(clean_provider)
                        self._state["model"] = saved_m or ONLINE_PROVIDERS[clean_provider]["default_model"]
                    if base_url is None:
                        saved_b = (self._state.get("provider_base_urls") or {}).get(clean_provider, "")
                        self._state["base_url"] = saved_b

            if model is not None:
                clean_model = model.strip()
                self._state["model"] = clean_model
                if clean_model:
                    self._state.setdefault("provider_models", {})[target_provider] = clean_model
            if base_url is not None:
                clean_base = base_url.strip()
                self._state["base_url"] = clean_base
                if clean_base:
                    self._state.setdefault("provider_base_urls", {})[target_provider] = clean_base
                else:
                    self._state.setdefault("provider_base_urls", {}).pop(target_provider, None)
            if fallback_to_local is not None:
                self._state["fallback_to_local"] = bool(fallback_to_local)
            if pii_redaction is not None:
                self._state["pii_redaction"] = bool(pii_redaction)
            if privacy_acknowledged is not None:
                self._state["privacy_acknowledged"] = bool(privacy_acknowledged)

            if clear_api_key:
                self._state.setdefault("api_keys", {}).pop(target_provider, None)
            elif api_key is not None and api_key.strip():
                self._state.setdefault("api_keys", {})[target_provider] = encrypt_string(
                    api_key.strip()
                )

            self._save_state_locked()
        return self.get_public_config()

    def _build_headers(self, provider: str, api_key: str) -> Dict[str, str]:
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": "LLM-Konnect/1.0",
        }
        if provider == "openrouter":
            headers["HTTP-Referer"] = "https://github.com/fahad03425/llm-Konnect"
            headers["X-Title"] = "LLM-Konnect"
        return headers

    def _build_payload(
        self,
        model: str,
        messages: List[Dict[str, str]],
        options: Optional[Dict[str, Any]] = None,
        format: Optional[Any] = None,
        stream: bool = False,
    ) -> Dict[str, Any]:
        with self._lock:
            do_redact = bool(self._state.get("pii_redaction", True))
        clean_messages = redact_pii_messages(messages) if do_redact else messages

        opts = options or {}
        temperature = opts.get("temperature", settings.llm_temperature)
        raw_max = opts.get("max_tokens", opts.get("num_predict"))
        max_tokens = int(raw_max) if isinstance(raw_max, (int, float)) and raw_max > 0 else 1024
        # Ensure cloud models aren't artificially choked by tiny local-CPU defaults when generating prose/SQL
        if max_tokens < 256 and raw_max is None:
            max_tokens = 1024

        payload: Dict[str, Any] = {
            "model": model,
            "messages": clean_messages,
            "temperature": float(temperature),
            "max_tokens": max_tokens,
            "stream": stream,
        }
        if "top_p" in opts and isinstance(opts["top_p"], (int, float)):
            payload["top_p"] = float(opts["top_p"])

        if format == "json":
            payload["response_format"] = {"type": "json_object"}
        elif isinstance(format, dict):
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": "structured_response",
                    "schema": format,
                },
            }
        return payload

    def get_fallback_providers(self) -> List[str]:
        """Return ordered online provider chain: Groq first, Gemini second, plus custom/selected provider if configured."""
        chain: List[str] = ["groq", "gemini"]
        with self._lock:
            saved_provider = str(self._state.get("provider") or "").strip().lower()
            if saved_provider and saved_provider not in chain and saved_provider in ONLINE_PROVIDERS:
                key, _ = self._resolve_api_key_for_provider(saved_provider)
                if key:
                    chain.append(saved_provider)
        return chain

    def _chat_single(
        self,
        messages: List[Dict[str, str]],
        options: Optional[Dict[str, Any]] = None,
        model: Optional[str] = None,
        format: Optional[Any] = None,
        provider: Optional[str] = None,
    ) -> str:
        eff_provider, label, base_url, active_model, api_key = self._resolve_endpoint(
            provider=provider,
            model=model,
        )
        url = f"{base_url}/chat/completions"
        headers = self._build_headers(eff_provider, api_key)
        payload = self._build_payload(active_model, messages, options=options, format=format, stream=False)
        timeout = float(getattr(settings, "online_timeout_sec", 60.0) or 60.0)

        started = time.perf_counter()
        try:
            with httpx.Client(timeout=httpx.Timeout(timeout, connect=10.0)) as client:
                resp = client.post(url, headers=headers, json=payload)
                # Some OpenAI-compatible endpoints don't support json_schema; retry cleanly with json_object
                if resp.status_code == 400 and "response_format" in payload:
                    fallback_payload = dict(payload)
                    if payload["response_format"].get("type") == "json_schema":
                        fallback_payload["response_format"] = {"type": "json_object"}
                    else:
                        fallback_payload.pop("response_format", None)
                    resp = client.post(url, headers=headers, json=fallback_payload)
        except httpx.TimeoutException as exc:
            raise RuntimeError(f"{label} request timed out after {timeout:.0f}s.") from exc
        except httpx.HTTPError as exc:
            raise RuntimeError(f"Cannot reach {label} ({base_url}): {exc}") from exc

        if resp.status_code >= 400:
            raise RuntimeError(_format_http_error(label, resp.status_code, resp.text, active_model))

        data = resp.json()
        choices = data.get("choices") or []
        if not choices:
            raise RuntimeError(f"{label} returned an empty response for model '{active_model}'.")
        message = choices[0].get("message") or {}
        content = message.get("content") or ""
        usage = data.get("usage") or {}
        logger.info(
            "online_inference_timing operation=chat provider=%s model=%s total_s=%.3f prompt_tokens=%s output_tokens=%s",
            eff_provider,
            active_model,
            time.perf_counter() - started,
            usage.get("prompt_tokens"),
            usage.get("completion_tokens"),
        )
        return str(content)

    def chat(
        self,
        messages: List[Dict[str, str]],
        options: Optional[Dict[str, Any]] = None,
        model: Optional[str] = None,
        format: Optional[Any] = None,
        provider: Optional[str] = None,
    ) -> str:
        if provider is not None:
            return self._chat_single(
                messages=messages,
                options=options,
                model=model,
                format=format,
                provider=provider,
            )

        errors: List[str] = []
        for idx, candidate in enumerate(self.get_fallback_providers()):
            try:
                return self._chat_single(
                    messages=messages,
                    options=options,
                    model=model if idx == 0 else None,
                    format=format,
                    provider=candidate,
                )
            except Exception as exc:
                logger.warning("Online LLM chat attempt failed for provider '%s': %s", candidate, exc)
                errors.append(f"{candidate}: {exc}")

        raise RuntimeError("Online LLM fallback chain failed (" + "; ".join(errors) + ")")

    def _chat_stream_single(
        self,
        messages: List[Dict[str, str]],
        options: Optional[Dict[str, Any]] = None,
        model: Optional[str] = None,
        provider: Optional[str] = None,
    ) -> Generator[str, None, None]:
        eff_provider, label, base_url, active_model, api_key = self._resolve_endpoint(
            provider=provider,
            model=model,
        )
        url = f"{base_url}/chat/completions"
        headers = self._build_headers(eff_provider, api_key)
        payload = self._build_payload(active_model, messages, options=options, format=None, stream=True)
        timeout = float(getattr(settings, "online_timeout_sec", 60.0) or 60.0)

        started = time.perf_counter()
        try:
            with httpx.Client(timeout=httpx.Timeout(timeout, connect=10.0)) as client:
                with client.stream("POST", url, headers=headers, json=payload) as resp:
                    if resp.status_code >= 400:
                        body = resp.read().decode("utf-8", errors="ignore")
                        raise RuntimeError(_format_http_error(label, resp.status_code, body, active_model))

                    for raw_line in resp.iter_lines():
                        if not raw_line:
                            continue
                        line = raw_line.strip()
                        if not line.startswith("data:"):
                            continue
                        data_str = line[5:].strip()
                        if not data_str or data_str == "[DONE]":
                            if data_str == "[DONE]":
                                break
                            continue
                        try:
                            chunk = json.loads(data_str)
                        except ValueError:
                            continue
                        choices = chunk.get("choices") or []
                        if not choices:
                            continue
                        delta = choices[0].get("delta") or {}
                        token = delta.get("content")
                        if token:
                            yield str(token)
        except RuntimeError:
            raise
        except httpx.TimeoutException as exc:
            raise RuntimeError(f"{label} stream timed out after {timeout:.0f}s.") from exc
        except httpx.HTTPError as exc:
            raise RuntimeError(f"Cannot reach {label} ({base_url}): {exc}") from exc
        finally:
            logger.info(
                "online_inference_timing operation=chat_stream provider=%s model=%s total_s=%.3f",
                eff_provider,
                active_model,
                time.perf_counter() - started,
            )

    def chat_stream(
        self,
        messages: List[Dict[str, str]],
        options: Optional[Dict[str, Any]] = None,
        model: Optional[str] = None,
        provider: Optional[str] = None,
    ) -> Generator[str, None, None]:
        if provider is not None:
            yield from self._chat_stream_single(
                messages=messages,
                options=options,
                model=model,
                provider=provider,
            )
            return

        errors: List[str] = []
        for idx, candidate in enumerate(self.get_fallback_providers()):
            emitted_any = False
            try:
                for token in self._chat_stream_single(
                    messages=messages,
                    options=options,
                    model=model if idx == 0 else None,
                    provider=candidate,
                ):
                    emitted_any = True
                    yield token
                return
            except Exception as exc:
                if emitted_any:
                    raise
                logger.warning("Online LLM stream attempt failed for provider '%s': %s", candidate, exc)
                errors.append(f"{candidate}: {exc}")

        raise RuntimeError("Online LLM fallback chain failed (" + "; ".join(errors) + ")")

    def test_connection(
        self,
        *,
        provider: Optional[str] = None,
        model: Optional[str] = None,
        base_url: Optional[str] = None,
        api_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        started = time.perf_counter()
        try:
            eff_provider, label, eff_base_url, eff_model, eff_key = self._resolve_endpoint(
                provider=provider,
                model=model,
                base_url=base_url,
                api_key=api_key,
            )
            url = f"{eff_base_url}/chat/completions"
            headers = self._build_headers(eff_provider, eff_key)
            payload = {
                "model": eff_model,
                "messages": [{"role": "user", "content": "Reply with OK."}],
                "max_tokens": 64,
                "temperature": 0,
            }
            with httpx.Client(timeout=httpx.Timeout(20.0, connect=8.0)) as client:
                resp = client.post(url, headers=headers, json=payload)
            latency_ms = round((time.perf_counter() - started) * 1000, 1)
            if resp.status_code >= 400:
                return {
                    "ok": False,
                    "provider": eff_provider,
                    "provider_label": label,
                    "model": eff_model,
                    "latency_ms": latency_ms,
                    "error": _format_http_error(label, resp.status_code, resp.text, eff_model),
                }
            data = resp.json()
            reply = (((data.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()
            return {
                "ok": True,
                "provider": eff_provider,
                "provider_label": label,
                "model": eff_model,
                "latency_ms": latency_ms,
                "reply": reply,
                "error": None,
            }
        except Exception as exc:
            return {
                "ok": False,
                "provider": provider or self.get_provider(),
                "model": model or self.get_active_model(),
                "latency_ms": round((time.perf_counter() - started) * 1000, 1),
                "error": str(exc),
            }
