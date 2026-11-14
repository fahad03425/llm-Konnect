"""Setup and registration helper for the pharmacy-planner-v13 Ollama model.

Usage:
    python scripts/setup_v13_adapter.py
    python scripts/setup_v13_adapter.py --url https://github.com/<owner>/<repo>/releases/download/v1.0.0/adapter.gguf
"""
import argparse
import os
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
CHAT_DIR = REPO_ROOT / "backend" / "training" / "roman_urdu_planner" / "fine_tuned_chat"
ADAPTER_PATH = CHAT_DIR / "adapter.gguf"
MODELFILE_PATH = CHAT_DIR / "Modelfile"
MODEL_NAME = "pharmacy-planner-v13"
BASE_MODEL = "qwen2.5:3b"


DEFAULT_ADAPTER_URL = "https://github.com/fahad03425/llm-Konnect/releases/download/v13/adapter.gguf"


def download_with_progress(url: str, dest: Path) -> None:
    print(f"Downloading adapter weights from: {url}")
    print(f"Destination: {dest}")

    def reporthook(block_num, block_size, total_size):
        downloaded = block_num * block_size
        if total_size > 0:
            percent = min(100.0, downloaded * 100.0 / total_size)
            mb = downloaded / (1024 * 1024)
            total_mb = total_size / (1024 * 1024)
            print(f"\r  Progress: {mb:.1f} MB / {total_mb:.1f} MB ({percent:.1f}%)", end="", flush=True)
        else:
            mb = downloaded / (1024 * 1024)
            print(f"\r  Downloaded: {mb:.1f} MB", end="", flush=True)

    dest.parent.mkdir(parents=True, exist_ok=True)
    temp_dest = dest.with_suffix(".tmp")
    urllib.request.urlretrieve(url, temp_dest, reporthook=reporthook)
    print()
    if temp_dest.exists():
        temp_dest.replace(dest)
    print(f"Download complete: {dest.name} ({dest.stat().st_size / (1024*1024):.1f} MB)")


def main():
    parser = argparse.ArgumentParser(description="Setup pharmacy-planner-v13 adapter for Ollama")
    parser.add_argument("--url", type=str, help="Download URL for adapter.gguf release asset", default=DEFAULT_ADAPTER_URL)
    parser.add_argument("--skip-pull", action="store_true", help="Skip pulling the base Qwen 2.5 3B model")
    args = parser.parse_args()

    print("=" * 60)
    print(" LLM-Konnect: Pharmacy Planner v13 Adapter Setup")
    print("=" * 60)

    # 1. Verify Ollama CLI
    if not shutil.which("ollama"):
        print("\n[ERROR] 'ollama' executable not found in PATH.")
        print("Please install Ollama from https://ollama.com and ensure the Ollama app or service is running.")
        sys.exit(1)

    # 2. Check / download adapter.gguf
    if not ADAPTER_PATH.exists():
        if args.url:
            try:
                download_with_progress(args.url, ADAPTER_PATH)
            except Exception as e:
                print(f"\n[ERROR] Failed to download adapter: {e}")
                sys.exit(1)
        else:
            print(f"\n[WARNING] adapter.gguf was not found at:")
            print(f"  {ADAPTER_PATH}")
            print("\nPlease provide the adapter weights using one of the following methods:")
            print("  1. Run with download URL: python scripts/setup_v13_adapter.py --url <ASSET_URL>")
            print("  2. Manually copy 'adapter.gguf' into:")
            print(f"     {CHAT_DIR}")
            sys.exit(1)
    else:
        size_mb = ADAPTER_PATH.stat().st_size / (1024 * 1024)
        print(f"\n[OK] Found adapter.gguf ({size_mb:.1f} MB)")

    # 3. Pull base model if needed
    if not args.skip_pull:
        print(f"\nPulling base model '{BASE_MODEL}' in Ollama...")
        res = subprocess.run(["ollama", "pull", BASE_MODEL])
        if res.returncode != 0:
            print(f"[ERROR] Failed to pull base model '{BASE_MODEL}'. Is Ollama running?")
            sys.exit(res.returncode)

    # 4. Register custom model with Ollama
    print(f"\nCreating Ollama model '{MODEL_NAME}' from Modelfile...")
    res = subprocess.run(["ollama", "create", MODEL_NAME, "-f", str(MODELFILE_PATH)], cwd=str(CHAT_DIR))
    if res.returncode != 0:
        print(f"[ERROR] Failed to create model '{MODEL_NAME}'.")
        sys.exit(res.returncode)

    print("\n" + "=" * 60)
    print(f" SUCCESS: '{MODEL_NAME}' is registered and ready in Ollama!")
    print("=" * 60)


if __name__ == "__main__":
    main()

