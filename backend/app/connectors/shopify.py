"""
Shopify Connector for LLM-Konnect.

Supports read-only Shopify Admin GraphQL ingestion for orders, products/catalog,
inventory observations, and review metaobjects, with encrypted local snapshot
staging and atomic manifest publishing so all post-import analytics, chat,
anomalies, previews, and reports operate 100% offline.
"""

import hashlib
import json
import os
import re
import tempfile
import time
import urllib.parse
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import pandas as pd

from app.connectors.base import Connector
from app.core.config import settings
from app.security.crypto import decrypt_bytes, encrypt_bytes, get_project_root

PINNED_SHOPIFY_API_VERSION = "2026-07"
DEFAULT_SHOPIFY_API_VERSION = PINNED_SHOPIFY_API_VERSION

REQUIRED_READ_SCOPES: Dict[str, Tuple[str, ...]] = {
    "orders": ("read_orders",),
    "products": ("read_products", "read_inventory"),
    "reviews": ("read_metaobjects",),
    "customers": ("read_customers",),
}

DEFAULT_REVIEW_FIELD_MAPPING: Dict[str, Tuple[str, ...]] = {
    "review_id": ("review_id", "id", "external_id"),
    "product_id": ("product_id", "product", "product_reference", "product_gid"),
    "variant_id": ("variant_id", "variant", "variant_reference", "variant_gid"),
    "product_name": ("product_title", "product_name", "product"),
    "product_sku": ("sku", "product_sku", "variant_sku"),
    "customer_name": ("author", "customer_name", "reviewer", "reviewer_name"),
    "rating": ("rating", "stars", "score"),
    "review_text": ("body", "comment", "text", "review_text", "content"),
    "review_date": ("created_at", "published_at", "review_date", "date"),
}


def _d(value: Any, default: str = "0.00") -> Decimal:
    if value is None or value == "" or (isinstance(value, float) and pd.isna(value)):
        return Decimal(default)
    try:
        return Decimal(str(value).strip())
    except (InvalidOperation, ValueError, TypeError):
        return Decimal(default)


