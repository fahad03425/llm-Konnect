"""Module 6.1 — Local LLM Inference Module.
Manages the locally running language model through Ollama.
Handles hardware detection, model pulling, loading and unloading, model switching,
and provides a single internal model-agnostic inference interface.
"""

import os
import csv
import io
import re
import subprocess
import json
import tempfile
import threading
import sys
import logging
from pathlib import Path
from typing import Any, Dict, Generator, List, Optional
from app.core.config import settings

logger = logging.getLogger(__name__)


class LLMService:
    def __init__(self):
        # Local model defaults from config
        self.model = self._read_saved_model() or settings.llm_model
        settings.llm_model = self.model
        self.host = settings.ollama_host
        self._cached_hw: Optional[Dict[str, Any]] = None
        self._model_lock = threading.Lock()
        self._local_override = threading.local()
        from app.core.online_llm import OnlineLLMManager
        self._online = OnlineLLMManager()

    # =========================================================================
    # Inference Mode (Offline Local Ollama vs. Online Cloud API)
    # =========================================================================
    def is_online_mode(self) -> bool:
        if getattr(self._local_override, "depth", 0) > 0:
            return False
        return self._online.is_online()

    def temporary_offline_mode(self):
        """Context manager to temporarily force offline inference on the current thread (used during automatic fallback)."""
        from contextlib import contextmanager

        @contextmanager
        def _ctx():
            self._local_override.depth = getattr(self._local_override, "depth", 0) + 1
            try:
                yield
            finally:
                self._local_override.depth = max(0, getattr(self._local_override, "depth", 1) - 1)

        return _ctx()

    def online_only_scope(self):
        """Context manager that prevents silent Ollama fallback inside LLMService.chat so callers can trigger full offline pipeline fallback."""
        from contextlib import contextmanager

        @contextmanager
        def _ctx():
            self._local_override.online_only_depth = getattr(self._local_override, "online_only_depth", 0) + 1
            try:
                yield
            finally:
                self._local_override.online_only_depth = max(0, getattr(self._local_override, "online_only_depth", 1) - 1)

        return _ctx()

    def get_mode(self) -> str:
        return self._online.mode

    def get_active_online_model(self) -> str:
        return self._online.get_active_model()

    def get_online_config(self) -> Dict[str, Any]:
        return self._online.get_public_config()

    def set_mode(self, mode: str, privacy_acknowledged: Optional[bool] = None) -> Dict[str, Any]:
        return self._online.set_mode(mode, privacy_acknowledged=privacy_acknowledged)

    def update_online_config(self, **kwargs: Any) -> Dict[str, Any]:
        return self._online.update_config(**kwargs)

    def test_online_connection(self, **kwargs: Any) -> Dict[str, Any]:
        return self._online.test_connection(**kwargs)

    @staticmethod
    def _model_settings_path() -> Path:
        base = Path(settings.storage_dir)
        if not base.is_absolute():
            base = Path(__file__).resolve().parents[3] / base
        return base / "model_settings.json"

    @classmethod
    def _read_saved_model(cls) -> Optional[str]:
        try:
            value = json.loads(cls._model_settings_path().read_text(encoding="utf-8")).get("active_model")
            return value.strip() if isinstance(value, str) and value.strip() else None
        except (OSError, ValueError, TypeError, AttributeError):
            return None

    @classmethod
    def find_ollama_executable(cls) -> Optional[str]:
        """Find path to local or provisioned Ollama executable if installed."""
        import shutil
        from app.core.config import PROJECT_ROOT

        explicit = getattr(settings, "ollama_executable_path", None) or os.environ.get("KONNECT_OLLAMA_EXE") or os.environ.get("KONNECT_OLLAMA_EXECUTABLE_PATH")
        if explicit:
            explicit_path = Path(explicit).expanduser()
            if not explicit_path.is_absolute():
                explicit_path = (PROJECT_ROOT / explicit_path).resolve()
            if explicit_path.is_file():
                return str(explicit_path)

        bin_name = "ollama.exe" if sys.platform == "win32" else "ollama"
        provisioned_candidates = [
            PROJECT_ROOT / "vendor" / "ollama" / bin_name,
            PROJECT_ROOT / "runtime" / "ollama" / bin_name,
            PROJECT_ROOT / "desktop" / "src-tauri" / "binaries" / bin_name,
            PROJECT_ROOT / "data" / "runtime" / "ollama" / bin_name,
        ]
        for cand in provisioned_candidates:
            if cand.is_file():
                return str(cand.resolve())

        found = shutil.which("ollama")
        if found and Path(found).is_file():
            return str(found)

        candidates = []
        if sys.platform == "win32":
            local_appdata = os.environ.get("LOCALAPPDATA", "")
            prog_files = os.environ.get("ProgramFiles", "")
            prog_files_x86 = os.environ.get("ProgramFiles(x86)", "")
            user_profile = os.environ.get("USERPROFILE", "")

            candidates.extend([
                Path(local_appdata) / "Programs" / "Ollama" / "ollama.exe" if local_appdata else None,
                Path(prog_files) / "Ollama" / "ollama.exe" if prog_files else None,
                Path(prog_files_x86) / "Ollama" / "ollama.exe" if prog_files_x86 else None,
                Path(user_profile) / "AppData" / "Local" / "Programs" / "Ollama" / "ollama.exe" if user_profile else None,
            ])
        else:
            candidates.extend([
                Path("/usr/local/bin/ollama"),
                Path("/usr/bin/ollama"),
                Path(Path.home() / ".ollama" / "bin" / "ollama"),
            ])

        for c in candidates:
            if c and c.is_file():
                return str(c)
        return None

    @classmethod
    def resolve_ollama_models_dir(cls) -> Optional[str]:
        """Resolve a configured or provisioned Ollama models directory if present."""
        from app.core.config import PROJECT_ROOT

        explicit = getattr(settings, "ollama_models_dir", None) or os.environ.get("KONNECT_OLLAMA_MODELS_DIR") or os.environ.get("OLLAMA_MODELS")
        if explicit:
            p = Path(explicit).expanduser()
            if not p.is_absolute():
                p = (PROJECT_ROOT / p).resolve()
            if p.is_dir():
                return str(p)

        for cand in (
            PROJECT_ROOT / "data" / "models" / "ollama",
            PROJECT_ROOT / "vendor" / "models" / "ollama",
        ):
            try:
                if cand.is_dir() and any(cand.iterdir()):
                    return str(cand.resolve())
            except OSError:
                continue
        return None

    def is_ollama_alive(self, timeout: float = 1.0) -> bool:
        """Check if Ollama server responds on configured host."""
        import urllib.request
        try:
            url = self.host.rstrip("/") + "/api/tags"
            req = urllib.request.Request(url, headers={"User-Agent": "LLM-Konnect"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.status == 200
        except Exception:
            return False

    def ensure_ollama_running(self, wait_timeout: float = 6.0) -> bool:
        """
        Check if Ollama is running. If not, attempt to launch it as a background process
        and wait until it is ready.
        """
        if self.is_ollama_alive(timeout=0.8):
            return True

        # Only auto-launch if host points to localhost / loopback
        parsed_host = self.host.lower()
        if not ("127.0.0.1" in parsed_host or "localhost" in parsed_host or "::1" in parsed_host):
            return False

        ollama_exe = self.find_ollama_executable()
        if not ollama_exe:
            print("[Ollama] Autostart notice: ollama executable not found in PATH or standard installation paths.")
            return False

        try:
            print(f"[Ollama] Starting local Ollama server from {ollama_exe}...")
            creationflags = 0
            if sys.platform == "win32":
                creationflags = subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0x08000000

            env = os.environ.copy()
            models_dir = self.resolve_ollama_models_dir()
            if models_dir and not env.get("OLLAMA_MODELS"):
                env["OLLAMA_MODELS"] = models_dir

            subprocess.Popen(
                [ollama_exe, "serve"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
                env=env,
                creationflags=creationflags,
                close_fds=True if sys.platform != "win32" else False,
            )
        except Exception as e:
            print(f"[Ollama] Failed to launch Ollama process: {e}")
            return False

        # Poll until responsive or timeout
        import time
        start_time = time.time()
        while time.time() - start_time < wait_timeout:
            time.sleep(0.5)
            if self.is_ollama_alive(timeout=0.5):
                print("[Ollama] Local Ollama server is now running and responsive.")
                return True

        return self.is_ollama_alive(timeout=0.5)

    def _get_client(self):
        try:
            import ollama
            import httpx
            return ollama.Client(
                host=self.host,
                timeout=httpx.Timeout(120.0, connect=5.0),
                trust_env=False,
            )
        except ImportError:
            raise ImportError("Please install ollama package: pip install ollama")

    # =========================================================================
    # Hardware Detection & Profile Recommendation
    # =========================================================================
    @staticmethod
    def _build_hardware_explanations(hw_info: Dict[str, Any]) -> Dict[str, str]:
        """Build plain-language hardware summary and recommendation explanation."""
        cpu_cores = hw_info.get("cpu_cores") or 4
        ram_mb = hw_info.get("ram_mb")
        avail_ram_mb = hw_info.get("available_ram_mb")
        gpu_available = bool(hw_info.get("gpu_available"))
        gpu_name = hw_info.get("gpu_name") or "Integrated / CPU"
        vram_mb = hw_info.get("vram_mb") or 0
        avail_vram_mb = hw_info.get("available_vram_mb")
        profile = hw_info.get("recommended_profile") or "cpu_lightweight"
        models = hw_info.get("recommended_models") or ["phi4-mini"]
        primary = models[0] if models else "phi4-mini"

        ram_part = (
            f"{round(ram_mb / 1024, 1)} GB system RAM ({round(avail_ram_mb / 1024, 1)} GB free)"
            if ram_mb and avail_ram_mb is not None
            else (f"{round(ram_mb / 1024, 1)} GB system RAM" if ram_mb else "system RAM")
        )

        if gpu_available and vram_mb > 0:
            vram_gb = round(vram_mb / 1024, 1)
            vram_free_str = f" ({round(avail_vram_mb / 1024, 1)} GB free)" if avail_vram_mb is not None else ""
            hardware_summary = f"{gpu_name} with {vram_gb} GB VRAM{vram_free_str}, {cpu_cores} CPU cores, and {ram_part}."
        elif gpu_available:
            hardware_summary = f"{gpu_name}, {cpu_cores} CPU cores, and {ram_part}."
        else:
            hardware_summary = f"No dedicated GPU detected — running on {cpu_cores} CPU cores with {ram_part}."

        if profile == "gpu_heavy":
            reason = (
                f"Your GPU has {round(vram_mb / 1024, 1)} GB of VRAM, which easily supports larger 14B–7B models. "
                f"We recommend {primary} for the highest reasoning quality and fast GPU-accelerated responses."
            )
        elif profile == "gpu_standard":
            reason = (
                f"Your GPU has {round(vram_mb / 1024, 1)} GB of VRAM, which is ideal for 7B–8B parameter models. "
                f"We recommend {primary} for strong business analysis and grounded report writing without exhausting memory."
            )
        elif profile == "gpu_budget":
            vram_desc = f"{round(vram_mb / 1024, 1)} GB of VRAM" if vram_mb > 0 else "unified/entry GPU memory"
            reason = (
                f"Your GPU ({gpu_name}) has {vram_desc}. "
                f"We recommend {primary} because compact 3B-class models fit comfortably into available GPU memory for fast responses without slowing down your computer."
            )
        else:
            reason = (
                f"No dedicated GPU was detected ({cpu_cores} CPU cores, {ram_part}). "
                f"We recommend {primary} because it is specifically optimized to run smoothly on processor threads and standard system memory."
            )

        return {
            "primary_recommendation": primary,
            "hardware_summary": hardware_summary,
            "recommendation_reason": reason,
        }

    def detect_hardware(self, force_refresh: bool = False) -> Dict[str, Any]:
        """
        Detect system hardware (GPU availability, VRAM, CPU cores) to recommend
        optimal local models (e.g. Phi-4-mini / lightweight models for CPU/low-VRAM,
        Qwen 2.5 / Mistral for GPU-enabled machines).
        """
        if self._cached_hw and not force_refresh:
            return self._cached_hw

        cpu_cores = os.cpu_count() or 4
        hw_info: Dict[str, Any] = {
            "gpu_available": False,
            "gpu_name": None,
            "vram_mb": 0,
            "cpu_cores": cpu_cores,
            "device_type": "cpu",
            "recommended_profile": "cpu_lightweight",
            "recommended_models": ["phi4-mini", "phi3:mini", "llama3.2:3b", "qwen2.5:3b", "qwen2.5:1.5b"],
        }

        # 1. Try PyTorch CUDA if installed
        try:
            import torch
            if torch.cuda.is_available():
                hw_info["gpu_available"] = True
                hw_info["gpu_name"] = torch.cuda.get_device_name(0)
                hw_info["vram_mb"] = int(torch.cuda.get_device_properties(0).total_memory / (1024 * 1024))
        except Exception:
            pass

        # Metal uses unified memory; keep recommendations in the small-model tier.
        if not hw_info["gpu_available"] and sys.platform == "darwin":
            try:
                if torch.backends.mps.is_available():
                    hw_info["gpu_available"] = True
                    hw_info["gpu_name"] = "Apple Metal (unified memory)"
            except (NameError, AttributeError):
                pass

        # 2. Try nvidia-smi if torch CUDA wasn't available
        if not hw_info["gpu_available"]:
            try:
                out = subprocess.check_output(
                    ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
                    text=True,
                    timeout=2,
                    stderr=subprocess.DEVNULL
                )
                devices = [(row[0].strip(), int(row[1].strip()))
                           for row in csv.reader(io.StringIO(out)) if len(row) >= 2]
                if devices:
                    name, memory = max(devices, key=lambda device: device[1])
                    hw_info["gpu_available"] = True
                    hw_info["gpu_name"] = name
                    hw_info["vram_mb"] = memory
            except Exception:
                pass

        # Windows AMD/Intel adapters may be usable by Ollama without PyTorch CUDA.
        # AdapterRAM is advisory and can be capped by Windows; never use it to
        # promote a model to a larger tier than the reported capacity.
        if not hw_info["gpu_available"] and sys.platform == "win32":
            try:
                output = subprocess.check_output(
                    ["powershell", "-NoProfile", "-Command",
                     "Get-CimInstance Win32_VideoController | Select-Object Name,AdapterRAM | ConvertTo-Json -Compress"],
                    text=True, timeout=2, stderr=subprocess.DEVNULL,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
                adapters = json.loads(output)
                if isinstance(adapters, dict):
                    adapters = [adapters]
                adapters = [adapter for adapter in adapters
                            if any(vendor in adapter.get("Name", "").lower()
                                   for vendor in ("amd", "radeon", "intel", "nvidia"))]
                if adapters:
                    adapter = max(adapters, key=lambda item: item.get("AdapterRAM") or 0)
                    hw_info["gpu_available"] = True
                    hw_info["gpu_name"] = adapter["Name"]
                    hw_info["vram_mb"] = int((adapter.get("AdapterRAM") or 0) / (1024 * 1024))
            except (OSError, ValueError, TypeError, subprocess.SubprocessError):
                pass

        # Determine recommendations based on VRAM / device type
        if hw_info["gpu_available"]:
            vram = hw_info["vram_mb"]
            hw_info["device_type"] = "gpu"
            if vram >= 12000:
                hw_info["recommended_profile"] = "gpu_heavy"
                hw_info["recommended_models"] = ["qwen2.5:14b", "qwen2.5:7b", "mistral:7b", "llama3.1:8b"]
            elif vram >= 5500:
                hw_info["recommended_profile"] = "gpu_standard"
                hw_info["recommended_models"] = ["qwen2.5:7b", "mistral:7b", "llama3.1:8b", "phi4-mini"]
            else:
                hw_info["recommended_profile"] = "gpu_budget"
                hw_info["recommended_models"] = ["qwen2.5:3b", "phi4-mini", "llama3.2:3b", "gemma2:2b"]
        else:
            hw_info["device_type"] = "cpu"
            hw_info["recommended_profile"] = "cpu_lightweight"
            hw_info["recommended_models"] = ["phi4-mini", "phi3:mini", "llama3.2:3b", "qwen2.5:3b", "qwen2.5:1.5b"]

        # Resource readings are advisory; Ollama controls actual device offloading.
        hw_info["ram_mb"] = None
        hw_info["available_ram_mb"] = None
        hw_info["available_vram_mb"] = None
        try:
            import psutil
            memory = psutil.virtual_memory()
            hw_info["ram_mb"] = int(memory.total / (1024 * 1024))
            hw_info["available_ram_mb"] = int(memory.available / (1024 * 1024))
        except (ImportError, OSError):
            if sys.platform == "win32":
                try:
                    import ctypes

                    class _MEMORYSTATUSEX(ctypes.Structure):
                        _fields_ = [
                            ("dwLength", ctypes.c_ulong),
                            ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong),
                            ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong),
                            ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong),
                            ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                        ]

                    stat = _MEMORYSTATUSEX()
                    stat.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
                    if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                        hw_info["ram_mb"] = int(stat.ullTotalPhys / (1024 * 1024))
                        hw_info["available_ram_mb"] = int(stat.ullAvailPhys / (1024 * 1024))
                except Exception:
                    pass
        if hw_info["gpu_available"]:
            try:
                rows = csv.reader(io.StringIO(subprocess.check_output(
                    ["nvidia-smi", "--query-gpu=name,memory.free", "--format=csv,noheader,nounits"],
                    text=True, timeout=2, stderr=subprocess.DEVNULL)))
                hw_info["available_vram_mb"] = next(
                    int(row[1].strip()) for row in rows
                    if len(row) >= 2 and row[0].strip() == hw_info["gpu_name"])
            except (OSError, ValueError, StopIteration, subprocess.SubprocessError):
                pass
        hw_info["recommendations_advisory"] = True
        hw_info.update(self._build_hardware_explanations(hw_info))
        self._cached_hw = hw_info
        return hw_info

    # =========================================================================
    # Model Resolution & Discovery
    # =========================================================================
    _EMBEDDING_ONLY_PREFIXES = (
        "nomic-embed",
        "mxbai-embed",
        "all-minilm",
        "bge-",
        "snowflake-arctic-embed",
        "paraphrase-",
        "multilingual-e5",
        "text-embedding-",
        "embed:",
    )

    @classmethod
    def is_compatible_chat_model(
        cls,
        model_name: str,
        *,
        domain: Optional[str] = None,
        capabilities: Optional[List[str]] = None,
    ) -> bool:
        """Return True if model_name is a chat/completion model compatible with the given domain."""
        if not model_name or not str(model_name).strip():
            return False
        lower = str(model_name).strip().casefold()
        if capabilities is not None and "completion" not in capabilities:
            return False
        if any(lower.startswith(prefix) or f"/{prefix}" in lower for prefix in cls._EMBEDDING_ONLY_PREFIXES):
            return False
        base_name = lower.split(":")[0]
        if base_name.endswith("-embed") or base_name == "embed":
            return False
        if str(domain or "").strip().casefold() == "ecommerce" and lower.startswith("pharmacy-planner-"):
            return False
        return True

    @staticmethod
    def _installed_names(client) -> List[str]:
        response = client.list()
        models = response.models if hasattr(response, "models") else response.get("models", [])
        return [name for item in models
                if (name := (item.get("model") or item.get("name") if isinstance(item, dict)
                             else getattr(item, "model", None) or getattr(item, "name", None)))]

    @staticmethod
    def _match_model(target: str, installed: List[str]) -> Optional[str]:
        """Respect tags; an untagged name uses Ollama's :latest alias only."""
        canonical = target if ":" in target else target + ":latest"
        for name in installed:
            if name == target or name == canonical:
                return name
        # A size tag may have an explicit quantization/instruct suffix.
        if ":" in target:
            return next((name for name in installed if name.startswith(target + "-")), None)
        return None

    def _resolve_model(
        self,
        client,
        override_model: Optional[str] = None,
        *,
        installed: Optional[List[str]] = None,
        active_model: Optional[str] = None,
        domain: Optional[str] = None,
    ) -> str:
        target = override_model or active_model or self.model
        if installed is None:
            installed = self._installed_names(client)
        compatible = [name for name in installed if self.is_compatible_chat_model(name, domain=domain)]
        matched = self._match_model(target, compatible)
        if matched:
            return matched
        if override_model:
            if self._match_model(target, installed) and not self.is_compatible_chat_model(target, domain=domain):
                raise ValueError(f"Model '{target}' does not support text completion for this domain.")
            raise ValueError(f"Model '{target}' is not installed. Download it first.")
        # Only fallback to recommended tags, never to an arbitrary larger family member.
        for preference in self.detect_hardware().get("recommended_models", []):
            matched = self._match_model(preference, compatible)
            if matched:
                return matched
        raise ValueError(f"Model '{target}' is not installed and no recommended model is available. Download a suggested model.")

    def resolve_chat_model(
        self,
        language: Optional[str] = None,
        *,
        domain: Optional[str] = None,
        active_model: Optional[str] = None,
        installed: Optional[List[str]] = None,
    ) -> str:
        """Keep language policy here and use the selected model when the preference is absent."""
        if self.is_online_mode():
            return active_model or self.get_active_online_model()
        client = self._get_client()
        if installed is None:
            installed = self._installed_names(client)
        installed = [name for name in installed if self.is_compatible_chat_model(name, domain=domain)]
        if domain == "ecommerce" and not installed:
            raise ValueError("Install a local chat model to summarize e-commerce records.")
        if language in ("roman_urdu", "urdu_script"):
            preferred = self._match_model("llama3.2:3b", installed)
            if preferred:
                return preferred
        return self._resolve_model(client, installed=installed, active_model=active_model, domain=domain)

    def get_status(self, installed: Optional[List[str]] = None) -> Dict[str, Any]:
        """Connectivity is independent of whether any models have been downloaded."""
        try:
            client = self._get_client()
            if installed is None:
                installed = self._installed_names(client)
            try:
                resolved = self._resolve_model(client, installed=installed)
            except ValueError:
                resolved = None
            return {"available": True, "resolved_model": resolved, "error": None}
        except Exception as exc:
            return {"available": False, "resolved_model": None, "error": str(exc)}

    @staticmethod
    def _clean_output(text: str) -> str:
        """Strip internal reasoning blocks like <think>...</think> if emitted by the model."""
        if not text:
            return ""
        if "</think>" in text:
            text = text.split("</think>")[-1]
        if "<think>" in text:
            text = text.split("<think>")[0]
        text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL)
        text = re.sub(r"\n+Computed Values:\s*\n.*", "", text, flags=re.DOTALL | re.IGNORECASE)
        return text.strip()

    def _get_default_options(self, custom_opts: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        num_threads = max(4, min(16, os.cpu_count() or 6))
        opts: Dict[str, Any] = {
            "temperature": settings.llm_temperature,
            "num_predict": settings.llm_num_predict,
            "num_ctx": 1536,
            "num_thread": num_threads,
            "top_k": 20,
            "top_p": 0.85,
        }
        if custom_opts:
            opts.update(custom_opts)
        return opts

    @staticmethod
    def _log_inference_timing(operation: str, model: str, response: Any) -> None:
        """Log Ollama's own load, prompt-evaluation, and generation timings."""
        def metric(name: str) -> Optional[float]:
            value = response.get(name) if isinstance(response, dict) else getattr(response, name, None)
            return round(float(value) / 1_000_000_000, 3) if isinstance(value, (int, float)) else None

        logger.info(
            "ollama_inference_timing operation=%s model=%s total_s=%s load_s=%s prompt_eval_s=%s "
            "generation_s=%s prompt_tokens=%s output_tokens=%s",
            operation, model, metric("total_duration"), metric("load_duration"),
            metric("prompt_eval_duration"), metric("eval_duration"),
            response.get("prompt_eval_count") if isinstance(response, dict) else getattr(response, "prompt_eval_count", None),
            response.get("eval_count") if isinstance(response, dict) else getattr(response, "eval_count", None),
        )

    # =========================================================================
    # Model Management (List, Detailed Info, Active Model, Delete)
    # =========================================================================
    def list_installed_models(self) -> List[str]:
        """List all installed local model names in Ollama."""
        try:
            return self._installed_names(self._get_client())
        except Exception as exc:
            raise RuntimeError(f"Cannot list Ollama models: {exc}") from exc

    def list_installed_models_detailed(self) -> List[Dict[str, Any]]:
        """List installed models with size, parameter count, family, quantization, and in-memory loaded status."""
        try:
            client = self._get_client()
            res = client.list()
            running_map: Dict[str, Dict[str, Any]] = {}
            try:
                if hasattr(client, "ps"):
                    ps_res = client.ps()
                    ps_list = getattr(ps_res, "models", None) or (ps_res.get("models") if isinstance(ps_res, dict) else [])
                    if isinstance(ps_list, list):
                        for rm in ps_list:
                            rname = getattr(rm, "model", None) or getattr(rm, "name", None) or (rm.get("model") or rm.get("name") if isinstance(rm, dict) else None)
                            if rname:
                                svram = getattr(rm, "size_vram", None) or (rm.get("size_vram") if isinstance(rm, dict) else 0)
                                ssize = getattr(rm, "size", None) or (rm.get("size") if isinstance(rm, dict) else 0)
                                running_map[str(rname)] = {
                                    "size_bytes": ssize,
                                    "size_vram_bytes": svram,
                                    "size_vram_mb": round(svram / (1024**2), 1) if svram else 0,
                                }
            except Exception:
                running_map = {}

            items = []
            models_list = getattr(res, "models", None) or (res.get("models") if isinstance(res, dict) else [])
            running_names = list(running_map.keys())
            for m in models_list:
                name = getattr(m, "model", None) or getattr(m, "name", None) or (m.get("model") or m.get("name") if isinstance(m, dict) else str(m))
                size = getattr(m, "size", None) or (m.get("size") if isinstance(m, dict) else 0)
                modified_at = getattr(m, "modified_at", None) or (m.get("modified_at") if isinstance(m, dict) else "")
                details = getattr(m, "details", None) or (m.get("details") if isinstance(m, dict) else {})

                detail_dict = {}
                if details:
                    if hasattr(details, "family"):
                        detail_dict["family"] = getattr(details, "family", "")
                        detail_dict["parameter_size"] = getattr(details, "parameter_size", "")
                        detail_dict["quantization_level"] = getattr(details, "quantization_level", "")
                    elif isinstance(details, dict):
                        detail_dict = details

                matched_running = self._match_model(name, running_names) if running_names else None
                run_info = running_map.get(matched_running) if matched_running else None

                items.append({
                    "name": name,
                    "size_bytes": size,
                    "size_gb": round(size / (1024**3), 2) if size else 0,
                    "modified_at": str(modified_at),
                    "details": detail_dict,
                    "is_active": name == self.model or self._match_model(self.model, [name]) == name,
                    "is_downloaded": True,
                    "is_loaded": bool(matched_running),
                    "loaded_vram_mb": run_info["size_vram_mb"] if run_info else 0,
                    "is_compatible_chat": self.is_compatible_chat_model(name),
                })
            return items
        except Exception as exc:
            raise RuntimeError(f"Cannot list Ollama models: {exc}") from exc

    @staticmethod
    def _is_insufficient_memory_error(exc: Any) -> bool:
        msg = str(exc or "").casefold()
        indicators = (
            "requires more system memory",
            "not enough memory",
            "insufficient memory",
            "out of memory",
            "cuda error: out of memory",
            "unable to allocate",
            "failed to allocate",
            "memory layout cannot be allocated",
            "ggml_gallocr_reserve_n",
            "not enough vram",
            "insufficient vram",
        )
        return any(ind in msg for ind in indicators)

    @classmethod
    def _format_ollama_error(cls, exc: Exception, prefix: str, model_name: Optional[str] = None) -> str:
        raw = str(exc)
        if cls._is_insufficient_memory_error(raw):
            model_ref = f" '{model_name}'" if model_name else ""
            return (
                f"{prefix}: Insufficient memory (RAM/VRAM) for model{model_ref} ({raw}). "
                f"Try unloading running models or selecting a smaller model such as phi4-mini or qwen2.5:1.5b."
            )
        return f"{prefix}: {raw}"

    def set_active_model(self, model_name: str) -> str:
        """Set the active LLM model."""
        model_name = model_name.strip()
        if not model_name:
            raise ValueError("Model name is required")
        client = self._get_client()
        installed = self._installed_names(client)
        matched = self._match_model(model_name, installed)
        if not matched:
            raise ValueError(f"Model '{model_name}' is not installed. Download it first.")
        if not self.is_compatible_chat_model(matched):
            raise ValueError(f"Model '{matched}' does not support text completion.")
        try:
            info = client.show(matched)
            capabilities = info.get("capabilities") if isinstance(info, dict) else getattr(info, "capabilities", None)
            if capabilities and "completion" not in capabilities:
                raise ValueError(f"Model '{matched}' does not support text completion.")
        except ValueError:
            raise
        except Exception as e:
            logger.warning(f"Could not verify capabilities for {matched}: {e}")
        model_name = matched
        with self._model_lock:
            path = self._model_settings_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            try:
                path.write_text(json.dumps({"active_model": model_name}), encoding="utf-8")
            except Exception as e:
                logger.warning(f"Failed to persist model setting to {path}: {e}")
            self.model = model_name
            settings.llm_model = model_name
            return self.model

    def get_model_info(self, model_name: Optional[str] = None) -> Dict[str, Any]:
        """Fetch model parameters and details from Ollama."""
        target_model = model_name or self.model
        client = self._get_client()
        try:
            res = client.show(target_model)
            if hasattr(res, "model_dump"):
                return res.model_dump()
            elif isinstance(res, dict):
                return res
            return {"model": target_model, "details": str(res)}
        except Exception as e:
            raise RuntimeError(f"Failed to fetch info for model '{target_model}': {str(e)}")

    def delete_model(self, model_name: str) -> bool:
        """Delete an installed model from Ollama."""
        client = self._get_client()
        try:
            client.delete(model_name)
            return True
        except Exception as e:
            raise RuntimeError(f"Failed to delete model '{model_name}': {str(e)}")

    # =========================================================================
    # Model Pulling (Streaming & Non-Streaming)
    # =========================================================================
    def pull_model(self, model_name: str) -> Dict[str, Any]:
        """Pull a model from Ollama library synchronously."""
        client = self._get_client()
        try:
            res = client.pull(model=model_name, stream=False)
            return {"status": "success", "model": model_name, "result": str(res)}
        except Exception as e:
            raise RuntimeError(self._format_ollama_error(e, f"Failed to pull model '{model_name}'", model_name))

    def pull_model_stream(self, model_name: str) -> Generator[Dict[str, Any], None, None]:
        """Pull a model from Ollama library yielding progress updates."""
        last_completed = 0
        last_total = 0
        last_percent = 0.0
        last_status = ""
        saw_downloading = False
        try:
            client = self._get_client()
            stream = client.pull(model=model_name, stream=True)
            for chunk in stream:
                if isinstance(chunk, dict):
                    err = chunk.get("error")
                    status = chunk.get("status", "")
                    completed = chunk.get("completed", 0) or 0
                    total = chunk.get("total", 0) or 0
                else:
                    err = getattr(chunk, "error", None)
                    status = getattr(chunk, "status", "")
                    completed = getattr(chunk, "completed", 0) or 0
                    total = getattr(chunk, "total", 0) or 0

                if err:
                    status = f"error: {err}"
                percent = round((completed / total) * 100, 1) if (total and total > 0) else 0.0
                last_completed = completed
                last_total = total
                last_percent = percent
                last_status = str(status)
                if total > 0 and completed < total:
                    saw_downloading = True

                payload: Dict[str, Any] = {
                    "model": model_name,
                    "status": status,
                    "completed": completed,
                    "total": total,
                    "percent": percent,
                }
                if str(status).lower().startswith("error"):
                    payload["interrupted"] = True
                    payload["retryable"] = True
                yield payload
                if str(status).lower().startswith("error"):
                    return

            if saw_downloading and last_status.lower() != "success" and not last_status.lower().startswith("error"):
                yield {
                    "model": model_name,
                    "status": "error: Download interrupted before completion. Please retry.",
                    "completed": last_completed,
                    "total": last_total,
                    "percent": last_percent,
                    "interrupted": True,
                    "retryable": True,
                }
        except Exception as e:
            yield {
                "model": model_name,
                "status": f"error: {str(e)}",
                "completed": last_completed,
                "total": last_total,
                "percent": 0.0,
                "interrupted": True,
                "retryable": True,
            }

    # =========================================================================
    # Model Loading and Unloading (Memory & VRAM Management)
    # =========================================================================
    def load_model(self, model_name: Optional[str] = None, keep_alive: str = "30m") -> Dict[str, Any]:
        """
        Explicitly pre-load a model into VRAM/RAM so subsequent inference is instant.
        """
        client = self._get_client()
        target_model = model_name or self._resolve_model(client)
        try:
            # Trigger load via 0-token ping with keep_alive
            client.generate(model=target_model, prompt="", keep_alive=keep_alive)
            return {
                "status": "loaded",
                "model": target_model,
                "keep_alive": keep_alive
            }
        except Exception as e:
            raise RuntimeError(self._format_ollama_error(e, f"Failed to load model '{target_model}'", target_model))

    def unload_model(self, model_name: Optional[str] = None) -> Dict[str, Any]:
        """
        Explicitly evict/unload a model from VRAM/RAM immediately (releases resources).
        """
        client = self._get_client()
        target_model = model_name or self._resolve_model(client)
        try:
            # Passing keep_alive=0 tells Ollama to immediately unload the model from memory
            client.generate(model=target_model, prompt="", keep_alive=0)
            return {
                "status": "unloaded",
                "model": target_model
            }
        except Exception as e:
            raise RuntimeError(f"Failed to unload model '{target_model}': {str(e)}")

    def get_running_models(self) -> List[Dict[str, Any]]:
        """List all models currently loaded in memory/VRAM."""
        try:
            client = self._get_client()
            if hasattr(client, "ps"):
                res = client.ps()
                items = []
                models_list = getattr(res, "models", None) or (res.get("models") if isinstance(res, dict) else [])
                for m in models_list:
                    name = getattr(m, "model", None) or getattr(m, "name", None) or (m.get("model") or m.get("name") if isinstance(m, dict) else str(m))
                    size_vram = getattr(m, "size_vram", None) or (m.get("size_vram") if isinstance(m, dict) else 0)
                    size = getattr(m, "size", None) or (m.get("size") if isinstance(m, dict) else 0)
                    expires_at = getattr(m, "expires_at", None) or (m.get("expires_at") if isinstance(m, dict) else "")
                    items.append({
                        "name": name,
                        "size_bytes": size,
                        "size_mb": round(size / (1024**2), 1) if size else 0,
                        "size_vram_bytes": size_vram,
                        "size_vram_mb": round(size_vram / (1024**2), 1) if size_vram else 0,
                        "expires_at": str(expires_at)
                    })
                return items
            return []
        except Exception as exc:
            raise RuntimeError(f"Cannot inspect running Ollama models: {exc}") from exc

    # =========================================================================
    # Comprehensive Readiness & First-Run Inspection
    # =========================================================================
    def get_readiness(
        self,
        *,
        domain: Optional[str] = None,
        app: Any = None,
        force_hw_refresh: bool = False,
        installed: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """
        Return a unified readiness report covering:
        1. Ollama runtime availability & executable discovery
        2. Installed & compatible chat model readiness + in-memory loaded state
        3. Local embedding model readiness
        4. Hardware detection & plain-language recommendation explanation
        5. Features that work without a model vs features that still need setup
        """
        from app.core.config import get_default_domain
        from app.core.embedding_warmup import get_embedding_readiness

        effective_domain = (domain or get_default_domain() or "pharmacy").strip().lower()
        hw = self.detect_hardware(force_refresh=force_hw_refresh)
        exe_path = self.find_ollama_executable()
        models_dir = self.resolve_ollama_models_dir()

        ollama_available = False
        ollama_error: Optional[str] = None
        installed_names: List[str] = []
        compatible_models: List[str] = []
        running_models: List[Dict[str, Any]] = []
        loaded_names: List[str] = []
        resolved_model: Optional[str] = None
        chat_error: Optional[str] = None

        try:
            client = self._get_client()
            if installed is not None:
                installed_names = list(installed)
            else:
                installed_names = self._installed_names(client)
            ollama_available = True
        except Exception as exc:
            ollama_available = False
            ollama_error = str(exc)

        if ollama_available:
            compatible_models = [
                name for name in installed_names
                if self.is_compatible_chat_model(name, domain=effective_domain)
            ]
            try:
                running_models = self.get_running_models()
                loaded_names = [m["name"] for m in running_models if m.get("name")]
            except Exception:
                running_models = []
                loaded_names = []

            try:
                resolved_model = self.resolve_chat_model(domain=effective_domain, installed=installed_names)
            except Exception as exc:
                resolved_model = None
                chat_error = str(exc)
        else:
            chat_error = "Ollama runtime is not reachable. Start Ollama or check its installation."

        chat_ready = bool(ollama_available and resolved_model and compatible_models)
        is_active_downloaded = bool(self._match_model(self.model, installed_names)) if ollama_available else False
        is_active_loaded = bool(
            ollama_available and (
                self._match_model(self.model, loaded_names)
                or (resolved_model and self._match_model(resolved_model, loaded_names))
            )
        )

        embedding_info = get_embedding_readiness(app=app)
        embedding_ready = bool(embedding_info.get("ready"))

        features_without_model = [
            "Dashboard KPIs, revenue trends, and deterministic sales forecasts",
            "Connecting and validating CSV, Excel, SQL, and Shopify data sources",
            "Exact record lookups, invoice searches, and deterministic tabular calculations",
            "Verified report KPI tables, anomaly detection, and static charts",
        ]
        features_needing_setup = [
            "Open-ended AI chat narration and multi-record conversational explanations",
            "AI-written executive report narratives (reports use deterministic verified summaries until a chat model is ready)",
        ]
        if not embedding_ready:
            features_needing_setup.append(
                "Semantic vector search across unstructured text notes and reviews (requires local embedding model)"
            )

        online_cfg = self.get_online_config()
        is_online = online_cfg.get("mode") == "online"
        online_ready = bool(online_cfg.get("ready"))

        effective_chat_ready = online_ready if is_online else chat_ready
        effective_overall_ready = bool(online_ready and embedding_ready) if is_online else bool(ollama_available and chat_ready and embedding_ready)

        return {
            "overall_ready": effective_overall_ready,
            "mode": "online" if is_online else "offline",
            "online": online_cfg,
            "domain": effective_domain,
            "ollama": {
                "available": ollama_available,
                "host": self.host,
                "executable_found": bool(exe_path),
                "executable_path": exe_path,
                "models_dir": models_dir,
                "resolved_model": resolved_model,
                "error": ollama_error,
            },
            "chat_model": {
                "ready": effective_chat_ready,
                "active_model": online_cfg.get("model") if is_online else self.model,
                "resolved_model": online_cfg.get("model") if is_online else resolved_model,
                "installed_models": installed_names,
                "compatible_models": compatible_models,
                "running_models": running_models,
                "loaded_models": loaded_names,
                "is_active_downloaded": True if is_online else is_active_downloaded,
                "is_active_loaded": online_ready if is_online else is_active_loaded,
                "recommended_model": hw.get("primary_recommendation") or (hw.get("recommended_models") or ["phi4-mini"])[0],
                "error": (
                    None
                    if effective_chat_ready
                    else (
                        "Configure an API key and model for your selected online provider."
                        if is_online
                        else chat_error
                    )
                ),
            },
            "embeddings": embedding_info,
            "hardware": hw,
            "can_continue_without_model": True,
            "features_available_without_model": features_without_model,
            "features_requiring_setup": features_needing_setup,
        }

    # =========================================================================
    # Model-Agnostic Inference Core (Preserved & Enhanced)
    # =========================================================================
    def generate(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
        keep_alive: Optional[str] = None,
        options: Optional[Dict[str, Any]] = None,
        model: Optional[str] = None,
        domain: Optional[str] = None,
    ) -> str:
        """Non-streaming generation."""
        messages = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})

        if self.is_online_mode():
            try:
                content = self._online.chat(messages=messages, options=options, model=None)
                return self._clean_output(content)
            except Exception as exc:
                logger.warning(
                    "Online LLM generate chain (Groq -> Gemini) failed; automatically falling back to offline model '%s': %s",
                    model or self.model,
                    exc,
                )

        client = self._get_client()
        if domain is not None:
            active_model = self.resolve_chat_model("english", domain=domain, active_model=model) if not self.is_online_mode() else self._resolve_model(client, override_model=model)
        else:
            active_model = self._resolve_model(client, override_model=model)

        opts = self._get_default_options(options)
        kwargs = {
            "model": active_model,
            "messages": messages,
            "options": opts,
            "keep_alive": keep_alive or settings.llm_keep_alive,
        }

        try:
            response = client.chat(**kwargs)
            self._log_inference_timing("chat", active_model, response)
            content = response["message"]["content"]
            return self._clean_output(content)
        except Exception as e:
            raise RuntimeError(self._format_ollama_error(e, "Ollama inference failed", active_model))

    def chat(
        self,
        messages: List[Dict[str, str]],
        keep_alive: Optional[str] = None,
        options: Optional[Dict[str, Any]] = None,
        model: Optional[str] = None,
        format: Optional[Any] = None,
    ) -> str:
        """Non-streaming fast chat."""
        if self.is_online_mode():
            try:
                content = self._online.chat(messages=messages, options=options, model=None, format=format)
                return self._clean_output(content)
            except Exception as exc:
                if getattr(self._local_override, "online_only_depth", 0) > 0:
                    raise RuntimeError(str(exc)) from exc
                logger.warning(
                    "Online LLM chat chain (Groq -> Gemini) failed; automatically falling back to offline model '%s': %s",
                    model or self.model,
                    exc,
                )

        client = self._get_client()
        active_model = self._resolve_model(client, override_model=model)

        opts = self._get_default_options(options)
        kwargs = {
            "model": active_model,
            "messages": messages,
            "options": opts,
            "keep_alive": keep_alive or settings.llm_keep_alive_chat,
        }
        if format is not None:
            kwargs["format"] = format

        try:
            response = client.chat(**kwargs)
            content = response["message"]["content"]
            return self._clean_output(content)
        except Exception as e:
            raise RuntimeError(self._format_ollama_error(e, "Ollama inference failed", active_model))

    def chat_stream(
        self,
        messages: List[Dict[str, str]],
        keep_alive: Optional[str] = None,
        options: Optional[Dict[str, Any]] = None,
        model: Optional[str] = None,
    ) -> Generator[str, None, None]:
        """Streaming chat completion for interactive use."""
        if self.is_online_mode():
            emitted_any = False
            try:
                for token in self._filter_stream(self._online.chat_stream(messages=messages, options=options, model=None)):
                    emitted_any = True
                    yield token
                return
            except Exception as exc:
                if emitted_any:
                    raise RuntimeError(str(exc)) from exc
                logger.warning(
                    "Online LLM chat_stream chain (Groq -> Gemini) failed before first token; automatically falling back to offline model '%s': %s",
                    model or self.model,
                    exc,
                )

        client = self._get_client()
        active_model = self._resolve_model(client, override_model=model)

        opts = self._get_default_options(options)
        kwargs = {
            "model": active_model,
            "messages": messages,
            "stream": True,
            "options": opts,
            "keep_alive": keep_alive or settings.llm_keep_alive_chat,
        }

        try:
            stream = client.chat(**kwargs)
            def content_chunks():
                for chunk in stream:
                    if chunk.get("done"):
                        self._log_inference_timing("chat_stream", active_model, chunk)
                    if "message" in chunk and "content" in chunk["message"]:
                        yield chunk["message"]["content"]

            yield from self._filter_stream(content_chunks())
        except Exception as e:
            raise RuntimeError(self._format_ollama_error(e, "Ollama chat failed", active_model))

    @staticmethod
    def _filter_stream(tokens) -> Generator[str, None, None]:
        """Buffer only possible tag prefixes; preserve ordinary streaming latency."""
        pending = ""
        inside = False
        tags = ("<think>", "</think>")
        for token in tokens:
            pending += token
            while pending:
                matches = [(pending.find(tag), tag) for tag in tags if tag in pending]
                if matches:
                    position, tag = min(matches)
                    if position and not inside:
                        yield pending[:position]
                    inside = tag == "<think>"
                    pending = pending[position + len(tag):]
                    continue
                held = max((length for length in range(1, min(len(pending), 7) + 1)
                            if any(tag.startswith(pending[-length:]) for tag in tags)), default=0)
                ready = pending[:-held] if held else pending
                if ready and not inside:
                    yield ready
                pending = pending[-held:] if held else ""
                break
        if pending and not inside:
            yield pending


llm = LLMService()
