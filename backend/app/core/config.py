import os
from pathlib import Path
from typing import List, Optional

# Ensure local HuggingFace / Transformers models never hang on internet network checks
os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"
os.environ["HF_DATASETS_OFFLINE"] = "1"

from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import field_validator

PROJECT_ROOT = Path(__file__).resolve().parents[3]
BACKEND_ROOT = Path(__file__).resolve().parents[2]

class Settings(BaseSettings):
    app_name: str = "LLM-Konnect"
    host: str = "127.0.0.1"
    port: int = 8760
    
    # Ollama (Offline Mode)
    ollama_host: str = "http://127.0.0.1:11434"
    ollama_executable_path: Optional[str] = None
    ollama_models_dir: Optional[str] = None
    llm_model: str = "qwen2.5:1.5b"
    llm_keep_alive: str = "5m"  # automatically unloads from RAM after 5m idle
    llm_keep_alive_chat: str = "30m"  # keep the chat model warm between user questions
    llm_num_predict: int = 256
    llm_chat_history_size: int = 3
    llm_temperature: float = 0.2

    # Online Cloud LLM Mode (opt-in; defaults to offline)
    llm_mode: str = "offline"
    strict_offline: bool = False
    gemini_api_key: Optional[str] = None
    groq_api_key: Optional[str] = None
    openrouter_api_key: Optional[str] = None
    openai_api_key: Optional[str] = None
    online_api_key: Optional[str] = None
    online_timeout_sec: float = 60.0
    
    # Embeddings/vector store
    embedding_model: str = "intfloat/multilingual-e5-small"
    embedding_model_path: Optional[str] = None
    embedding_device: str = "cpu"  # reserve limited VRAM for Ollama
    embedding_prewarm_enabled: bool = True
    chroma_dir: str = str(BACKEND_ROOT / 'chroma')
    chroma_process_isolation: bool = True
    chroma_startup_timeout: int = 180
    chroma_operation_timeout: int = 600
    chroma_queue_timeout: int = 30

    @field_validator('chroma_dir')
    @classmethod
    def resolve_chroma_path(cls,value):
        path=Path(value).expanduser()
        return str((path if path.is_absolute() else BACKEND_ROOT/path).resolve())
    collection_name: str = "llm_konnect_kb"
    chunk_size: int = 512
    chunk_overlap: float = 0.15
    retrieval_top_k: int = 5
    customer_purchase_rag_model: str = 'qwen2.5:3b'
    
    # Analytics / KPI engine (Module 6.6)
    analytics_currency: str = "PKR"
    analytics_top_n: int = 10  # rows kept in top-N breakdowns (e.g. revenue by product)
    analytics_max_provenance_rows: int = 500  # cap on source_row ids stored per KPI result

    # Trend & forecasting (domain-agnostic, on the 6.6 engine)
    forecast_granularity: str = "monthly"            # default period size
    forecast_granularities: List[str] = ["daily", "weekly", "monthly"]
    forecast_horizon: int = 3                        # periods predicted ahead
    forecast_tier1_min_periods: int = 4              # below this we refuse to forecast
    forecast_tier2_min_periods: int = 12             # statsmodels only above this
    forecast_min_observed_ratio: float = 0.6         # reject history full of gaps
    forecast_baseline_window: int = 3                # periods averaged for the Tier-1 level
    forecast_band_multiplier: float = 1.96           # volatility band width (~95% if normal)
    forecast_min_band_ratio: float = 0.05            # band is never narrower than +/-5% of the estimate
    forecast_enable_tier2: bool = True               # gate for the optional statsmodels tier
    trend_moving_average_window: int = 3             # smoothing window for trend series
    trend_movers_window: int = 1                     # periods compared for rising/declining
    trend_movers_top_n: int = 5

    # Verified local Roman Urdu Asaan planner and read-only executor
    asaan_planner_enabled: bool = False

    # Pharmacy expiry analytics (domain-pack KPIs on the 6.6 engine)
    expiry_buckets_days: List[int] = [30, 60, 90]  # banded: 0-30, 31-60, 61-90 days
    expiry_value_basis: str = "cost"  # "cost" (money lost) or "mrp" (revenue foregone)
    expiry_breakdown_top_n: int = 25  # at-risk items listed per bucket breakdown

    # Home / Executive Overview redesign pipeline v2
    home_redesign_enabled: bool = True
    home_worker_timeout_sec: float = 30.0
    home_worker_max_queue: int = 10

    # Optional Offline Speech (CPU-only whisper.cpp STT + local Windows SAPI / optional eSpeak NG TTS)
    speech_enabled: bool = True
    speech_dir: str = str(PROJECT_ROOT / "data" / "speech")
    speech_whisper_cli_path: Optional[str] = None
    speech_whisper_server_path: Optional[str] = None
    speech_models_dir: Optional[str] = None
    speech_default_model: str = "small-q5_1"
    speech_stt_threads: int = 4
    speech_stt_max_duration_sec: float = 20.0
    speech_stt_min_duration_sec: float = 0.25
    speech_stt_max_upload_bytes: int = 1024 * 1024  # 1 MiB (~32s of 16kHz 16-bit mono PCM WAV)
    speech_stt_timeout_sec: float = 60.0
    speech_stt_idle_unload_sec: float = 180.0
    speech_stt_use_persistent_worker: bool = True
    speech_stt_silence_rms_threshold: float = 0.004
    speech_tts_max_chars: int = 600
    speech_tts_timeout_sec: float = 12.0
    speech_tts_idle_unload_sec: float = 180.0
    speech_espeak_path: Optional[str] = None

    # Paths
    registry_db_path: Optional[str] = None
    storage_dir: str = str(BACKEND_ROOT / "data" / "storage")
    reports_dir: str = str(BACKEND_ROOT / "reports")
    # Local Security & Encryption At Rest (Module 5.1)
    encryption_enabled: bool = True
    vault_key_path: str = str(PROJECT_ROOT / "data" / ".vault_key")
    # Domain configuration
    default_domain: str = "pharmacy"
    # Security & Tokens
    api_token: str = "local-dev-api-token-2026"

    model_config = SettingsConfigDict(
        env_prefix="KONNECT_",
        env_file=(Path(__file__).resolve().parents[2] / "asaan-pilot.env", Path(__file__).resolve().parents[2] / ".env"),
        extra="ignore",
    )

settings = Settings()

def get_default_domain() -> str:
    """Returns the active default business domain."""
    return getattr(settings, "default_domain", "pharmacy")

def set_default_domain(domain: str) -> None:
    """Sets the active default business domain."""
    settings.default_domain = domain
