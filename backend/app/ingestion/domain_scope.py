"""Ownership checks for domain-scoped source operations."""

from pathlib import Path
import re

from fastapi import HTTPException

from app.core.config import get_default_domain


def legacy_file_domain(filename: str) -> str:
    name = filename.casefold()
    for domain, hints in (
        ("ecommerce", ("ecom", "order", "shopify", "retail")),
        ("home_finance", ("personal", "home", "budget")),
        ("finance", ("pl_ledger", "vendor_invoice", "accounting", "finance_ledger", "sample_finance")),
    ):
        if any(hint in name for hint in hints):
            return domain
    return "pharmacy"


def source_domain(domain=None):
    scope = domain if isinstance(domain, str) and domain else get_default_domain()
    if not re.fullmatch(r"[a-z][a-z0-9_]*", scope):
        raise HTTPException(400, "Invalid domain.")
    return scope


def require_source_domain(domain=None, *, path=None, file_id=None, registry=None):
    from app.ingestion.registry import PROJECT_ROOT, file_registry

    scope = source_domain(domain)
    registry = registry if registry is not None else file_registry
    records = [registry.get_file_by_id(file_id)] if file_id else []
    if path:
        records.append(registry.get_file_by_path(path))
    if any(record and record.domain != scope for record in records):
        raise HTTPException(404, "Source not found in the selected domain.")
    if not path:
        return
    if path.startswith(("shopify://", "ecom://")) and scope != "ecommerce":
        raise HTTPException(404, "Source not found in the selected domain.")
    if "://" in path:
        return
    source = Path(path).resolve()
    data = Path(PROJECT_ROOT) / "data"
    if not any(records):
        if source.parent == data / "uploads" and source.is_file():
            raise HTTPException(404, "Source not found in the selected domain.")
        if source.parent == data / "samples" and legacy_file_domain(source.name) != scope:
            raise HTTPException(404, "Source not found in the selected domain.")
    if source.parent.parent == data / "uploads" and source.parent.name != scope:
        raise HTTPException(404, "Source not found in the selected domain.")
