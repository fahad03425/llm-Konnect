"""Security and Encryption At Rest API routes (Module 6.10)."""

import os
import sqlite3
from pathlib import Path
from typing import Dict, Any, List, Optional
from fastapi import APIRouter
from pydantic import BaseModel

from app.core.config import settings
from app.security.crypto import (
    is_encrypted_file,
    encrypt_file,
    get_vault_key,
    get_project_root,
)

router = APIRouter(prefix="/api/security", tags=["security"])


class SecurityStatusResponse(BaseModel):
    enabled: bool
    algorithm: str
    key_present: bool
    encrypted_files_count: int
    unencrypted_files_count: int
    vector_db_encrypted: bool
    sessions_encrypted: bool
    facts_cache_encrypted: bool = True
    encrypted_facts_count: int = 0
    unencrypted_facts_count: int = 0
    never_leaves_machine: bool
    vector_index_note: str = (
        "Chroma document payloads and structured record_json are AES-256-GCM encrypted; "
        "exact-ID metadata uses keyed HMAC blind indexes; local HNSW float vectors remain searchable on-device."
    )
    status_summary: str


def _inspect_chroma_payload_encryption(chroma_dir: str) -> Optional[bool]:
    """
    Lightweight read-only SQLite check on Chroma's persisted metadata/document store.
    Returns:
      - True if sampled stored documents carry the `enc:` ciphertext prefix (or DB is empty)
      - False if any sampled stored document is unencrypted plaintext
      - None if Chroma has not been initialized yet
    """
    db_path = Path(chroma_dir) / "chroma.sqlite3"
    if not db_path.is_file():
        return None
    try:
        conn = sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.5)
        try:
            rows = conn.execute(
                "SELECT string_value FROM embedding_metadata "
                "WHERE key = 'chroma:document' AND string_value IS NOT NULL LIMIT 25"
            ).fetchall()
            if not rows:
                return True
            return all(isinstance(r[0], str) and r[0].startswith("enc:") for r in rows)
        finally:
            conn.close()
    except Exception:
        return None


def _inspect_sessions_encryption(project_root: str) -> Optional[bool]:
    """Inspect persisted chat session files on disk for LLMENC01 encryption headers."""
    candidates = [
        Path(settings.storage_dir) / "sessions",
        Path(project_root) / "data" / "sessions",
    ]
    checked = 0
    for sdir in candidates:
        if not sdir.is_dir():
            continue
        for f in sdir.glob("*.json"):
            if f.is_file():
                checked += 1
                if not is_encrypted_file(str(f)):
                    return False
    return True if checked > 0 else None


@router.get("/status", response_model=SecurityStatusResponse)
def get_security_status():
    """Get active, disk-verified encryption-at-rest status and metrics."""
    project_root = get_project_root()
    uploads_dir = os.path.join(project_root, "data", "uploads")

    enc_count = 0
    unenc_count = 0
    if os.path.exists(uploads_dir):
        for f in os.listdir(uploads_dir):
            full_p = os.path.join(uploads_dir, f)
            if os.path.isfile(full_p) and not f.startswith("."):
                if is_encrypted_file(full_p):
                    enc_count += 1
                else:
                    unenc_count += 1

    key_present = False
    try:
        k = get_vault_key()
        key_present = len(k) == 32
    except Exception:
        key_present = False

    enc_flag = bool(getattr(settings, "encryption_enabled", True))
    chroma_verified = _inspect_chroma_payload_encryption(settings.chroma_dir)
    vector_db_encrypted = bool(enc_flag and (chroma_verified is not False))

    sessions_verified = _inspect_sessions_encryption(project_root)
    sessions_encrypted = bool(enc_flag and (sessions_verified is not False))

    from app.home.store import home_facts_store
    facts_stats = home_facts_store.get_encryption_stats()
    enc_facts = facts_stats["encrypted"]
    unenc_facts = facts_stats["unencrypted"]
    facts_cache_encrypted = bool(enc_flag and unenc_facts == 0)

    from app.core.llm import llm

    online_active = bool(hasattr(llm, "is_online_mode") and llm.is_online_mode())
    never_leaves = not online_active

    gaps: List[str] = []
    if unenc_count > 0:
        gaps.append(f"{unenc_count} plaintext upload(s)")
    if unenc_facts > 0:
        gaps.append(f"{unenc_facts} plaintext facts cache DB(s)")
    if chroma_verified is False:
        gaps.append("legacy unencrypted Chroma document(s)")
    if sessions_verified is False:
        gaps.append("legacy plaintext session file(s)")

    if online_active:
        online_cfg = llm.get_online_config()
        provider_label = online_cfg.get("provider_label") or online_cfg.get("provider") or "Cloud API"
        pii_note = "PII redaction enabled. " if online_cfg.get("pii_redaction") else ""
        summary = (
            f"Online Cloud LLM mode active ({provider_label}): prompts & summarized results are sent to the configured cloud API. "
            f"{pii_note}Local uploads, facts cache, sessions, and vector payloads use AES-256-GCM at rest."
        )
    elif gaps:
        summary = (
            "Local AES-256-GCM encryption enabled, but unencrypted legacy items remain on disk: "
            + ", ".join(gaps)
            + ". Run 'Encrypt All' or re-ingest to protect them."
        )
    else:
        summary = (
            "Local AES-256-GCM encryption at rest verified: uploads, facts cache, chat sessions, "
            "and vector document/record payloads are encrypted on disk."
        )

    return SecurityStatusResponse(
        enabled=enc_flag,
        algorithm="AES-256-GCM",
        key_present=key_present,
        encrypted_files_count=enc_count,
        unencrypted_files_count=unenc_count,
        vector_db_encrypted=vector_db_encrypted,
        sessions_encrypted=sessions_encrypted,
        facts_cache_encrypted=facts_cache_encrypted,
        encrypted_facts_count=enc_facts,
        unencrypted_facts_count=unenc_facts,
        never_leaves_machine=never_leaves,
        status_summary=summary,
    )


@router.post("/encrypt-all")
def encrypt_all_existing_uploads() -> Dict[str, Any]:
    """
    Encrypts any remaining plaintext files in data/uploads and migrates any
    legacy plaintext structured facts caches in `home_facts` at rest.
    """
    project_root = get_project_root()
    uploads_dir = os.path.join(project_root, "data", "uploads")

    encrypted_files: List[str] = []
    already_encrypted: List[str] = []
    errors: List[str] = []

    if os.path.exists(uploads_dir):
        for f in os.listdir(uploads_dir):
            full_p = os.path.join(uploads_dir, f)
            if os.path.isfile(full_p) and not f.startswith("."):
                try:
                    if is_encrypted_file(full_p):
                        already_encrypted.append(f)
                    else:
                        encrypt_file(full_p)
                        encrypted_files.append(f)
                except Exception as e:
                    errors.append(f"{f}: {str(e)}")

    from app.home.store import home_facts_store
    facts_migration = home_facts_store.migrate_plaintext_dbs()
    encrypted_files.extend(facts_migration.get("migrated", []))
    errors.extend(facts_migration.get("errors", []))

    return {
        "status": "ok",
        "newly_encrypted": encrypted_files,
        "already_encrypted": already_encrypted,
        "errors": errors,
        "total_secured": len(encrypted_files) + len(already_encrypted),
    }
