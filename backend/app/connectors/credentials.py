"""Keep new Shopify source identities free of access tokens."""
import base64
import json
import os
import re
import uuid
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.core.config import settings
from app.security.crypto import get_project_root, get_vault_key


def _directory() -> Path:
    base = Path(settings.storage_dir)
    if not base.is_absolute():
        base = Path(get_project_root()) / base
    return base / "source_credentials"


def save_shopify_token(shop: str, token: str) -> str:
    identity = uuid.uuid4().hex
    nonce = os.urandom(12)
    encrypted = AESGCM(get_vault_key()).encrypt(nonce, token.encode(), shop.encode())
    directory = _directory()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / (identity + ".json")
    payload = json.dumps({"shop": shop, "token": base64.b64encode(nonce + encrypted).decode()})
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(payload)
    return identity


def read_shopify_token(identity: str, shop: str) -> str:
    identity = str(identity or "")
    if not re.fullmatch(r"[0-9a-f]{32}", identity):
        raise ValueError("Invalid Shopify connection identifier")
    try:
        payload = json.loads((_directory() / (identity + ".json")).read_text(encoding="utf-8"))
        if payload["shop"] != shop:
            raise ValueError("Shopify connection does not match this store")
        encrypted = base64.b64decode(payload["token"])
        return AESGCM(get_vault_key()).decrypt(encrypted[:12], encrypted[12:], shop.encode()).decode()
    except OSError as exc:
        raise ValueError("Shopify connection is unavailable. Reconnect the store.") from exc


def delete_shopify_token(identity: str | None = None, shop: str | None = None) -> int:
    """Remove stored Shopify credentials for a connection ID or shop while preserving local snapshots."""
    directory = _directory()
    if not directory.is_dir():
        return 0
    removed = 0
    norm_shop = (shop or "").replace(".myshopify.com", "").strip().lower()
    if identity:
        if not re.fullmatch(r"[0-9a-f]{32}", str(identity)):
            raise ValueError("Invalid Shopify connection identifier")
        target = directory / f"{identity}.json"
        if target.is_file():
            try:
                if norm_shop:
                    payload = json.loads(target.read_text(encoding="utf-8"))
                    if payload.get("shop") != norm_shop:
                        raise ValueError("Shopify connection does not match this store")
                target.unlink()
                removed += 1
            except OSError:
                pass
        return removed

    if norm_shop:
        for entry in directory.glob("*.json"):
            try:
                payload = json.loads(entry.read_text(encoding="utf-8"))
                if payload.get("shop") == norm_shop:
                    entry.unlink()
                    removed += 1
            except Exception:
                continue
    return removed


def has_shopify_token(identity: str | None = None, shop: str | None = None) -> bool:
    """Check whether a valid encrypted token is available for a connection ID or shop."""
    directory = _directory()
    if not directory.is_dir():
        return False
    norm_shop = (shop or "").replace(".myshopify.com", "").strip().lower()
    if identity and re.fullmatch(r"[0-9a-f]{32}", str(identity)):
        target = directory / f"{identity}.json"
        if not target.is_file():
            return False
        if not norm_shop:
            return True
        try:
            payload = json.loads(target.read_text(encoding="utf-8"))
            return payload.get("shop") == norm_shop
        except Exception:
            return False
    if norm_shop:
        for entry in directory.glob("*.json"):
            try:
                payload = json.loads(entry.read_text(encoding="utf-8"))
                if payload.get("shop") == norm_shop:
                    return True
            except Exception:
                continue
    return False


def read_shopify_token_for_shop(shop: str) -> str | None:
    """Return the latest stored access token for a Shopify shop, if present."""
    directory = _directory()
    if not directory.is_dir():
        return None
    norm_shop = (shop or "").replace(".myshopify.com", "").strip().lower()
    if not norm_shop:
        return None
    candidates = sorted(directory.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    for entry in candidates:
        try:
            payload = json.loads(entry.read_text(encoding="utf-8"))
            if payload.get("shop") == norm_shop:
                return read_shopify_token(entry.stem, norm_shop)
        except Exception:
            continue
    return None