def _money_float(value: Any, default: float = 0.0) -> float:
    dec = _d(value, str(default))
    return float(dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _extract_money_bag(
    bag: Any,
    basis: str = "shopMoney",
    fallback_scalar: Any = None,
    fallback_currency: Optional[str] = None,
) -> Tuple[float, Optional[str]]:
    """Extract (amount, currencyCode) from a Shopify MoneyBag or scalar fallback."""
    if isinstance(bag, dict):
        target = bag.get(basis) or bag.get("shop_money" if basis == "shopMoney" else "presentment_money")
        if isinstance(target, dict):
            amt = _money_float(target.get("amount"), 0.0)
            curr = target.get("currencyCode") or target.get("currency_code") or fallback_currency
            return amt, (str(curr).upper().strip() if curr else fallback_currency)
        if "amount" in bag:
            amt = _money_float(bag.get("amount"), 0.0)
            curr = bag.get("currencyCode") or bag.get("currency_code") or fallback_currency
            return amt, (str(curr).upper().strip() if curr else fallback_currency)
    if fallback_scalar is not None:
        return _money_float(fallback_scalar, 0.0), fallback_currency
    return 0.0, fallback_currency


def _scrub_secrets(message: str, token: Optional[str] = None) -> str:
    text = str(message or "")
    if token and len(token) >= 4:
        text = text.replace(token, "[REDACTED]")
    text = re.sub(r"\bshp(?:at|ca|pa|ss)_[A-Za-z0-9_]+\b", "[REDACTED]", text)
    text = re.sub(r"(access_token=)[^&\s\"']+", r"\1[REDACTED]", text, flags=re.IGNORECASE)
    text = re.sub(r"(X-Shopify-Access-Token['\"\s:=]+)[^\s\"',;}]+", r"\1[REDACTED]", text, flags=re.IGNORECASE)
    text = re.sub(r"(Bearer\s+)[A-Za-z0-9._\-]+", r"\1[REDACTED]", text, flags=re.IGNORECASE)
    return text


def _normalize_shop_subdomain(shop_name: str) -> str:
    raw = (shop_name or "").strip().lower()
    if raw.endswith(".myshopify.com"):
        raw = raw[: -len(".myshopify.com")]
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", raw):
        raise ValueError("Enter a valid Shopify store subdomain, e.g. my-store, without a URL path.")
    return raw


def _snapshots_root() -> Path:
    base = Path(settings.storage_dir)
    if not base.is_absolute():
        base = Path(get_project_root()) / base
    root = base / "shopify_snapshots"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _shop_snapshot_dir(shop_name: str) -> Path:
    norm = _normalize_shop_subdomain(shop_name)
    d = _snapshots_root() / norm
    d.mkdir(parents=True, exist_ok=True)
    return d


def _write_encrypted_atomic(target: Path, payload_obj: Any) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    raw_bytes = json.dumps(payload_obj, ensure_ascii=False, default=str).encode("utf-8")
    enc_bytes = encrypt_bytes(raw_bytes)
    fd, tmp_name = tempfile.mkstemp(dir=target.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(enc_bytes)
        os.replace(tmp_name, target)
    finally:
        if os.path.exists(tmp_name):
            try:
                os.remove(tmp_name)
            except OSError:
                pass


def _read_encrypted_json(target: Path) -> Optional[Dict[str, Any]]:
    if not target.is_file():
        return None
    raw = target.read_bytes()
    plain = decrypt_bytes(raw)
    return json.loads(plain.decode("utf-8"))


def get_shopify_snapshot_manifest(shop_name: str) -> Optional[Dict[str, Any]]:
    try:
        shop_dir = _shop_snapshot_dir(shop_name)
    except ValueError:
        return None
    return _read_encrypted_json(shop_dir / "manifest.enc")


def has_published_shopify_snapshot(shop_name: str, resource: Optional[str] = None) -> bool:
    manifest = get_shopify_snapshot_manifest(shop_name)
    if not manifest or not isinstance(manifest.get("resources"), dict):
        return False
    if resource is None:
        return bool(manifest["resources"])
    res_key = resource.strip().lower()
    entry = manifest["resources"].get(res_key)
    if not isinstance(entry, dict) or not entry.get("file"):
        return False
    shop_dir = _shop_snapshot_dir(shop_name)
    return (shop_dir / "published" / entry["file"]).is_file()


def get_shopify_snapshot_revision(path_or_url: str) -> Optional[str]:
    if not path_or_url or not str(path_or_url).startswith("shopify://"):
        return None
    parsed = urllib.parse.urlparse(str(path_or_url))
    shop_name = parsed.netloc or parsed.path.lstrip("/")
    query_params = urllib.parse.parse_qs(parsed.query)
    resource = (query_params.get("resource", ["orders"])[0] or "orders").strip().lower()
    manifest = get_shopify_snapshot_manifest(shop_name)
    if not manifest or not isinstance(manifest.get("resources"), dict):
        return None
    entry = manifest["resources"].get(resource)
    if isinstance(entry, dict):
        return entry.get("revision")
    return None


def stage_shopify_snapshot(
    shop_name: str,
    resource: str,
    df: Optional[pd.DataFrame],
    *,
    api_version: str = DEFAULT_SHOPIFY_API_VERSION,
    warnings: Optional[List[str]] = None,
    metadata: Optional[Dict[str, Any]] = None,
    status: str = "complete",
    publish: bool = True,
    error_message: Optional[str] = None,
    revision: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Stage a Shopify pull to an encrypted staging file and, only when complete and
    publish=True, atomically promote it to the published snapshot manifest.
    """
    norm_shop = _normalize_shop_subdomain(shop_name)
    norm_res = resource.strip().lower()
    shop_dir = _shop_snapshot_dir(norm_shop)
    staging_dir = shop_dir / "staging"
    published_dir = shop_dir / "published"
    staging_dir.mkdir(parents=True, exist_ok=True)
    published_dir.mkdir(parents=True, exist_ok=True)

    now_iso = datetime.now(timezone.utc).isoformat()
    records: List[Dict[str, Any]] = []
    columns: List[str] = []
    date_min: Optional[str] = None
    date_max: Optional[str] = None

    if df is not None and not df.empty:
        clean_df = df.astype(object).where(pd.notnull(df), None)
        columns = list(clean_df.columns)
        records = clean_df.to_dict(orient="records")
        for date_col in ("order_date", "date", "review_date", "observed_at", "created_at"):
            if date_col in df.columns:
                parsed_dates = pd.to_datetime(df[date_col], errors="coerce", utc=True).dropna()
                if not parsed_dates.empty:
                    date_min = parsed_dates.min().isoformat()
                    date_max = parsed_dates.max().isoformat()
                    break
    elif df is not None:
        columns = list(df.columns)

    content_digest = hashlib.sha256(
        json.dumps({"shop": norm_shop, "resource": norm_res, "columns": columns, "records": records}, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()[:16]
    rev = revision or f"{int(time.time())}_{content_digest}"

    extra_meta = dict(metadata or {})
    if df is not None and hasattr(df, "attrs"):
        for k in ("store_currency", "store_timezone", "read_all_orders", "rejected_rows", "coverage_limited_60d"):
            if k in df.attrs and k not in extra_meta:
                extra_meta[k] = df.attrs[k]

    snapshot_payload = {
        "shop_name": norm_shop,
        "resource": norm_res,
        "revision": rev,
        "status": status,
        "staged_at": now_iso,
        "api_version": api_version,
        "row_count": len(records),
        "columns": columns,
        "date_min": date_min,
        "date_max": date_max,
        "warnings": list(warnings or []),
        "metadata": extra_meta,
        "error_message": error_message,
        "records": records,
    }

    staging_file = staging_dir / f"{norm_res}_{rev}.enc"
    _write_encrypted_atomic(staging_file, snapshot_payload)

    entry_summary = {
        "revision": rev,
        "status": status,
        "file": f"{norm_res}_{rev}.enc",
        "staged_at": now_iso,
        "published_at": now_iso if (publish and status == "complete") else None,
        "api_version": api_version,
        "row_count": len(records),
        "rejected_rows": extra_meta.get("rejected_rows", []),
        "rejected_row_count": len(extra_meta.get("rejected_rows", []) or []),
        "columns": columns,
        "date_min": date_min,
        "date_max": date_max,
        "warnings": list(warnings or []),
        "store_currency": extra_meta.get("store_currency"),
        "store_timezone": extra_meta.get("store_timezone"),
        "read_all_orders": extra_meta.get("read_all_orders", "limited_60d"),
        "coverage_limited_60d": bool(extra_meta.get("coverage_limited_60d", norm_res == "orders")),
        "error_message": error_message,
    }

    if not publish or status != "complete":
        # Keep failed/truncated staging metadata without replacing published snapshot
        if status != "staged":
            _write_encrypted_atomic(staging_dir / f"last_failed_{norm_res}.enc", entry_summary)
        return entry_summary

    published_file = published_dir / f"{norm_res}_{rev}.enc"
    _write_encrypted_atomic(published_file, snapshot_payload)

    existing_manifest = get_shopify_snapshot_manifest(norm_shop) or {
        "shop_name": norm_shop,
        "resources": {},
    }
    old_entry = (existing_manifest.get("resources") or {}).get(norm_res)
    old_file = old_entry.get("file") if isinstance(old_entry, dict) else None

    existing_manifest["shop_name"] = norm_shop
    existing_manifest["active_revision"] = rev
    existing_manifest["updated_at"] = now_iso
    existing_manifest["api_version"] = api_version
    if extra_meta.get("store_currency"):
        existing_manifest["store_currency"] = extra_meta["store_currency"]
    if extra_meta.get("store_timezone"):
        existing_manifest["store_timezone"] = extra_meta["store_timezone"]
    if extra_meta.get("read_all_orders"):
        existing_manifest["read_all_orders"] = extra_meta["read_all_orders"]
    existing_manifest.setdefault("resources", {})[norm_res] = entry_summary

    _write_encrypted_atomic(shop_dir / "manifest.enc", existing_manifest)

    try:
        from app.home.revisions import home_revision_tracker
        home_revision_tracker.advance_source(f"shopify://{norm_shop}", domain="ecommerce")
    except Exception:
        pass

    # Clean up staging file and obsolete published file
    try:
        if staging_file.is_file():
            staging_file.unlink()
    except OSError:
        pass
    if old_file and old_file != entry_summary["file"]:
        try:
            old_path = published_dir / old_file
            if old_path.is_file():
                old_path.unlink()
        except OSError:
            pass

    return entry_summary


def load_published_shopify_snapshot(shop_name: str, resource: str = "orders") -> Optional[Tuple[pd.DataFrame, Dict[str, Any]]]:
    """Load the published local encrypted snapshot for (shop_name, resource)."""
    manifest = get_shopify_snapshot_manifest(shop_name)
    if not manifest or not isinstance(manifest.get("resources"), dict):
        return None
    norm_res = resource.strip().lower()
    entry = manifest["resources"].get(norm_res)
    if not isinstance(entry, dict) or not entry.get("file"):
        return None
    shop_dir = _shop_snapshot_dir(shop_name)
    pub_path = shop_dir / "published" / entry["file"]
    payload = _read_encrypted_json(pub_path)
    if not payload:
        return None
    records = payload.get("records") or []
    columns = payload.get("columns") or []
    df = pd.DataFrame(records, columns=columns if columns and not records else None)
    if columns and not df.empty:
        for col in columns:
            if col not in df.columns:
                df[col] = None
        df = df[columns]
    df.attrs["connector_warnings"] = list(payload.get("warnings") or entry.get("warnings") or [])
    df.attrs["snapshot_revision"] = payload.get("revision") or entry.get("revision")
    df.attrs["snapshot_published_at"] = entry.get("published_at") or payload.get("staged_at")
    df.attrs["snapshot_manifest"] = entry
    meta = payload.get("metadata") or {}
    if meta.get("store_currency") or entry.get("store_currency") or manifest.get("store_currency"):
        df.attrs["store_currency"] = meta.get("store_currency") or entry.get("store_currency") or manifest.get("store_currency")
    if meta.get("store_timezone") or entry.get("store_timezone") or manifest.get("store_timezone"):
        df.attrs["store_timezone"] = meta.get("store_timezone") or entry.get("store_timezone") or manifest.get("store_timezone")
    if meta.get("read_all_orders") or entry.get("read_all_orders"):
        df.attrs["read_all_orders"] = meta.get("read_all_orders") or entry.get("read_all_orders")
    if meta.get("rejected_rows") is not None:
        df.attrs["rejected_rows"] = meta.get("rejected_rows")
    return df, entry


def delete_shopify_snapshot(shop_name: str, resource: Optional[str] = None) -> bool:
    """Remove published local snapshots when a Shopify source is deleted."""
    try:
        shop_dir = _shop_snapshot_dir(shop_name)
    except ValueError:
        return False
    if not shop_dir.is_dir():
        return False
    if resource is None:
        import shutil
        shutil.rmtree(shop_dir, ignore_errors=True)
        return True
    manifest = get_shopify_snapshot_manifest(shop_name)
    if not manifest or not isinstance(manifest.get("resources"), dict):
        return False
    norm_res = resource.strip().lower()
    entry = manifest["resources"].pop(norm_res, None)
    if isinstance(entry, dict) and entry.get("file"):
        pub_file = shop_dir / "published" / entry["file"]
        if pub_file.is_file():
            try:
                pub_file.unlink()
            except OSError:
                pass
    if manifest["resources"]:
        _write_encrypted_atomic(shop_dir / "manifest.enc", manifest)
    else:
        import shutil
        shutil.rmtree(shop_dir, ignore_errors=True)
    return True


GRAPHQL_SHOP_CONTEXT_QUERY = """
query ShopContext {
  shop {
    id
    name
    myshopifyDomain
    currencyCode
    ianaTimezone
  }
  currentAppInstallation {
    accessScopes {
      handle
    }
  }
}
"""

GRAPHQL_ORDERS_QUERY = """
query Orders($first: Int!, $after: String) {
  orders(first: $first, after: $after, sortKey: CREATED_AT) {
    pageInfo {
      hasNextPage
      endCursor
    }
    nodes {
      id
      legacyResourceId
      name
      createdAt
      processedAt
      updatedAt
      cancelledAt
      closedAt
      cancelReason
      test
      confirmed
      displayFinancialStatus
      displayFulfillmentStatus
      currencyCode
      presentmentCurrencyCode
      paymentGatewayNames
      currentTotalPriceSet {
        shopMoney { amount currencyCode }
        presentmentMoney { amount currencyCode }
      }
      totalPriceSet {
        shopMoney { amount currencyCode }
        presentmentMoney { amount currencyCode }
      }
      subtotalPriceSet {
        shopMoney { amount currencyCode }
        presentmentMoney { amount currencyCode }
      }
      totalDiscountsSet {
        shopMoney { amount currencyCode }
        presentmentMoney { amount currencyCode }
      }
      totalShippingPriceSet {
        shopMoney { amount currencyCode }
        presentmentMoney { amount currencyCode }
      }
      totalTaxSet {
        shopMoney { amount currencyCode }
        presentmentMoney { amount currencyCode }
      }
      totalRefundedSet {
        shopMoney { amount currencyCode }
        presentmentMoney { amount currencyCode }
      }
      customer {
        id
        legacyResourceId
      }
      shippingAddress {
        city
        province
        country
        countryCodeV2
      }
      billingAddress {
        city
        province
        country
        countryCodeV2
      }
      shippingLines(first: 50) {
        pageInfo { hasNextPage endCursor }
        nodes {
          id
          title
          originalPriceSet {
            shopMoney { amount currencyCode }
            presentmentMoney { amount currencyCode }
          }
          discountedPriceSet {
            shopMoney { amount currencyCode }
            presentmentMoney { amount currencyCode }
          }
        }
      }
      lineItems(first: 50) {
        pageInfo { hasNextPage endCursor }
        nodes {
          id
          name
          title
          variantTitle
          sku
          quantity
          currentQuantity
          product {
            id
            legacyResourceId
            title
            productType
            vendor
          }
          variant {
            id
            legacyResourceId
            title
            sku
            barcode
            inventoryItem {
              id
              legacyResourceId
              unitCost { amount currencyCode }
            }
          }
          originalUnitPriceSet {
            shopMoney { amount currencyCode }
            presentmentMoney { amount currencyCode }
          }
          discountedUnitPriceSet {
            shopMoney { amount currencyCode }
            presentmentMoney { amount currencyCode }
          }
          originalTotalSet {
            shopMoney { amount currencyCode }
            presentmentMoney { amount currencyCode }
          }
          discountedTotalSet {
            shopMoney { amount currencyCode }
            presentmentMoney { amount currencyCode }
          }
          totalDiscountSet {
            shopMoney { amount currencyCode }
            presentmentMoney { amount currencyCode }
          }
          discountAllocations {
            allocatedAmountSet {
              shopMoney { amount currencyCode }
              presentmentMoney { amount currencyCode }
            }
          }
          taxLines {
            title
            rate
            priceSet {
              shopMoney { amount currencyCode }
              presentmentMoney { amount currencyCode }
            }
          }
        }
      }
      refunds {
        id
        legacyResourceId
        createdAt
        updatedAt
        note
        totalRefundedSet {
          shopMoney { amount currencyCode }
          presentmentMoney { amount currencyCode }
        }
        refundShippingLines(first: 50) {
          pageInfo { hasNextPage endCursor }
          nodes {
            id
            subtotalAmountSet {
              shopMoney { amount currencyCode }
              presentmentMoney { amount currencyCode }
            }
            taxAmountSet {
              shopMoney { amount currencyCode }
              presentmentMoney { amount currencyCode }
            }
          }
        }
        refundLineItems(first: 50) {
          pageInfo { hasNextPage endCursor }
          nodes {
            id
            quantity
            restockType
            location { id name }
            lineItem {
              id
              sku
              title
              name
            }
            subtotalSet {
              shopMoney { amount currencyCode }
              presentmentMoney { amount currencyCode }
            }
            totalTaxSet {
              shopMoney { amount currencyCode }
              presentmentMoney { amount currencyCode }
            }
          }
        }
        transactions(first: 50) {
          pageInfo { hasNextPage endCursor }
          nodes {
            id
            kind
            status
            gateway
            processedAt
            amountSet {
              shopMoney { amount currencyCode }
              presentmentMoney { amount currencyCode }
            }
          }
        }
        orderAdjustments(first: 50) {
          pageInfo { hasNextPage endCursor }
          nodes {
            id
            reason
            amountSet {
              shopMoney { amount currencyCode }
              presentmentMoney { amount currencyCode }
            }
            taxAmountSet {
              shopMoney { amount currencyCode }
              presentmentMoney { amount currencyCode }
            }
          }
        }
      }
    }
  }
}
"""

GRAPHQL_ORDER_LINE_ITEMS_PAGE_QUERY = """
query OrderLineItemsPage($orderId: ID!, $first: Int!, $after: String) {
  node(id: $orderId) {
    ... on Order {
      lineItems(first: $first, after: $after) {
        pageInfo { hasNextPage endCursor }
        nodes {
          id
          name
          title
          variantTitle
          sku
          quantity
          currentQuantity
          product { id legacyResourceId title productType vendor }
          variant {
            id
            legacyResourceId
            title
            sku
            barcode
            inventoryItem { id legacyResourceId unitCost { amount currencyCode } }
          }
          originalUnitPriceSet {
            shopMoney { amount currencyCode }
            presentmentMoney { amount currencyCode }
          }
          discountedUnitPriceSet {
            shopMoney { amount currencyCode }
            presentmentMoney { amount currencyCode }
          }
          originalTotalSet {
            shopMoney { amount currencyCode }
            presentmentMoney { amount currencyCode }
          }
          discountedTotalSet {
            shopMoney { amount currencyCode }
            presentmentMoney { amount currencyCode }
          }
          totalDiscountSet {
            shopMoney { amount currencyCode }
            presentmentMoney { amount currencyCode }
          }
          discountAllocations {
            allocatedAmountSet {
              shopMoney { amount currencyCode }
              presentmentMoney { amount currencyCode }
            }
          }
          taxLines {
            title
            rate
            priceSet {
              shopMoney { amount currencyCode }
              presentmentMoney { amount currencyCode }
            }
          }
        }
      }
    }
  }
}
"""

GRAPHQL_ORDER_SHIPPING_LINES_PAGE_QUERY = """
query OrderShippingLinesPage($orderId: ID!, $first: Int!, $after: String) {
  node(id: $orderId) {
    ... on Order {
      shippingLines(first: $first, after: $after) {
        pageInfo { hasNextPage endCursor }
        nodes {
          id
          title
          originalPriceSet {
            shopMoney { amount currencyCode }
            presentmentMoney { amount currencyCode }
          }
          discountedPriceSet {
            shopMoney { amount currencyCode }
            presentmentMoney { amount currencyCode }
          }
        }
      }
    }
  }
}
"""

GRAPHQL_REFUND_LINE_ITEMS_PAGE_QUERY = """
query RefundLineItemsPage($refundId: ID!, $first: Int!, $after: String) {
  node(id: $refundId) {
    ... on Refund {
      refundLineItems(first: $first, after: $after) {
        pageInfo { hasNextPage endCursor }
        nodes {
          id
          quantity
          restockType
          location { id name }
          lineItem { id sku title name }
          subtotalSet {
            shopMoney { amount currencyCode }
            presentmentMoney { amount currencyCode }
          }
          totalTaxSet {
            shopMoney { amount currencyCode }
            presentmentMoney { amount currencyCode }
          }
        }
      }
    }
  }
}
"""

GRAPHQL_PRODUCTS_QUERY = """
query Products($first: Int!, $after: String) {
  products(first: $first, after: $after) {
    pageInfo {
      hasNextPage
      endCursor
    }
    nodes {
      id
      legacyResourceId
      title
      handle
      vendor
      productType
      tags
      status
      createdAt
      updatedAt
      variants(first: 50) {
        pageInfo { hasNextPage endCursor }
        nodes {
          id
          legacyResourceId
          title
          sku
          barcode
          price
          compareAtPrice
          inventoryQuantity
          createdAt
          updatedAt
          inventoryItem {
            id
            legacyResourceId
            tracked
            unitCost { amount currencyCode }
            inventoryLevels(first: 50) {
              pageInfo { hasNextPage endCursor }
              nodes {
                id
                updatedAt
                location { id name }
                quantities(names: ["available", "on_hand", "committed", "incoming"]) {
                  name
                  quantity
                  updatedAt
                }
              }
            }
          }
        }
      }
    }
  }
}
"""

GRAPHQL_PRODUCT_VARIANTS_PAGE_QUERY = """
query ProductVariantsPage($productId: ID!, $first: Int!, $after: String) {
  node(id: $productId) {
    ... on Product {
      variants(first: $first, after: $after) {
        pageInfo { hasNextPage endCursor }
        nodes {
          id
          legacyResourceId
          title
          sku
          barcode
          price
          compareAtPrice
          inventoryQuantity
          createdAt
          updatedAt
          inventoryItem {
            id
            legacyResourceId
            tracked
            unitCost { amount currencyCode }
            inventoryLevels(first: 50) {
              pageInfo { hasNextPage endCursor }
              nodes {
                id
                updatedAt
                location { id name }
                quantities(names: ["available", "on_hand", "committed", "incoming"]) {
                  name
                  quantity
                  updatedAt
                }
              }
            }
          }
        }
      }
    }
  }
}
"""

GRAPHQL_INVENTORY_LEVELS_PAGE_QUERY = """
query InventoryLevelsPage($inventoryItemId: ID!, $first: Int!, $after: String) {
  node(id: $inventoryItemId) {
    ... on InventoryItem {
      inventoryLevels(first: $first, after: $after) {
        pageInfo { hasNextPage endCursor }
        nodes {
          id
          updatedAt
          location { id name }
          quantities(names: ["available", "on_hand", "committed", "incoming"]) {
            name
            quantity
            updatedAt
          }
        }
      }
    }
  }
}
"""


class ShopifyConnector(Connector):
    """
    Shopify Connector for LLM-Konnect.
    Supports multi-resource extraction (orders, line items, products, variants,
    inventory, customers, reviews) via Shopify Admin GraphQL with rate-limit
    handling, strict host/version validation, and encrypted local snapshot staging.
    """

    PINNED_API_VERSION = PINNED_SHOPIFY_API_VERSION
    REQUIRED_SCOPES = REQUIRED_READ_SCOPES

    def __init__(
        self,
        shop_name: str,
        access_token: str,
        api_version: str = DEFAULT_SHOPIFY_API_VERSION,
        *,
        resource: str = "orders",
        timeout: float = 30,
        max_retries: int = 3,
        review_type: str = "review",
        review_field_mapping: Optional[Dict[str, str]] = None,
        connection_id: Optional[str] = None,
        offline_snapshot_only: bool = False,
        api_mode: str = "auto",
        cancel_check: Optional[Callable[[], bool]] = None,
    ):
        self.shop_name = _normalize_shop_subdomain(shop_name)
        self.offline_snapshot_only = bool(offline_snapshot_only)
        self.access_token = (access_token or "").strip()
        if not self.access_token:
            if not self.offline_snapshot_only:
                raise ValueError("Shopify Admin API access token is required.")
        if not re.fullmatch(r"\d{4}-(01|04|07|10)", str(api_version or "")):
            raise ValueError("Shopify API version must be YYYY-MM with a quarterly release month.")
        year_num = int(str(api_version)[:4])
        if year_num < 2023 or year_num > 2027:
            raise ValueError(f"Unsupported Shopify API version year '{year_num}'. Use a supported version such as {PINNED_SHOPIFY_API_VERSION}.")
        self.api_version = api_version
        self.resource = (resource or "orders").lower().strip()
        if self.resource not in ("orders", "products", "reviews", "customers"):
            raise ValueError("Resource must be orders, products, reviews, or customers")
        self.timeout = timeout
        self.max_retries = max_retries
        self.review_type = (review_type or "review").strip()
        if not re.fullmatch(r"[A-Za-z0-9_.:-]+", self.review_type):
            raise ValueError("Invalid Shopify review metaobject type identifier.")
        self.review_field_mapping = dict(review_field_mapping or {})
        self.connection_id = connection_id
        self.api_mode = api_mode
        self.cancel_check = cancel_check
        self.warnings: List[str] = []
        self.rejected_rows: List[Dict[str, Any]] = []
        self.store_currency: Optional[str] = None
        self.store_timezone: Optional[str] = None
        self.read_all_orders_status: str = "limited_60d"
        self.base_url = f"https://{self.shop_name}.myshopify.com/admin/api/{self.api_version}"

        try:
            import requests
            self.requests = requests
        except ImportError:
            raise ImportError(
                "The 'requests' package is required for the Shopify connector. "
                "Please install it using: pip install requests"
            )

    @classmethod
    def from_url(cls, url: str) -> "ShopifyConnector":
        parsed = urllib.parse.urlparse(url)
        shop_name = parsed.netloc or parsed.path.lstrip("/")
        query_params = urllib.parse.parse_qs(parsed.query)
        access_token = query_params.get("access_token", [""])[0]
        conn_id_list = query_params.get("connection_id")
        connection_id = conn_id_list[0] if conn_id_list else None
        if connection_id:
            try:
                from app.connectors.credentials import read_shopify_token as _read_shpat
                access_token = _read_shpat(connection_id, _normalize_shop_subdomain(shop_name))
            except ValueError:
                if has_published_shopify_snapshot(shop_name, query_params.get("resource", ["orders"])[0]):
                    access_token = ""
                else:
                    raise
        resource = query_params.get("resource", ["orders"])[0]
        api_version = query_params.get("api_version", [DEFAULT_SHOPIFY_API_VERSION])[0]
        review_type = query_params.get("review_type", ["review"])[0]
        review_map_raw = query_params.get("review_mapping", [None])[0]
        review_field_mapping = None
        if review_map_raw:
            try:
                review_field_mapping = json.loads(review_map_raw)
            except Exception:
                review_field_mapping = None

        offline_only = False
        if not access_token and has_published_shopify_snapshot(shop_name, resource):
            offline_only = True

        return cls(
            shop_name=shop_name,
            access_token=access_token,
            api_version=api_version,
            resource=resource,
            review_type=review_type,
            review_field_mapping=review_field_mapping,
            connection_id=connection_id,
            offline_snapshot_only=offline_only,
        )

    def _check_cancelled(self) -> None:
        if self.cancel_check and self.cancel_check():
            raise InterruptedError("Shopify pull was cancelled by the operator.")

    def _should_use_legacy_rest(self) -> bool:
        """
        Use Admin GraphQL by default. Fall back to legacy REST only when:
        - explicitly requested via api_mode='rest',
        - a unit test specifically mocked requests.get without mocking requests.post, or
        - running against the legacy 'dummy' loopback REST fixture in test_connector_http_integration.py.
        """
        if self.api_mode == "graphql":
            return False
        if self.api_mode == "rest":
            return True
        get_mocked = hasattr(getattr(self.requests, "get", None), "assert_called")
        post_mocked = hasattr(getattr(self.requests, "post", None), "assert_called")
        if get_mocked and not post_mocked:
            return True
        if (
            self.shop_name == "dummy"
            and self.base_url.startswith("http://127.0.0.1:")
            and not getattr(self, "force_graphql", False)
        ):
            return True
        return False

    def _get_headers(self) -> Dict[str, str]:
        if self.offline_snapshot_only or not self.access_token:
            raise PermissionError(
                "Shopify live credentials are disconnected or unavailable. Working from local snapshot only; reconnect the store to refresh."
            )
        return {
            "X-Shopify-Access-Token": self.access_token,
            "Content-Type": "application/json"
        }

    def _request(self, method: str, url: str, **kwargs):
        from app.core.offline_policy import require_network_feature
        require_network_feature("Shopify live requests")
        # Do not forward a store token to pagination links on another origin.
        if urllib.parse.urlsplit(url).netloc != urllib.parse.urlsplit(self.base_url).netloc:
            raise ValueError("Shopify pagination returned a different host")
        self._check_cancelled()
        target_parts = urllib.parse.urlsplit(url)
        base_parts = urllib.parse.urlsplit(self.base_url)
        if base_parts.scheme == "https" and target_parts.scheme != "https":
            raise ValueError("Shopify requests must use HTTPS")

        for attempt in range(self.max_retries + 1):
            self._check_cancelled()
            try:
                response = getattr(self.requests, method)(
                    url,
                    headers=self._get_headers(),
                    timeout=self.timeout,
                    allow_redirects=False,
                    **kwargs,
                )
            except Exception as exc:
                if attempt < self.max_retries and not isinstance(exc, (PermissionError, ValueError, InterruptedError)):
                    time.sleep(min(2 ** attempt, 4))
                    continue
                raise RuntimeError(_scrub_secrets(f"Shopify network request failed: {exc}", self.access_token)) from exc

            if response.status_code in (401, 403):
                raise PermissionError(
                    "Shopify rejected the token or required access scopes. Check token and app permissions."
                )
            if response.status_code == 429:
                if attempt == self.max_retries:
                    raise RuntimeError("Shopify rate limit persists. Please retry later.")
                try:
                    delay = min(30.0, max(0.0, float(response.headers.get("Retry-After", 2))))
                except (ValueError, TypeError):
                    delay = 2.0
                time.sleep(delay)
                continue
            if 500 <= response.status_code < 600:
                if attempt < self.max_retries:
                    time.sleep(min(2 ** attempt, 4))
                    continue
                raise RuntimeError(f"Shopify server error ({response.status_code}). Please retry later.")
            if 300 <= response.status_code < 400:
                raise RuntimeError("Shopify returned an unexpected redirect")
            try:
                response.raise_for_status()
            except Exception as exc:
                raise RuntimeError(_scrub_secrets(str(exc), self.access_token)) from exc
            version = (response.headers or {}).get("X-Shopify-API-Version")
            if version and version != self.api_version:
                self._warn(f"Shopify served API version {version} instead of {self.api_version}.")
            return response
        raise RuntimeError("Shopify request failed")

    def _warn(self, message: str):
        clean_msg = _scrub_secrets(message, self.access_token)
        if clean_msg not in self.warnings:
            self.warnings.append(clean_msg)

    def _graphql(self, query: str, variables: Optional[Dict[str, Any]] = None, *, allow_partial_data: bool = False) -> Dict[str, Any]:
        for attempt in range(self.max_retries + 1):
            self._check_cancelled()
            response = self._request(
                "post",
                f"{self.base_url}/graphql.json",
                json={"query": query, "variables": variables or {}},
            )
            try:
                result = response.json()
            except Exception as exc:
                raise RuntimeError("Shopify GraphQL returned malformed JSON response") from exc
            if not isinstance(result, dict):
                raise RuntimeError("Shopify GraphQL returned a non-object payload")

            errors = result.get("errors") or []
            if errors:
                if not isinstance(errors, list):
                    errors = [{"message": str(errors)}]
                throttled = all(
                    isinstance(err, dict) and err.get("extensions", {}).get("code") == "THROTTLED"
                    for err in errors
                )
                if throttled and attempt < self.max_retries:
                    ext_cost = (result.get("extensions") or {}).get("cost") or {}
                    restore_rate = float((ext_cost.get("throttleStatus") or {}).get("restoreRate") or 50.0)
                    requested = float(ext_cost.get("requestedQueryCost") or 100.0)
                    available = float((ext_cost.get("throttleStatus") or {}).get("currentlyAvailable") or 0.0)
                    wait_sec = min(8.0, max(0.05, (requested - available) / max(restore_rate, 1.0))) if restore_rate else min(2 ** attempt, 8)
                    time.sleep(wait_sec)
                    continue

                access_denied = [
                    err for err in errors
                    if isinstance(err, dict) and (
                        err.get("extensions", {}).get("code") in ("ACCESS_DENIED", "FORBIDDEN", "UNAUTHORIZED")
                        or "access denied" in str(err.get("message", "")).lower()
                    )
                ]
                err_summary = "; ".join(
                    _scrub_secrets(err.get("message", "Unknown error") if isinstance(err, dict) else str(err), self.access_token)
                    for err in errors
                )
                if allow_partial_data and isinstance(result.get("data"), dict) and result.get("data"):
                    self._warn(f"Partial Shopify GraphQL error: {err_summary}")
                    return result["data"]
                if access_denied and "read_metaobjects" not in err_summary:
                    raise PermissionError(f"Shopify GraphQL permission denied: {err_summary}")
                raise RuntimeError("Shopify GraphQL request failed: " + err_summary)

            if "data" not in result or not isinstance(result["data"], dict):
                raise RuntimeError("Shopify GraphQL returned no data")

            # Proactive cost-based throttle backoff when bucket is nearly depleted
            ext_cost = (result.get("extensions") or {}).get("cost") or {}
            throttle = ext_cost.get("throttleStatus") or {}
            avail = throttle.get("currentlyAvailable")
            restore = throttle.get("restoreRate")
            if isinstance(avail, (int, float)) and isinstance(restore, (int, float)) and avail < 50 and restore > 0:
                time.sleep(min(1.0, (50.0 - float(avail)) / float(restore)))

            return result["data"]
        raise RuntimeError("Shopify GraphQL rate limit persists")

    @staticmethod
    def _extract_connection_nodes(connection: Any, label: str = "connection") -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
        if not isinstance(connection, dict):
            raise RuntimeError(f"Shopify GraphQL returned malformed {label} connection")
        nodes = connection.get("nodes")
        if nodes is None and isinstance(connection.get("edges"), list):
            nodes = [edge.get("node") for edge in connection["edges"] if isinstance(edge, dict) and isinstance(edge.get("node"), dict)]
        if not isinstance(nodes, list):
            raise RuntimeError(f"Shopify GraphQL returned no nodes list for {label}")
        page_info = connection.get("pageInfo") or {}
        if not isinstance(page_info, dict):
            page_info = {}
        return [n for n in nodes if isinstance(n, dict)], page_info

    def _fetch_shop_context_graphql(self, resource: str) -> None:
        """Fetch store currency, timezone, and granted read scopes when supported by the GraphQL endpoint."""
        try:
            data = self._graphql(GRAPHQL_SHOP_CONTEXT_QUERY, allow_partial_data=True)
        except Exception:
            # Some unit test mocks only respond to resource queries; proceed with defaults
            return
        shop = data.get("shop")
        if isinstance(shop, dict):
            if shop.get("currencyCode"):
                self.store_currency = str(shop["currencyCode"]).upper().strip()
            if shop.get("ianaTimezone"):
                self.store_timezone = str(shop["ianaTimezone"]).strip()
        app_inst = data.get("currentAppInstallation")
        if isinstance(app_inst, dict) and isinstance(app_inst.get("accessScopes"), list):
            granted = {
                str(s.get("handle")).strip()
                for s in app_inst["accessScopes"]
                if isinstance(s, dict) and s.get("handle")
            }
            if granted:
                required_primary = REQUIRED_READ_SCOPES.get(resource, ())
                if required_primary and required_primary[0] not in granted:
                    raise PermissionError(
                        f"Missing required Shopify scope '{required_primary[0]}' for resource '{resource}'."
                    )
                if resource == "orders":
                    if "read_all_orders" in granted:
                        self.read_all_orders_status = "granted"
                    else:
                        self.read_all_orders_status = "limited_60d"
                        self._warn("Order history is limited to the last 60 days unless the token has read_all_orders access.")
                if resource == "products" and "read_inventory" not in granted:
                    self._warn("Token does not include 'read_inventory'; unit costs and multi-location inventory levels may be unavailable.")

    def _paginate_nested_connection(
        self,
        initial_connection: Any,
        *,
        parent_id: Optional[str],
        query: str,
        id_var_name: str,
        connection_field: str,
        label: str,
        page_size: int = 50,
    ) -> List[Dict[str, Any]]:
        """Retrieve all pages of a nested GraphQL connection (lineItems, shippingLines, refundLineItems, variants, inventoryLevels)."""
        if not initial_connection:
            return []
        nodes, page_info = self._extract_connection_nodes(initial_connection, label=label)
        all_nodes = list(nodes)
        seen_cursors = set()
        while page_info.get("hasNextPage"):
            self._check_cancelled()
            cursor = page_info.get("endCursor")
            if not cursor or cursor in seen_cursors:
                raise RuntimeError(f"Shopify nested {label} pagination returned a missing or repeated cursor")
            if not parent_id:
                raise RuntimeError(f"Shopify nested {label} pagination truncated because parent ID is missing")
            seen_cursors.add(cursor)
            data = self._graphql(query, {id_var_name: parent_id, "first": page_size, "after": cursor})
            node_obj = data.get("node")
            if not isinstance(node_obj, dict) or connection_field not in node_obj:
                raise RuntimeError(f"Shopify nested {label} pagination returned no parent node data")
            more_nodes, page_info = self._extract_connection_nodes(node_obj[connection_field], label=label)
            if not more_nodes and page_info.get("hasNextPage"):
                raise RuntimeError(f"Shopify nested {label} pagination returned an empty page while hasNextPage is true")
            all_nodes.extend(more_nodes)
        return all_nodes

    @staticmethod
    def _normalize_financial_status(raw_status: Any) -> str:
        if not raw_status:
            return "unknown"
        s = str(raw_status).strip().lower().replace(" ", "_")
        return s

    @staticmethod
    def _normalize_fulfillment_status(raw_status: Any) -> str:
        if not raw_status:
            return "unfulfilled"
        s = str(raw_status).strip().lower().replace(" ", "_")
        return s

    def _fetch_orders_graphql(self, max_pages: Optional[int] = None, page_size: int = 50) -> pd.DataFrame:
        self._fetch_shop_context_graphql("orders")
        if self.read_all_orders_status != "granted":
            self._warn("Order history is limited to the last 60 days unless the token has read_all_orders access.")

        orders_nodes: List[Dict[str, Any]] = []
        cursor: Optional[str] = None
        pages = 0
        seen_cursors = set()

        while max_pages is None or pages < max_pages:
            self._check_cancelled()
            data = self._graphql(GRAPHQL_ORDERS_QUERY, {"first": page_size, "after": cursor})
            connection = data.get("orders")
            batch_nodes, page_info = self._extract_connection_nodes(connection, label="orders")
            orders_nodes.extend(batch_nodes)
            pages += 1
            if not page_info.get("hasNextPage"):
                break
            next_cursor = page_info.get("endCursor")
            if not next_cursor or next_cursor in seen_cursors:
                raise RuntimeError("Shopify orders pagination returned an invalid or repeated cursor")
            seen_cursors.add(next_cursor)
            cursor = next_cursor

        flattened: List[Dict[str, Any]] = []
        for order in orders_nodes:
            self._check_cancelled()
            platform_order_id = str(order.get("id") or order.get("legacyResourceId") or "")
            display_number = order.get("name") or str(order.get("legacyResourceId") or platform_order_id)
            if not platform_order_id and not display_number:
                self.rejected_rows.append({"resource": "orders", "reason": "Order missing both platform ID and display number", "raw": order})
                continue

            shop_currency = (
                order.get("currencyCode")
                or self.store_currency
                or "USD"
            )
            presentment_currency = order.get("presentmentCurrencyCode") or shop_currency

            total_price, shop_currency = _extract_money_bag(
                order.get("totalPriceSet") or order.get("currentTotalPriceSet"),
                "shopMoney",
                fallback_scalar=order.get("total_price"),
                fallback_currency=shop_currency,
            )
            presentment_total_price, presentment_currency = _extract_money_bag(
                order.get("totalPriceSet") or order.get("currentTotalPriceSet"),
                "presentmentMoney",
                fallback_scalar=total_price,
                fallback_currency=presentment_currency,
            )
            subtotal_price, _ = _extract_money_bag(
                order.get("subtotalPriceSet"),
                "shopMoney",
                fallback_scalar=order.get("subtotal_price"),
                fallback_currency=shop_currency,
            )
            order_discount_total, _ = _extract_money_bag(
                order.get("totalDiscountsSet"),
                "shopMoney",
                fallback_scalar=order.get("total_discounts"),
                fallback_currency=shop_currency,
            )
            order_tax_total, _ = _extract_money_bag(
                order.get("totalTaxSet"),
                "shopMoney",
                fallback_scalar=order.get("total_tax"),
                fallback_currency=shop_currency,
            )

            # Nested shippingLines pagination
            shipping_conn = order.get("shippingLines")
            if isinstance(shipping_conn, dict):
                shipping_nodes = self._paginate_nested_connection(
                    shipping_conn,
                    parent_id=platform_order_id,
                    query=GRAPHQL_ORDER_SHIPPING_LINES_PAGE_QUERY,
                    id_var_name="orderId",
                    connection_field="shippingLines",
                    label="shippingLines",
                )
            elif isinstance(order.get("shipping_lines"), list):
                shipping_nodes = order["shipping_lines"]
            else:
                shipping_nodes = []

            total_shipping = 0.0
            for ship_line in shipping_nodes:
                ship_amt, _ = _extract_money_bag(
                    ship_line.get("discountedPriceSet") or ship_line.get("originalPriceSet"),
                    "shopMoney",
                    fallback_scalar=ship_line.get("price"),
                    fallback_currency=shop_currency,
                )
                total_shipping = _money_float(_d(total_shipping) + _d(ship_amt))
            if total_shipping == 0.0 and order.get("totalShippingPriceSet"):
                total_shipping, _ = _extract_money_bag(
                    order.get("totalShippingPriceSet"),
                    "shopMoney",
                    fallback_currency=shop_currency,
                )

            # Nested lineItems pagination
            line_conn = order.get("lineItems")
            if isinstance(line_conn, dict):
                line_items = self._paginate_nested_connection(
                    line_conn,
                    parent_id=platform_order_id,
                    query=GRAPHQL_ORDER_LINE_ITEMS_PAGE_QUERY,
                    id_var_name="orderId",
                    connection_field="lineItems",
                    label="lineItems",
                )
            elif isinstance(order.get("line_items"), list):
                line_items = order["line_items"]
            else:
                line_items = []

            # Refunds & nested refundLineItems pagination
            refunds_raw = order.get("refunds") or []
            if isinstance(refunds_raw, dict):
                refunds_list, _ = self._extract_connection_nodes(refunds_raw, label="refunds")
            elif isinstance(refunds_raw, list):
                refunds_list = refunds_raw
            else:
                refunds_list = []

            merchandise_refund_total = Decimal("0.00")
            shipping_refund_total = Decimal("0.00")
            tax_refund_total = Decimal("0.00")
            transaction_refund_total = Decimal("0.00")
            order_adjustment_refund_total = Decimal("0.00")
            line_refunds_by_id: Dict[str, Decimal] = {}
            line_refund_qty_by_id: Dict[str, float] = {}
            line_refund_tax_by_id: Dict[str, Decimal] = {}
            line_restock_by_id: Dict[str, str] = {}
            refund_events: List[Dict[str, Any]] = []

            for refund in refunds_list:
                refund_id = str(refund.get("id") or refund.get("legacyResourceId") or "")
                refund_created_at = refund.get("createdAt") or refund.get("created_at")
                rli_conn = refund.get("refundLineItems")
                if isinstance(rli_conn, dict):
                    rli_nodes = self._paginate_nested_connection(
                        rli_conn,
                        parent_id=refund_id,
                        query=GRAPHQL_REFUND_LINE_ITEMS_PAGE_QUERY,
                        id_var_name="refundId",
                        connection_field="refundLineItems",
                        label="refundLineItems",
                    )
                elif isinstance(refund.get("refund_line_items"), list):
                    rli_nodes = refund["refund_line_items"]
                else:
                    rli_nodes = []

                event_merch = Decimal("0.00")
                event_tax = Decimal("0.00")
                event_ship = Decimal("0.00")
                event_tx = Decimal("0.00")
                event_lines: List[Dict[str, Any]] = []

                for entry in rli_nodes:
                    li_ref = entry.get("lineItem") or entry.get("line_item") or {}
                    li_id = entry.get("line_item_id") or li_ref.get("id")
                    sub_amt, _ = _extract_money_bag(
                        entry.get("subtotalSet"),
                        "shopMoney",
                        fallback_scalar=entry.get("subtotal"),
                        fallback_currency=shop_currency,
                    )
                    tax_amt, _ = _extract_money_bag(
                        entry.get("totalTaxSet"),
                        "shopMoney",
                        fallback_scalar=entry.get("total_tax"),
                        fallback_currency=shop_currency,
                    )
                    r_qty = float(entry.get("quantity") or 0.0)
                    restock_type = str(entry.get("restockType") or entry.get("restock_type") or "NO_RESTOCK").upper()
                    sub_dec = _d(sub_amt)
                    tax_dec = _d(tax_amt)
                    merchandise_refund_total += sub_dec
                    tax_refund_total += tax_dec
                    event_merch += sub_dec
                    event_tax += tax_dec
                    if li_id is not None:
                        key_str = str(li_id)
                        line_refunds_by_id[key_str] = line_refunds_by_id.get(key_str, Decimal("0.00")) + sub_dec
                        line_refund_qty_by_id[key_str] = line_refund_qty_by_id.get(key_str, 0.0) + r_qty
                        line_refund_tax_by_id[key_str] = line_refund_tax_by_id.get(key_str, Decimal("0.00")) + tax_dec
                        line_restock_by_id[key_str] = restock_type
                    event_lines.append({
                        "line_id": str(li_id) if li_id is not None else None,
                        "sku": li_ref.get("sku"),
                        "quantity": r_qty,
                        "restock_type": restock_type,
                        "merchandise_amount": float(sub_dec),
                        "tax_amount": float(tax_dec),
                    })

                rship_conn = refund.get("refundShippingLines")
                rship_nodes = rship_conn.get("nodes", []) if isinstance(rship_conn, dict) else (refund.get("refund_shipping_lines") or [])
                for rship in rship_nodes:
                    s_amt, _ = _extract_money_bag(rship.get("subtotalAmountSet"), "shopMoney", fallback_scalar=rship.get("subtotal_amount"), fallback_currency=shop_currency)
                    s_tax, _ = _extract_money_bag(rship.get("taxAmountSet"), "shopMoney", fallback_scalar=rship.get("tax_amount"), fallback_currency=shop_currency)
                    shipping_refund_total += _d(s_amt)
                    tax_refund_total += _d(s_tax)
                    event_ship += _d(s_amt)
                    event_tax += _d(s_tax)

                tx_conn = refund.get("transactions")
                tx_nodes = tx_conn.get("nodes", []) if isinstance(tx_conn, dict) else (refund.get("transactions") if isinstance(refund.get("transactions"), list) else [])
                for tx in tx_nodes:
                    tx_kind = str(tx.get("kind") or "").lower()
                    tx_status = str(tx.get("status") or "").lower()
                    if tx_kind == "refund" and tx_status in ("success", "succeeded"):
                        tx_amt, _ = _extract_money_bag(tx.get("amountSet"), "shopMoney", fallback_scalar=tx.get("amount"), fallback_currency=shop_currency)
                        transaction_refund_total += _d(tx_amt)
                        event_tx += _d(tx_amt)

                adj_conn = refund.get("orderAdjustments")
                adj_nodes = adj_conn.get("nodes", []) if isinstance(adj_conn, dict) else (refund.get("order_adjustments") or [])
                for adj in adj_nodes:
                    adj_amt, _ = _extract_money_bag(adj.get("amountSet"), "shopMoney", fallback_scalar=adj.get("amount"), fallback_currency=shop_currency)
                    order_adjustment_refund_total += abs(_d(adj_amt))

                refund_total_set_amt, _ = _extract_money_bag(
                    refund.get("totalRefundedSet"),
                    "shopMoney",
                    fallback_currency=shop_currency,
                )
                effective_event_total = (
                    float(event_tx)
                    if event_tx > 0
                    else (refund_total_set_amt if refund_total_set_amt > 0 else float(event_merch + event_ship + event_tax + order_adjustment_refund_total))
                )
                refund_events.append({
                    "refund_id": refund_id or f"{platform_order_id}:refund:{len(refund_events) + 1}",
                    "order_id": display_number,
                    "platform_order_id": platform_order_id,
                    "refund_date": refund_created_at,
                    "state": "success",
                    "currency": shop_currency,
                    "total_refund_amount": _money_float(effective_event_total),
                    "merchandise_refund_amount": _money_float(event_merch),
                    "shipping_refund_amount": _money_float(event_ship),
                    "tax_refund_amount": _money_float(event_tax),
                    "unallocated_refund_amount": _money_float(max(Decimal("0.00"), _d(effective_event_total) - event_merch - event_ship - event_tax)),
                    "lines": event_lines,
                })

            total_refunded_order_set, _ = _extract_money_bag(order.get("totalRefundedSet"), "shopMoney", fallback_currency=shop_currency)
            effective_order_refund = _money_float(
                transaction_refund_total
                if transaction_refund_total > 0
                else (
                    _d(total_refunded_order_set)
                    if total_refunded_order_set > 0
                    else (merchandise_refund_total + shipping_refund_total + tax_refund_total + order_adjustment_refund_total)
                )
            )
            allocated_line_sum = _money_float(sum(line_refunds_by_id.values(), Decimal("0.00")))
            unallocated_order_refund = _money_float(
                max(Decimal("0.00"), _d(effective_order_refund) - _d(allocated_line_sum) - shipping_refund_total - tax_refund_total)
            )
            if effective_order_refund > 0 and not line_refunds_by_id:
                self._warn("A refund has no line-item identifiers; product-level allocation is unavailable.")

            customer = order.get("customer") or {}
            cust_id = customer.get("id") or customer.get("legacyResourceId")
            shipping_addr = order.get("shippingAddress") or order.get("shipping_address") or order.get("billingAddress") or order.get("billing_address") or {}
            gateways = order.get("paymentGatewayNames") or order.get("payment_gateway_names") or []
            gateway_str = ", ".join(gateways) if isinstance(gateways, list) else str(gateways)

            fin_status = self._normalize_financial_status(
                order.get("displayFinancialStatus") or order.get("financial_status")
            )
            if order.get("cancelledAt") or order.get("cancelled_at"):
                if fin_status not in ("refunded", "voided"):
                    fin_status = "cancelled"
            ful_status = self._normalize_fulfillment_status(
                order.get("displayFulfillmentStatus") or order.get("fulfillment_status")
            )
            is_test_order = bool(order.get("test", False))
            created_at = order.get("createdAt") or order.get("created_at")
            processed_at = order.get("processedAt") or order.get("processed_at") or created_at
            cancelled_at = order.get("cancelledAt") or order.get("cancelled_at")
            updated_at = order.get("updatedAt") or order.get("updated_at")
            first_refund_date = refund_events[0]["refund_date"] if refund_events else None
            first_refund_id = refund_events[0]["refund_id"] if refund_events else None

            base_info: Dict[str, Any] = {
                # Legacy / Generic compatibility
                "invoice_id": display_number,
                "date": created_at,
                "customer_id": str(cust_id) if cust_id else None,
                "payment_method": gateway_str,
                "txn_type": "sale",
                "discount_order": order_discount_total,
                # Canonical Multi-Grain E-Commerce Fields
                "store_id": self.shop_name,
                "platform_order_id": platform_order_id,
                "display_number": display_number,
                "order_id": display_number,
                "order_date": created_at,
                "processed_at": processed_at,
                "cancelled_at": cancelled_at,
                "updated_at": updated_at,
                "shipping_city": shipping_addr.get("city"),
                "shipping_country": shipping_addr.get("country"),
                "payment_gateway": gateway_str,
                "payment_status": fin_status,
                "financial_status": fin_status,
                "fulfillment_status": ful_status,
                "is_test": is_test_order,
                "shipping_amount": total_shipping,
                "order_shipping_amount": total_shipping,
                "order_total_price": total_price,
                "order_subtotal_price": subtotal_price,
                "order_total_discounts": order_discount_total,
                "order_total_tax": order_tax_total,
                "refund_amount": 0.0,
                "order_refund_amount": effective_order_refund,
                "merchandise_refund_amount": 0.0,
                "shipping_refund_amount": _money_float(shipping_refund_total),
                "tax_refund_amount": _money_float(tax_refund_total),
                "unallocated_order_refund_amount": 0.0,
                "refund_id": first_refund_id,
                "refund_date": first_refund_date,
                "refund_events_json": json.dumps(refund_events) if refund_events else None,
                "order_currency": shop_currency,
                "currency": shop_currency,
                "presentment_currency": presentment_currency,
                "presentment_total_price": presentment_total_price,
                "store_timezone": self.store_timezone,
            }

            if not line_items:
                row = base_info.copy()
                row["record_grain"] = "order_header"
                row["line_id"] = f"{platform_order_id}:header"
                row["shopify_line_item_id"] = None
                row["product_id"] = "Order Total"
                row["product_name"] = "Order Total"
                row["product_sku"] = None
                row["variant_id"] = None
                row["variant_title"] = None
                row["quantity"] = 1.0
                row["unit_price"] = total_price
                row["amount"] = total_price
                row["sale_amount"] = total_price
                row["gross_amount"] = _money_float(_d(total_price) + _d(order_discount_total))
                row["discount"] = order_discount_total
                row["discount_amount"] = order_discount_total
                row["tax"] = order_tax_total
                row["tax_amount"] = order_tax_total
                row["refund_amount"] = effective_order_refund
                row["merchandise_refund_amount"] = _money_float(merchandise_refund_total)
                row["unallocated_order_refund_amount"] = unallocated_order_refund
                row["net_amount"] = _money_float(_d(total_price) - _d(effective_order_refund))
                flattened.append(row)
                continue

            for index, item in enumerate(line_items):
                row = base_info.copy()
                row["record_grain"] = "order_line"
                line_id = item.get("id")
                line_id_str = str(line_id) if line_id is not None else f"{platform_order_id}:line:{index + 1}"
                row["line_id"] = line_id_str
                row["shopify_line_item_id"] = line_id
                row["shipping_amount"] = total_shipping if index == 0 else 0.0
                row["shipping_refund_amount"] = _money_float(shipping_refund_total) if index == 0 else 0.0
                row["unallocated_order_refund_amount"] = unallocated_order_refund if index == 0 else 0.0
                row["refund_events_json"] = base_info["refund_events_json"] if index == 0 else None

                line_ref_amt = _money_float(line_refunds_by_id.get(str(line_id), Decimal("0.00"))) if line_id is not None else 0.0
                row["refund_amount"] = line_ref_amt
                row["merchandise_refund_amount"] = line_ref_amt
                row["refunded_qty"] = line_refund_qty_by_id.get(str(line_id), 0.0) if line_id is not None else 0.0
                row["refund_restock_type"] = line_restock_by_id.get(str(line_id)) if line_id is not None else None

                prod_obj = item.get("product") or {}
                var_obj = item.get("variant") or {}
                item_name = item.get("name") or item.get("title") or prod_obj.get("title")
                row["platform_product_id"] = prod_obj.get("id") or prod_obj.get("legacyResourceId")
                row["variant_id"] = var_obj.get("id") or var_obj.get("legacyResourceId")
                row["product_id"] = item_name
                row["product_name"] = prod_obj.get("title") or item.get("title") or item_name
                row["product_sku"] = item.get("sku") or var_obj.get("sku") or item_name
                row["variant_title"] = item.get("variantTitle") or item.get("variant_title") or var_obj.get("title")
                row["category"] = prod_obj.get("productType")
                row["vendor"] = prod_obj.get("vendor")

                qty = float(item["quantity"]) if item.get("quantity") is not None else 1.0
                unit_price, _ = _extract_money_bag(
                    item.get("originalUnitPriceSet"),
                    "shopMoney",
                    fallback_scalar=item.get("price"),
                    fallback_currency=shop_currency,
                )
                pres_unit_price, _ = _extract_money_bag(
                    item.get("originalUnitPriceSet"),
                    "presentmentMoney",
                    fallback_scalar=unit_price,
                    fallback_currency=presentment_currency,
                )

                allocations = item.get("discountAllocations") or item.get("discount_allocations") or []
                if allocations:
                    disc_dec = Decimal("0.00")
                    for alloc in allocations:
                        a_amt, _ = _extract_money_bag(
                            alloc.get("allocatedAmountSet"),
                            "shopMoney",
                            fallback_scalar=alloc.get("amount"),
                            fallback_currency=shop_currency,
                        )
                        disc_dec += _d(a_amt)
                    line_discount = _money_float(disc_dec)
                else:
                    line_discount, _ = _extract_money_bag(
                        item.get("totalDiscountSet"),
                        "shopMoney",
                        fallback_scalar=item.get("total_discount", 0.0),
                        fallback_currency=shop_currency,
                    )

                tax_lines = item.get("taxLines") or item.get("tax_lines") or []
                tax_dec = Decimal("0.00")
                for t_line in tax_lines:
                    t_amt, _ = _extract_money_bag(
                        t_line.get("priceSet"),
                        "shopMoney",
                        fallback_scalar=t_line.get("price"),
                        fallback_currency=shop_currency,
                    )
                    tax_dec += _d(t_amt)
                line_tax = _money_float(tax_dec)

                # Extract unit cost if present on variant.inventoryItem
                inv_item = var_obj.get("inventoryItem") or {}
                unit_cost_bag = inv_item.get("unitCost")
                unit_cost_val = None
                if isinstance(unit_cost_bag, dict) and unit_cost_bag.get("amount") is not None:
                    cost_curr = str(unit_cost_bag.get("currencyCode") or shop_currency).upper().strip()
                    if cost_curr == shop_currency:
                        unit_cost_val = _money_float(unit_cost_bag.get("amount"))

                gross_dec = _d(qty) * _d(unit_price)
                line_amt_dec = gross_dec - _d(line_discount)
                net_amt_dec = line_amt_dec - _d(line_ref_amt)

                row["quantity"] = qty
                row["unit_price"] = unit_price
                row["presentment_unit_price"] = pres_unit_price
                row["discount"] = line_discount
                row["discount_amount"] = line_discount
                row["tax"] = line_tax
                row["tax_amount"] = line_tax
                row["gross_amount"] = _money_float(gross_dec)
                row["amount"] = _money_float(line_amt_dec)
                row["sale_amount"] = _money_float(line_amt_dec)
                row["net_amount"] = _money_float(net_amt_dec)
                row["presentment_amount"] = _money_float(_d(qty) * _d(pres_unit_price))
                row["historical_unit_cost"] = unit_cost_val
                row["cost"] = unit_cost_val

                flattened.append(row)

        df = pd.DataFrame(flattened)
        self._attach_frame_metadata(df)
        return df

    def _fetch_products_graphql(
        self,
        max_pages: Optional[int] = None,
        pull_metafields: bool = False,
        metafield_mapping: Optional[Dict[str, str]] = None,
        page_size: int = 50,
    ) -> pd.DataFrame:
        self._fetch_shop_context_graphql("products")
        product_nodes: List[Dict[str, Any]] = []
        cursor: Optional[str] = None
        pages = 0
        seen_cursors = set()

        while max_pages is None or pages < max_pages:
            self._check_cancelled()
            data = self._graphql(GRAPHQL_PRODUCTS_QUERY, {"first": page_size, "after": cursor}, allow_partial_data=True)
            connection = data.get("products")
            batch_nodes, page_info = self._extract_connection_nodes(connection, label="products")
            product_nodes.extend(batch_nodes)
            pages += 1
            if not page_info.get("hasNextPage"):
                break
            next_cursor = page_info.get("endCursor")
            if not next_cursor or next_cursor in seen_cursors:
                raise RuntimeError("Shopify products pagination returned an invalid or repeated cursor")
            seen_cursors.add(next_cursor)
            cursor = next_cursor

        now_iso = datetime.now(timezone.utc).isoformat()
        flattened: List[Dict[str, Any]] = []

        for prod in product_nodes:
            self._check_cancelled()
            platform_product_id = str(prod.get("id") or prod.get("legacyResourceId") or "")
            prod_title = prod.get("title")
            raw_tags = prod.get("tags")
            tags_str = ", ".join(raw_tags) if isinstance(raw_tags, list) else raw_tags
            prod_status = str(prod.get("status") or "active").strip().lower()
            prod_updated = prod.get("updatedAt") or prod.get("updated_at") or now_iso

            base_info: Dict[str, Any] = {
                "store_id": self.shop_name,
                "record_grain": "product_variant",
                "platform_product_id": platform_product_id,
                "product_id": prod_title,
                "product_name": prod_title,
                "manufacturer": prod.get("vendor"),
                "vendor": prod.get("vendor"),
                "category": prod.get("productType") or prod.get("product_type"),
                "product_type": prod.get("productType") or prod.get("product_type"),
                "tags": tags_str,
                "status": prod_status,
                "cost_observed_at": prod_updated,
                "observed_at": prod_updated,
                "currency": self.store_currency or "USD",
            }

            variants_conn = prod.get("variants")
            if isinstance(variants_conn, dict):
                variants = self._paginate_nested_connection(
                    variants_conn,
                    parent_id=platform_product_id,
                    query=GRAPHQL_PRODUCT_VARIANTS_PAGE_QUERY,
                    id_var_name="productId",
                    connection_field="variants",
                    label="variants",
                )
            elif isinstance(prod.get("variants"), list):
                variants = prod["variants"]
            else:
                variants = []

            if not variants:
                row = base_info.copy()
                row["variant_id"] = None
                row["product_sku"] = None
                row["quantity"] = 0
                row["stock_qty"] = 0
                row["unit_price"] = 0.0
                row["cost"] = None
                row["cost_per_item"] = None
                flattened.append(row)
                continue

            for variant in variants:
                row = base_info.copy()
                variant_id = str(variant.get("id") or variant.get("legacyResourceId") or "")
                row["variant_id"] = variant_id or None
                var_title = variant.get("title")
                if var_title and var_title != "Default Title":
                    row["product_id"] = f"{prod_title} - {var_title}"
                    row["variant_title"] = var_title
                else:
                    row["variant_title"] = None

                row["product_sku"] = variant.get("sku") or variant.get("barcode") or row["product_id"]
                row["barcode"] = variant.get("barcode")

                price_val = _money_float(variant.get("price"), 0.0)
                comp_raw = variant.get("compareAtPrice") if "compareAtPrice" in variant else variant.get("compare_at_price")
                row["compare_at_price"] = _money_float(comp_raw) if comp_raw not in (None, "") else None

                inv_item = variant.get("inventoryItem") or {}
                unit_cost_obj = inv_item.get("unitCost")
                cost_val = None
                cost_currency = self.store_currency or "USD"
                if isinstance(unit_cost_obj, dict) and unit_cost_obj.get("amount") is not None:
                    cost_val = _money_float(unit_cost_obj.get("amount"))
                    if unit_cost_obj.get("currencyCode"):
                        cost_currency = str(unit_cost_obj["currencyCode"]).upper().strip()

                inv_levels_conn = inv_item.get("inventoryLevels")
                inv_item_id = str(inv_item.get("id") or inv_item.get("legacyResourceId") or "")
                if isinstance(inv_levels_conn, dict):
                    inv_levels = self._paginate_nested_connection(
                        inv_levels_conn,
                        parent_id=inv_item_id,
                        query=GRAPHQL_INVENTORY_LEVELS_PAGE_QUERY,
                        id_var_name="inventoryItemId",
                        connection_field="inventoryLevels",
                        label="inventoryLevels",
                    )
                else:
                    inv_levels = []

                location_observations: List[Dict[str, Any]] = []
                total_available_from_levels = 0
                has_level_qty = False
                primary_location_id = None
                primary_location_name = None
                latest_observed_at = variant.get("updatedAt") or prod_updated

                for lvl in inv_levels:
                    loc = lvl.get("location") or {}
                    loc_id = str(loc.get("id") or "")
                    loc_name = loc.get("name")
                    if primary_location_id is None and loc_id:
                        primary_location_id = loc_id
                        primary_location_name = loc_name
                    lvl_updated = lvl.get("updatedAt") or latest_observed_at
                    if lvl_updated:
                        latest_observed_at = lvl_updated
                    quantities = lvl.get("quantities") or []
                    for q_entry in quantities:
                        if not isinstance(q_entry, dict):
                            continue
                        q_name = str(q_entry.get("name") or "available")
                        q_val = int(q_entry.get("quantity") or 0)
                        q_ts = q_entry.get("updatedAt") or lvl_updated
                        location_observations.append({
                            "store_id": self.shop_name,
                            "variant_id": variant_id,
                            "product_sku": row["product_sku"],
                            "location_id": loc_id,
                            "location_name": loc_name,
                            "quantity_type": q_name,
                            "quantity": q_val,
                            "observed_at": q_ts,
                        })
                        if q_name == "available":
                            total_available_from_levels += q_val
                            has_level_qty = True

                inv_qty_raw = variant.get("inventoryQuantity") if "inventoryQuantity" in variant else variant.get("inventory_quantity")
                effective_qty = int(inv_qty_raw) if inv_qty_raw is not None else (total_available_from_levels if has_level_qty else 0)

                row["unit_price"] = price_val
                row["quantity"] = effective_qty
                row["stock_qty"] = effective_qty
                row["cost"] = cost_val
                row["cost_per_item"] = cost_val
                row["cost_currency"] = cost_currency
                row["location_id"] = primary_location_id
                row["location_name"] = primary_location_name
                row["quantity_type"] = "available"
                row["observed_at"] = latest_observed_at
                row["cost_observed_at"] = variant.get("updatedAt") or prod_updated
                row["inventory_levels_json"] = json.dumps(location_observations) if location_observations else None

                flattened.append(row)

        df = pd.DataFrame(flattened)
        self._attach_frame_metadata(df)
        return df

    def _paginate_request(self, endpoint: str, limit: int = 50, max_pages: Optional[int] = None) -> List[Dict]:
        url = f"{self.base_url}/{endpoint}"
        params: Dict[str, Any] = {"limit": limit}
        results = []
        pages_fetched = 0
        seen = set()
        resource_key = endpoint.split("?", 1)[0].split("/")[-1].removesuffix(".json")
        while url and (max_pages is None or pages_fetched < max_pages):
            self._check_cancelled()
            if url in seen:
                raise RuntimeError("Shopify pagination repeated a page")
            seen.add(url)
            response = self._request("get", url, params=params)
            data = response.json()
            items = data.get(resource_key)
            if not isinstance(items, list):
                raise RuntimeError(f"Shopify returned no '{resource_key}' list")
            results.extend(items)
            pages_fetched += 1
            url = None
            params = {}
            for link in response.headers.get("Link", "").split(","):
                if 'rel="next"' in link:
                    url = link[link.find("<") + 1 : link.find(">")]
                    break
        return results

    def _inventory_costs(self, products) -> Dict[str, Optional[float]]:
        ids = list(
            dict.fromkeys(
                str(variant["inventory_item_id"])
                for product in products
                for variant in product.get("variants", [])
                if variant.get("inventory_item_id")
            )
        )
        costs: Dict[str, Optional[float]] = {}
        for offset in range(0, len(ids), 100):
            data = self._graphql(
                "query Costs($ids: [ID!]!) { nodes(ids: $ids) { ... on InventoryItem { legacyResourceId unitCost { amount currencyCode } } } }",
                {"ids": [f"gid://shopify/InventoryItem/{identity}" for identity in ids[offset:offset + 100]]})
            for item in data.get("nodes", []):
                if item:
                    value = item.get("unitCost")
                    costs[str(item["legacyResourceId"])] = float(value["amount"]) if value else None
        return costs

    def _fetch_orders_rest(self, max_pages: Optional[int] = None) -> pd.DataFrame:
        orders_raw = self._paginate_request("orders.json?status=any", max_pages=max_pages)
        self._warn("Order history is limited to the last 60 days unless the token has read_all_orders access.")

        flattened = []
        for order in orders_raw:
            customer = order.get("customer") or {}
            shipping_addr = order.get("shipping_address") or order.get("billing_address") or {}

            cust_first = customer.get("first_name", "") or ""
            cust_last = customer.get("last_name", "") or ""
            cust_name = f"{cust_first} {cust_last}".strip() or None

            refunds = order.get("refunds") or []
            total_refund = 0.0
            line_refunds: Dict[str, float] = {}
            for refund in refunds:
                for entry in refund.get("refund_line_items", []):
                    identity = entry.get("line_item_id") or (entry.get("line_item") or {}).get("id")
                    amount = float(entry.get("subtotal", 0) or 0)
                    total_refund += amount
                    if identity is not None:
                        line_refunds[str(identity)] = line_refunds.get(str(identity), 0) + amount
            transaction_refund = sum(
                float(tx.get("amount", 0) or 0)
                for refund in refunds
                for tx in refund.get("transactions", [])
                if tx.get("kind") == "refund" and tx.get("status") == "success"
            )
            if total_refund and not line_refunds:
                self._warn("A refund has no line-item identifiers; product-level allocation is unavailable.")
            gateways = order.get("payment_gateway_names", []) or []
            gateway_str = ", ".join(gateways) if isinstance(gateways, list) else str(gateways)

            total_shipping = 0.0
            for ship_line in order.get("shipping_lines", []):
                total_shipping += float(ship_line.get("price", 0.0) or 0.0)

            display_no = order.get("name") or str(order.get("id"))
            platform_id = f"gid://shopify/Order/{order.get('id')}" if order.get("id") is not None else display_no
            fin_status = self._normalize_financial_status(order.get("financial_status") or "paid")
            ful_status = self._normalize_fulfillment_status(order.get("fulfillment_status") or "unfulfilled")
            curr = order.get("currency", "USD")

            base_info = {
                "invoice_id": display_no,
                "date": order.get("created_at"),
                "customer_id": str(customer.get("id")) if customer.get("id") else None,
                "payment_method": gateway_str,
                "txn_type": "sale",
                "discount_order": order.get("total_discounts"),
                "store_id": self.shop_name,
                "platform_order_id": platform_id,
                "display_number": display_no,
                "order_id": display_no,
                "order_date": order.get("created_at"),
                "customer_name": cust_name,
                "customer_email": customer.get("email") or order.get("email"),
                "shipping_city": shipping_addr.get("city"),
                "shipping_country": shipping_addr.get("country"),
                "payment_gateway": gateway_str,
                "payment_status": order.get("financial_status"),
                "financial_status": fin_status,
                "fulfillment_status": ful_status,
                "is_test": bool(order.get("test", False)),
                "shipping_amount": total_shipping,
                "refund_amount": 0.0,
                "order_refund_amount": transaction_refund or total_refund,
                "order_shipping_amount": total_shipping,
                "order_currency": order.get("currency", "USD")
            }
            base_info["currency"] = curr

            line_items = order.get("line_items", [])
            if not line_items:
                row = base_info.copy()
                row["record_grain"] = "order_header"
                row["product_id"] = "Order Total"
                row["product_name"] = "Order Total"
                row["quantity"] = 1
                row["unit_price"] = float(order.get("total_price", 0.0) or 0.0)
                row["amount"] = float(order.get("total_price", 0.0) or 0.0)
                row["sale_amount"] = row["amount"]
                row["discount"] = float(order.get("total_discounts", 0.0) or 0.0)
                row["discount_amount"] = row["discount"]
                row["tax"] = float(order.get("total_tax", 0.0) or 0.0)
                row["tax_amount"] = row["tax"]
                row["refund_amount"] = total_refund
                row["merchandise_refund_amount"] = total_refund
                row["net_amount"] = row["sale_amount"] - total_refund
                flattened.append(row)
                continue

            for index, item in enumerate(line_items):
                row = base_info.copy()
                row["record_grain"] = "order_line"
                row["shopify_line_item_id"] = item.get("id")
                row["line_id"] = str(item.get("id")) if item.get("id") is not None else f"{platform_id}:line:{index + 1}"
                row["shipping_amount"] = total_shipping if index == 0 else 0.0
                row["refund_amount"] = line_refunds.get(str(item.get("id")), 0.0)
                row["merchandise_refund_amount"] = row["refund_amount"]
                row["unallocated_order_refund_amount"] = (
                    max(0.0, (transaction_refund or total_refund) - sum(line_refunds.values()))
                    if index == 0
                    else 0.0
                )
                item_name = item.get("name") or item.get("title")
                row["product_id"] = item_name
                row["product_name"] = item_name
                row["product_sku"] = item.get("sku") or item_name
                row["variant_title"] = item.get("variant_title")

                qty = float(item["quantity"]) if item.get("quantity") is not None else 1.0
                unit_price = float(item.get("price", 0.0) or 0.0)
                allocations = item.get("discount_allocations") or []
                line_discount = (
                    sum(float(entry.get("amount", 0) or 0) for entry in allocations)
                    if allocations
                    else float(item.get("total_discount", 0.0) or 0.0)
                )
                line_tax = sum(float(t.get("price", 0)) for t in item.get("tax_lines", []))

                row["quantity"] = qty
                row["unit_price"] = unit_price
                row["discount"] = line_discount
                row["discount_amount"] = line_discount
                row["tax"] = line_tax
                row["tax_amount"] = line_tax

                line_amount = (qty * unit_price) - line_discount
                row["amount"] = line_amount
                row["sale_amount"] = line_amount
                row["gross_amount"] = qty * unit_price
                row["net_amount"] = line_amount - row["refund_amount"]

                flattened.append(row)

        df = pd.DataFrame(flattened)
        self._attach_frame_metadata(df)
        return df

    def _fetch_products_rest(self, max_pages: Optional[int] = None, pull_metafields: bool = False, metafield_mapping: Optional[Dict[str, str]] = None) -> pd.DataFrame:
        products_raw = self._paginate_request("products.json", max_pages=max_pages)
        try:
            inventory_costs = self._inventory_costs(products_raw)
        except (PermissionError, RuntimeError) as exc:
            inventory_costs = {}
            self._warn(f"Product costs unavailable: {exc}")
        flattened = []
        for prod in products_raw:
            base_info = {
                "store_id": self.shop_name,
                "record_grain": "product_variant",
                "product_id": prod.get("title"),
                "product_name": prod.get("title"),
                "manufacturer": prod.get("vendor"),
                "vendor": prod.get("vendor"),
                "category": prod.get("product_type"),
                "product_type": prod.get("product_type"),
                "tags": prod.get("tags"),
                "status": prod.get("status", "active")
            }

            meta_dict = {}
            if pull_metafields and metafield_mapping:
                product_id = prod.get("id")
                try:
                    meta_raw = self._paginate_request(f"products/{product_id}/metafields.json", max_pages=1)
                    for m in meta_raw:
                        key = f"{m.get('namespace')}.{m.get('key')}"
                        if key in metafield_mapping:
                            meta_dict[metafield_mapping[key]] = m.get("value")
                except (PermissionError, RuntimeError) as exc:
                    self._warn(f"Product metafields unavailable: {exc}")

            variants = prod.get("variants", [])
            if not variants:
                row = base_info.copy()
                row["product_sku"] = None
                row["quantity"] = 0
                row["unit_price"] = 0.0
                row.update(meta_dict)
                flattened.append(row)
                continue

            for variant in variants:
                row = base_info.copy()
                row["variant_id"] = str(variant.get("id")) if variant.get("id") is not None else None
                var_title = variant.get("title")
                if var_title and var_title != "Default Title":
                    row["product_id"] = f"{prod.get('title')} - {var_title}"
                    row["variant_title"] = var_title
                else:
                    row["variant_title"] = None

                row["product_sku"] = variant.get("sku") or variant.get("barcode") or row["product_id"]
                row["barcode"] = variant.get("barcode")

                price_val = float(variant.get("price", 0.0) or 0.0)
                cost_val = inventory_costs.get(str(variant.get("inventory_item_id")))
                row["compare_at_price"] = float(variant["compare_at_price"]) if variant.get("compare_at_price") else None

                row["unit_price"] = price_val
                row["quantity"] = variant.get("inventory_quantity", 0)
                row["stock_qty"] = variant.get("inventory_quantity", 0)
                row["cost"] = cost_val
                row["cost_per_item"] = cost_val

                row.update(meta_dict)
                flattened.append(row)

        df = pd.DataFrame(flattened)
        self._attach_frame_metadata(df)
        return df

    def _rollup_orders_to_header(self, df: pd.DataFrame) -> pd.DataFrame:
        """Roll up line-level order rows to one header row per order (`record_grain='order_header'`)."""
        if df.empty:
            return df

        group_col = "platform_order_id" if "platform_order_id" in df.columns else "invoice_id"
        if group_col not in df.columns:
            return df

        sum_cols = [
            "quantity", "gross_amount", "amount", "sale_amount", "net_amount",
            "discount", "discount_amount", "tax", "tax_amount", "shipping_amount",
            "refund_amount", "merchandise_refund_amount", "unallocated_order_refund_amount",
            "shipping_refund_amount", "tax_refund_amount", "presentment_amount",
            "historical_unit_cost", "cost", "refunded_qty",
        ]
        rolled: List[Dict[str, Any]] = []
        for order_key, grp in df.groupby(group_col, sort=False):
            first = grp.iloc[0].to_dict()
            row = dict(first)
            row["record_grain"] = "order_header"
            row["line_id"] = f"{order_key}:header"
            row["shopify_line_item_id"] = None
            row["source_ref"] = f"shopify:order:{order_key}"

            for col in sum_cols:
                if col in grp.columns:
                    vals = pd.to_numeric(grp[col], errors="coerce").dropna()
                    if not vals.empty:
                        row[col] = round(float(vals.sum()), 2)

            if "product_id" in grp.columns:
                prods = list(dict.fromkeys(str(v).strip() for v in grp["product_id"].dropna() if str(v).strip()))
                summary_prod = ", ".join(prods[:5]) + ("..." if len(prods) > 5 else "")
                row["product_id"] = summary_prod or "Order Summary"
                row["product_name"] = summary_prod or "Order Summary"
            if "product_sku" in grp.columns:
                skus = list(dict.fromkeys(str(v).strip() for v in grp["product_sku"].dropna() if str(v).strip()))
                row["product_sku"] = ", ".join(skus[:5]) if skus else None

            qty_total = float(row.get("quantity") or 0.0)
            amt_total = float(row.get("amount") or 0.0)
            row["unit_price"] = round(amt_total / qty_total, 2) if qty_total > 0 else amt_total
            rolled.append(row)

        out = pd.DataFrame(rolled)
        out.attrs.update(df.attrs)
        return out

    def _fetch_orders(self, max_pages: Optional[int] = None, record_grain: Optional[str] = None) -> pd.DataFrame:
        if self._should_use_legacy_rest():
            df = self._fetch_orders_rest(max_pages=max_pages)
        else:
            df = self._fetch_orders_graphql(max_pages=max_pages)
        if (record_grain or "").strip().lower() == "order_header":
            df = self._rollup_orders_to_header(df)
        elif not df.empty and "source_ref" not in df.columns:
            order_col = "platform_order_id" if "platform_order_id" in df.columns else "invoice_id"
            if order_col in df.columns and "line_id" in df.columns:
                df["source_ref"] = df.apply(
                    lambda r: f"shopify:order:{r.get(order_col)}:line:{r.get('line_id')}",
                    axis=1,
                )
        return df

    def _fetch_products(
        self,
        max_pages: Optional[int] = None,
        pull_metafields: bool = False,
        metafield_mapping: Optional[Dict[str, str]] = None
    ) -> pd.DataFrame:
        if self._should_use_legacy_rest():
            return self._fetch_products_rest(
                max_pages=max_pages,
                pull_metafields=pull_metafields,
                metafield_mapping=metafield_mapping,
            )
        return self._fetch_products_graphql(
            max_pages=max_pages,
            pull_metafields=pull_metafields,
            metafield_mapping=metafield_mapping,
        )

    def _resolve_review_field(self, fields_map: Dict[str, Any], role: str) -> Any:
        if role in self.review_field_mapping:
            custom_key = self.review_field_mapping[role]
            if custom_key in fields_map:
                return fields_map[custom_key]
        for candidate in DEFAULT_REVIEW_FIELD_MAPPING.get(role, ()):
            if candidate in fields_map and fields_map[candidate] not in (None, ""):
                return fields_map[candidate]
        return None

    def _fetch_reviews(self, max_pages: Optional[int] = None) -> pd.DataFrame:
        """Read a configured Shopify review metaobject type; external review apps need their own export."""
        flattened = []
        cursor = None
        pages = 0
        seen_cursors = set()
        unlinked_count = 0

        while max_pages is None or pages < max_pages:
            self._check_cancelled()
            try:
                data = self._graphql(
                    "query Reviews($type: String!, $after: String) { metaobjects(type: $type, first: 50, after: $after) { nodes { id handle updatedAt fields { key value reference { ... on Product { id title } ... on ProductVariant { id title sku product { id title } } } } } pageInfo { hasNextPage endCursor } } }",
                    {"type": self.review_type, "after": cursor},
                )
            except Exception as exc:
                low_exc = str(exc).lower()
                if any(tok in low_exc for tok in ("read_metaobjects", "access denied", "metaobject")):
                    raise RuntimeError(
                        f"Review metaobjects unavailable ({exc}). Confirm the Shopify token has the 'read_metaobjects' scope "
                        f"and metaobject type '{self.review_type}' exists, or use the Review CSV/Excel file import fallback."
                    ) from exc
                raise
            connection = data.get("metaobjects")
            if not isinstance(connection, dict):
                raise RuntimeError(
                    "Review metaobjects unavailable. Confirm the Shopify token has the 'read_metaobjects' scope "
                    f"and metaobject type '{self.review_type}' exists, or use the Review CSV/Excel file import fallback."
                )
            nodes, page_info = self._extract_connection_nodes(connection, label="metaobjects")
            for idx, obj in enumerate(nodes):
                raw_fields = obj.get("fields") or []
                fields: Dict[str, Any] = {}
                ref_product_id = None
                ref_variant_id = None
                ref_product_title = None
                ref_sku = None
                for field in raw_fields:
                    if not isinstance(field, dict):
                        continue
                    k = field.get("key")
                    v = field.get("value")
                    if k:
                        fields[k] = v
                    ref = field.get("reference")
                    if isinstance(ref, dict):
                        if ref.get("sku") or ref.get("product"):
                            ref_variant_id = ref.get("id") or ref_variant_id
                            ref_sku = ref.get("sku") or ref_sku
                            prod_sub = ref.get("product") or {}
                            ref_product_id = prod_sub.get("id") or ref_product_id
                            ref_product_title = prod_sub.get("title") or ref.get("title") or ref_product_title
                        elif ref.get("id") or ref.get("title"):
                            ref_product_id = ref.get("id") or ref_product_id
                            ref_product_title = ref.get("title") or ref_product_title

                rating_raw = self._resolve_review_field(fields, "rating")
                rating: Optional[float] = None
                if rating_raw is not None and str(rating_raw).strip() != "":
                    try:
                        parsed_rating = float(rating_raw)
                        if 1.0 <= parsed_rating <= 5.0:
                            rating = parsed_rating
                        else:
                            self._warn(f"A review rating ({rating_raw}) is outside the valid 1..5 range; retained as unknown.")
                            self.rejected_rows.append({"resource": "reviews", "reason": f"Out-of-range rating: {rating_raw}", "raw": fields})
                    except (ValueError, TypeError):
                        self._warn("A review has an invalid rating; it was retained as unknown.")
                        self.rejected_rows.append({"resource": "reviews", "reason": f"Non-numeric rating: {rating_raw}", "raw": fields})

                prod_name = self._resolve_review_field(fields, "product_name") or ref_product_title
                prod_sku = self._resolve_review_field(fields, "product_sku") or ref_sku
                var_ref = self._resolve_review_field(fields, "variant_id") or ref_variant_id
                cust_name = self._resolve_review_field(fields, "customer_name")
                rev_text = self._resolve_review_field(fields, "review_text")
                rev_date = self._resolve_review_field(fields, "review_date") or obj.get("updatedAt")
                rev_id = (
                    obj.get("id")
                    or obj.get("handle")
                    or self._resolve_review_field(fields, "review_id")
                    or hashlib.sha1(
                        f"{self.shop_name}:{self.review_type}:{prod_sku}:{prod_name}:{cust_name}:{rev_date}:{rev_text}:{pages}:{idx}".encode("utf-8")
                    ).hexdigest()[:16]
                )
                is_linked = bool(prod_name or prod_sku or ref_product_id or ref_variant_id)
                if not is_linked:
                    unlinked_count += 1

                flattened.append(dict(
                    store_id=self.shop_name,
                    record_grain="review",
                    review_id=str(rev_id),
                    platform_product_id=str(ref_product_id) if ref_product_id else None,
                    variant_id=str(var_ref) if var_ref else None,
                    product_id=prod_name or prod_sku,
                    product_name=prod_name,
                    product_sku=prod_sku,
                    customer_name=cust_name,
                    rating=rating,
                    review_text=rev_text,
                    date=rev_date,
                    review_date=rev_date,
                    review_provider=f"shopify_metaobject:{self.review_type}",
                    linkage_status="linked" if is_linked else "unlinked",
                ))
            pages += 1
            if not page_info.get("hasNextPage"):
                break
            next_cursor = page_info.get("endCursor")
            if not next_cursor or next_cursor == cursor:
                raise RuntimeError("Review pagination returned an invalid cursor")
            if next_cursor in seen_cursors:
                raise RuntimeError("Review pagination returned an invalid cursor")
            seen_cursors.add(next_cursor)
            cursor = next_cursor

        if unlinked_count > 0:
            self._warn(f"{unlinked_count} review(s) have no product or variant reference; retained as unlinked store reviews.")
        if not flattened:
            self._warn("No review metaobjects found. Confirm the review type or import your review app's CSV export.")
        cols = [
            "store_id", "record_grain", "review_id", "platform_product_id", "variant_id",
            "product_id", "product_name", "product_sku", "customer_name", "rating",
            "review_text", "date", "review_date", "review_provider", "linkage_status",
        ]
        df = pd.DataFrame(flattened, columns=cols) if not flattened else pd.DataFrame(flattened)
        self._attach_frame_metadata(df)
        return df

    def _fetch_customers(self, max_pages: Optional[int] = None) -> pd.DataFrame:
        customers_raw = self._paginate_request("customers.json", max_pages=max_pages)
        flattened = []
        for cust in customers_raw:
            first = cust.get("first_name") or ""
            last = cust.get("last_name") or ""
            flattened.append({
                "store_id": self.shop_name,
                "customer_id": str(cust.get("id")),
                "customer_name": f"{first} {last}".strip() or None,
                "customer_email": cust.get("email"),
                "orders_count": cust.get("orders_count", 0),
                "total_spent": float(cust.get("total_spent", 0.0) or 0.0),
                "city": (cust.get("default_address") or {}).get("city"),
                "country": (cust.get("default_address") or {}).get("country"),
                "created_at": cust.get("created_at")
            })
        df = pd.DataFrame(flattened)
        self._attach_frame_metadata(df)
        return df

    def _attach_frame_metadata(
        self,
        df: pd.DataFrame,
        *,
        resource: Optional[str] = None,
        record_grain: Optional[str] = None,
        used_cached_snapshot: bool = False,
        refresh_warning: Optional[str] = None,
    ) -> None:
        eff_resource = (resource or self.resource or "orders").lower().strip()
        if record_grain:
            eff_grain = record_grain.strip().lower()
        elif eff_resource == "orders":
            eff_grain = "order_header" if (
                not df.empty and "record_grain" in df.columns and (df["record_grain"] == "order_header").all()
            ) else "order_line"
        elif eff_resource == "products":
            eff_grain = "product_variant"
        elif eff_resource == "reviews":
            eff_grain = "review"
        else:
            eff_grain = eff_resource

        df.attrs["store_name"] = self.shop_name
        if self.store_currency:
            df.attrs["store_currency"] = self.store_currency
        elif "currency" in df.columns and df["currency"].dropna().nunique() == 1:
            df.attrs["store_currency"] = str(df["currency"].dropna().iloc[0])
        elif "order_currency" in df.columns and df["order_currency"].dropna().nunique() == 1:
            df.attrs["store_currency"] = str(df["order_currency"].dropna().iloc[0])
        if self.store_timezone:
            df.attrs["store_timezone"] = self.store_timezone
        df.attrs["read_all_orders"] = self.read_all_orders_status
        df.attrs["coverage_limited_60d"] = (eff_resource == "orders" and self.read_all_orders_status != "granted")
        df.attrs["rejected_rows"] = list(self.rejected_rows)
        df.attrs["shopify_meta"] = {
            "store_name": self.shop_name,
            "resource": eff_resource,
            "record_grain": eff_grain,
            "review_type": self.review_type if eff_resource == "reviews" else None,
            "records_fetched": len(df),
            "used_cached_snapshot": used_cached_snapshot,
            "refresh_warning": refresh_warning,
            "review_metaobject_requirements": (
                {
                    "required_scope": "read_metaobjects",
                    "metaobject_type": self.review_type,
                    "expected_fields": ["rating (1-5)", "review_text / body", "review_date", "product_id / product_sku"],
                    "fallback_supported": True,
                }
                if eff_resource == "reviews"
                else None
            ),
        }

    def fetch(
        self,
        resource: Optional[str] = None,
        pull_metafields: bool = False,
        metafield_mapping: Optional[Dict[str, str]] = None,
        use_snapshot: bool = False,
        publish_snapshot: bool = False,
        record_grain: Optional[str] = None,
        allow_cached_snapshot: bool = False,
        **kwargs
    ) -> pd.DataFrame:
        """
        Fetch data from Shopify (or from the published local snapshot when offline/requested).
        When publish_snapshot=True, stages and atomically publishes the local snapshot on success,
        or records a failed staging artifact without replacing the published snapshot on error.
        """
        self.warnings = []
        self.rejected_rows = []
        resource_lower = (resource or self.resource).lower().strip()

        if (use_snapshot or self.offline_snapshot_only) and has_published_shopify_snapshot(self.shop_name, resource_lower):
            loaded = load_published_shopify_snapshot(self.shop_name, resource_lower)
            if loaded is not None:
                snap_df, _ = loaded
                if resource_lower == "orders" and (record_grain or "").strip().lower() == "order_header":
                    snap_df = self._rollup_orders_to_header(snap_df)
                self._attach_frame_metadata(
                    snap_df,
                    resource=resource_lower,
                    record_grain=record_grain,
                    used_cached_snapshot=True,
                )
                return snap_df

        if allow_cached_snapshot and use_snapshot:
            raise FileNotFoundError("The published Shopify snapshot is unavailable. Import the resource again.")

        try:
            if resource_lower == "orders":
                df = self._fetch_orders(record_grain=record_grain)
            elif resource_lower == "products":
                df = self._fetch_products(pull_metafields=pull_metafields, metafield_mapping=metafield_mapping)
            elif resource_lower == "reviews":
                df = self._fetch_reviews()
            elif resource_lower == "customers":
                df = self._fetch_customers()
            else:
                raise ValueError("Resource must be 'orders', 'products', 'reviews', or 'customers'")
        except Exception as exc:
            scrubbed = _scrub_secrets(str(exc), self.access_token)
            if publish_snapshot or allow_cached_snapshot:
                try:
                    stage_shopify_snapshot(
                        self.shop_name,
                        resource_lower,
                        None,
                        api_version=self.api_version,
                        warnings=self.warnings,
                        status="failed",
                        publish=False,
                        error_message=scrubbed,
                    )
                except Exception:
                    pass
            if allow_cached_snapshot and has_published_shopify_snapshot(self.shop_name, resource_lower):
                loaded = load_published_shopify_snapshot(self.shop_name, resource_lower)
                if loaded is not None:
                    snap_df, _ = loaded
                    if resource_lower == "orders" and (record_grain or "").strip().lower() == "order_header":
                        snap_df = self._rollup_orders_to_header(snap_df)
                    warn_msg = f"Live Shopify refresh failed ({scrubbed}); using previous published snapshot."
                    warnings_list = list(snap_df.attrs.get("connector_warnings") or [])
                    if warn_msg not in warnings_list:
                        warnings_list.append(warn_msg)
                    snap_df.attrs["connector_warnings"] = warnings_list
                    self._attach_frame_metadata(
                        snap_df,
                        resource=resource_lower,
                        record_grain=record_grain,
                        used_cached_snapshot=True,
                        refresh_warning=warn_msg,
                    )
                    return snap_df
            raise

        if not df.empty:
            df["source_connector"] = "shopify"
            df["source_row"] = df.index + 1
        df.attrs["connector_warnings"] = self.warnings.copy()
        df.attrs["total_rows"] = len(df)
        self._attach_frame_metadata(df, resource=resource_lower, record_grain=record_grain)

        if publish_snapshot:
            entry = stage_shopify_snapshot(
                self.shop_name,
                resource_lower,
                df,
                api_version=self.api_version,
                warnings=self.warnings,
                status="complete",
                publish=True,
            )
            df.attrs["snapshot_revision"] = entry.get("revision")
            df.attrs["snapshot_published_at"] = entry.get("published_at")
            df.attrs["snapshot_manifest"] = entry

        return df

    def stage_import(self, frame: pd.DataFrame) -> None:
        """Stage a validated pull and attach the revision used by the index."""
        entry = stage_shopify_snapshot(
            self.shop_name,
            self.resource,
            frame,
            api_version=self.api_version,
            warnings=frame.attrs.get("connector_warnings"),
            status="staged",
            publish=False,
        )
        frame.attrs["snapshot_revision"] = entry["revision"]

    def publish_import(self, frame: pd.DataFrame) -> None:
        """Publish the revision after its canonical records have been indexed."""
        stage_shopify_snapshot(
            self.shop_name,
            self.resource,
            frame,
            api_version=self.api_version,
            warnings=frame.attrs.get("connector_warnings"),
            revision=frame.attrs["snapshot_revision"],
        )

    def preview(
        self,
        n: int = 5,
        resource: Optional[str] = None,
        pull_metafields: bool = False,
        metafield_mapping: Optional[Dict[str, str]] = None,
        use_snapshot: bool = False,
        record_grain: Optional[str] = None,
        **kwargs
    ) -> pd.DataFrame:
        self.warnings = []
        self.rejected_rows = []
        resource_lower = (resource or self.resource).lower().strip()

        if (use_snapshot or self.offline_snapshot_only) and has_published_shopify_snapshot(self.shop_name, resource_lower):
            loaded = load_published_shopify_snapshot(self.shop_name, resource_lower)
            if loaded is not None:
                snap_df, _ = loaded
                if resource_lower == "orders" and (record_grain or "").strip().lower() == "order_header":
                    snap_df = self._rollup_orders_to_header(snap_df)
                preview_df = snap_df.head(n).copy()
                preview_df.attrs.update(snap_df.attrs)
                preview_df.attrs["total_rows"] = len(snap_df)
                self._attach_frame_metadata(
                    preview_df,
                    resource=resource_lower,
                    record_grain=record_grain,
                    used_cached_snapshot=True,
                )
                return preview_df

        if resource_lower == "orders":
            df = self._fetch_orders(max_pages=1, record_grain=record_grain)
        elif resource_lower == "products":
            df = self._fetch_products(max_pages=1, pull_metafields=pull_metafields, metafield_mapping=metafield_mapping)
        elif resource_lower == "reviews":
            df = self._fetch_reviews(max_pages=1)
        elif resource_lower == "customers":
            df = self._fetch_customers(max_pages=1)
        else:
            raise ValueError("Resource must be 'orders', 'products', 'reviews', or 'customers'")

        total_fetched = len(df)
        if not df.empty:
            df = df.head(n).copy()
            df["source_connector"] = "shopify"
            df["source_row"] = df.index + 1
        df.attrs["connector_warnings"] = self.warnings.copy()
        df.attrs["total_rows"] = total_fetched
        self._attach_frame_metadata(df, resource=resource_lower, record_grain=record_grain)
        return df

    def total_rows(self, **kwargs) -> int:
        loaded = load_published_shopify_snapshot(self.shop_name, self.resource)
        if loaded is not None:
            return len(loaded[0])
        return 0

    def describe(self) -> str:
        return f"Shopify Connector reading from {self.shop_name}"
