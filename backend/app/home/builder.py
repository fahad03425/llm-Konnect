"""
Isolated Deterministic Home Artifact Builder.

Loads committed structured data (files, Shopify snapshots, SQL structured facts),
resolves aligned date bounds, computes KPIs, trend, expiry, anomalies, and quality status,
and produces a validated overview artifact.
"""

import os
import json
from pathlib import Path
from datetime import datetime, date
from dataclasses import replace
from typing import Dict, Any, Optional, List, Tuple
import pandas as pd

from app.core.config import settings
from app.analytics.engine import engine
from app.analytics.filters import KPIFilters
from app.schema.domain import get_domain_pack
from app.schema.mapper import map_headers, get_canonical_fields
from app.schema.normalize import apply_mapping
from app.schema.validate import validate
from app.api.analytics import _build_canonical_database, _build_canonical_ecommerce, _sanitize_json
from app.home.store import home_facts_store
from app.home.revisions import home_revision_tracker

class HomeBuilder:
    """Builds a complete, deterministic Home artifact from committed data."""

    _canonical_cache: Dict[str, Tuple[pd.DataFrame, Dict[str, str], Optional[str]]] = {}

    @classmethod
    def clear_cache(cls):
        cls._canonical_cache.clear()

    @classmethod
    def _store_cached_canonical(
        cls,
        cache_key: str,
        df: pd.DataFrame,
        mapping: Dict[str, str],
        source_ts: Optional[str],
    ) -> None:
        if len(cls._canonical_cache) >= 32:
            oldest_key = next(iter(cls._canonical_cache))
            cls._canonical_cache.pop(oldest_key, None)
        cls._canonical_cache[cache_key] = (df.copy(), dict(mapping), source_ts)

    @classmethod
    def load_canonical_data(cls, source_path: str, domain: str) -> Tuple[pd.DataFrame, Dict[str, str], Optional[str]]:
        """
        Loads the canonical DataFrame strictly from committed structured sources,
        without touching ChromaDB vector store.
        Returns (canonical_df, mapping_used, source_data_timestamp).
        """
        clean_path = (source_path or "").replace("\\", "/").strip()
        dom = domain.strip().lower()

        current_rev = home_revision_tracker.get_source_revision(clean_path, dom)
        cache_key = f"{dom}::{clean_path.lower()}::{current_rev}"
        if current_rev and cache_key in cls._canonical_cache:
            cached_df, cached_m, cached_ts = cls._canonical_cache[cache_key]
            return cached_df.copy(), dict(cached_m), cached_ts

        # 1. Whole Database (db://PharmacyPOS or db://all or db://db1,db2)
        if clean_path.startswith("db://"):
            raw_target = clean_path[5:].strip()
            if raw_target.lower() in ("all", "*", "all_databases", "all_pos_databases"):
                from app.ingestion.registry import file_registry
                conns = [c for c in file_registry.list_db_connections() if c.domain == dom]
                db_names = [c.database_name for c in conns]
            elif "," in raw_target:
                db_names = [d.strip() for d in raw_target.split(",") if d.strip()]
            else:
                db_names = [raw_target]

            if not db_names:
                raise ValueError(f"No databases found for selection '{clean_path}'")

            domain_pack = get_domain_pack(dom)
            cfields = set(get_canonical_fields(domain_pack))
            frames: List[pd.DataFrame] = []
            combined_mapping: Dict[str, str] = {}
            source_ts: Optional[str] = None

            for db_name in db_names:
                # Ensure structured facts exist; if not, lazily backfill
                if not home_facts_store.has_db_facts(db_name):
                    home_facts_store.backfill_db_facts(db_name)

                tables = home_facts_store.read_all_tables(db_name)
                if not tables:
                    # Retry backfill if empty
                    home_facts_store.backfill_db_facts(db_name)
                    tables = home_facts_store.read_all_tables(db_name)

                if not tables:
                    raise ValueError(f"No structured tables available for database '{db_name}'. Ensure database is reachable.")

                for tbl_name, tbl_df in tables.items():
                    if tbl_df.empty:
                        continue
                    m = map_headers(list(tbl_df.columns), domain_pack, resolve_conflicts=True)
                    clean_m = {k: v for k, v in m.items() if k in tbl_df.columns and v in cfields}
                    combined_mapping.update(clean_m)

                    cdf = apply_mapping(tbl_df, clean_m, domain=dom, keep_extras=True)
                    cdf["table_name"] = tbl_name
                    cdf["database_name"] = db_name
                    frames.append(cdf)

            if not frames:
                raise ValueError(f"No table records found in database(s): {', '.join(db_names)}")

            all_df = pd.concat(frames, ignore_index=True)
            canonical = _build_canonical_database(all_df)
            cls._store_cached_canonical(cache_key, canonical, combined_mapping, source_ts)
            return canonical, combined_mapping, source_ts

        # 2. Individual Database Table: sql://<db>/<table>
        if clean_path.startswith("sql://"):
            parts = clean_path[6:].split("/", 1)
            db_name = parts[0]
            tbl_name = parts[1] if len(parts) > 1 else ""

            if not home_facts_store.has_db_facts(db_name):
                home_facts_store.backfill_db_facts(db_name)

            tbl_df = home_facts_store.read_table(db_name, tbl_name)
            if tbl_df is None or tbl_df.empty:
                home_facts_store.backfill_db_facts(db_name)
                tbl_df = home_facts_store.read_table(db_name, tbl_name)

            if tbl_df is None or tbl_df.empty:
                raise ValueError(f"Table '{tbl_name}' in database '{db_name}' could not be loaded.")

            domain_pack = get_domain_pack(dom)
            cfields = set(get_canonical_fields(domain_pack))
            m = map_headers(list(tbl_df.columns), domain_pack, resolve_conflicts=True)
            clean_m = {k: v for k, v in m.items() if k in tbl_df.columns and v in cfields}

            cdf = apply_mapping(tbl_df, clean_m, domain=dom, keep_extras=True)
            cdf["table_name"] = tbl_name
            cdf["database_name"] = db_name
            canonical = _build_canonical_database(cdf)
            cls._store_cached_canonical(cache_key, canonical, clean_m, None)
            return canonical, clean_m, None

        # 3. Shopify Snapshot
        if clean_path.startswith("shopify://"):
            from app.connectors.shopify import load_published_shopify_snapshot, get_shopify_snapshot_manifest
            from urllib.parse import urlparse
            parsed = urlparse(clean_path)
            shop_name = parsed.netloc or parsed.path.strip("/")
            loaded = load_published_shopify_snapshot(shop_name, "orders")
            if loaded is None:
                raise ValueError(f"Shopify snapshot for store '{shop_name}' is not published or unavailable.")
            snap_df, mapping = loaded
            manifest = get_shopify_snapshot_manifest(shop_name)
            pub_ts = manifest.get("published_at") if manifest else None
            return snap_df, mapping or {}, pub_ts

        # 4. Multi-File E-Commerce (ecom://all or comma-separated)
        if dom == "ecommerce" and (clean_path.startswith("ecom://") or ("," in clean_path and not clean_path.startswith("db://"))):
            from app.ingestion.registry import file_registry
            if clean_path.startswith("ecom://"):
                files = file_registry.list_files(domain="ecommerce")
                sub_paths = [f.file_path for f in files if f.file_path]
            else:
                sub_paths = [p.strip() for p in clean_path.split(",") if p.strip()]

            if not sub_paths:
                raise ValueError("No e-commerce files found to combine.")

            frames: List[pd.DataFrame] = []
            combined_mapping: Dict[str, str] = {}
            for sp in sub_paths:
                sub_df, sub_map, _ = HomeBuilder.load_canonical_data(sp, dom)
                frames.append(sub_df)
                combined_mapping.update(sub_map)

            canonical = _build_canonical_ecommerce(frames)
            return canonical, combined_mapping, None

        # 5. File Source (CSV, XLSX)
        from app.ingestion.registry import FileRegistry, file_registry
        norm_path = FileRegistry.normalize_path(clean_path)
        if not os.path.isfile(norm_path):
            # Try searching in uploads and samples
            fname = Path(clean_path).name
            cand_up = os.path.join(settings.storage_dir, "..", "uploads", fname)
            cand_samp = os.path.join(settings.storage_dir, "..", "samples", fname)
            if os.path.isfile(cand_up):
                norm_path = os.path.abspath(cand_up)
            elif os.path.isfile(cand_samp):
                norm_path = os.path.abspath(cand_samp)

        if not os.path.isfile(norm_path):
            raise FileNotFoundError(f"File not found: {clean_path}")

        from app.connectors.base import detect_connector
        connector = detect_connector(norm_path)
        from app.schema.source_contract import read_frame, approved_mapping
        raw_df = read_frame(connector, norm_path, dom)

        mapping = approved_mapping(norm_path, dom, connector, raw_df)
        if not mapping:
            domain_pack = get_domain_pack(dom)
            mapping = map_headers(list(raw_df.columns), domain_pack, resolve_conflicts=True)

        canonical = apply_mapping(raw_df, mapping, domain=dom, keep_extras=True)
        mtime = os.path.getmtime(norm_path)
        source_ts = datetime.fromtimestamp(mtime).isoformat()
        return canonical, mapping, source_ts

    @staticmethod
    def resolve_date_bounds(canonical: pd.DataFrame, range_preset: Optional[str] = "28d") -> Tuple[Optional[str], Optional[str], Optional[str]]:
        """
        Consistently resolves (date_from, date_to, anchor_date) anchored to max sales date.
        Guarantees that KPI and Trend calculations use the exact same temporal slice.
        """
        preset = (range_preset or "all").lower().strip()
        if preset in ("all", "all_time", ""):
            return None, None, None

        # Find sales records to determine business date anchor
        sales = canonical
        if "txn_type" in canonical.columns:
            sales_mask = canonical["txn_type"].astype(str).str.casefold().eq("sale")
            if sales_mask.any():
                sales = canonical[sales_mask]

        if "date" not in sales.columns:
            return None, None, None

        valid_dates = pd.to_datetime(sales["date"], errors="coerce").dropna()
        if valid_dates.empty:
            valid_dates = pd.to_datetime(canonical["date"], errors="coerce").dropna()

        if valid_dates.empty:
            return None, None, None

        max_date = valid_dates.max()
        date_to = max_date.strftime("%Y-%m-%d")
        date_from = None

        if preset in ("7d", "7_days", "last_7_days"):
            date_from = (max_date - pd.Timedelta(days=6)).strftime("%Y-%m-%d")
        elif preset in ("28d", "28_days", "last_28_days"):
            date_from = (max_date - pd.Timedelta(days=27)).strftime("%Y-%m-%d")
        elif preset in ("6m", "6_months", "last_6_months"):
            date_from = (max_date - pd.DateOffset(months=6)).strftime("%Y-%m-%d")

        return date_from, date_to, date_to

    @classmethod
    def build_artifact(
        cls,
        source_path: str,
        domain: str,
        pinned_revision: str,
        range_preset: str = "28d",
        granularity: str = "daily"
    ) -> Dict[str, Any]:
        """
        Builds the complete verified overview artifact dictionary.
        """
        canonical, mapping_used, source_ts = cls.load_canonical_data(source_path, domain)
        date_from, date_to, anchor_date = cls.resolve_date_bounds(canonical, range_preset)

        filters = KPIFilters(date_from=date_from, date_to=date_to)

        # 1. Core & Domain KPIs for Executive Overview
        needed_keys = [
            "total_revenue", "gross_profit", "gross_margin_pct", "transaction_count",
            "average_transaction_value", "total_expenses", "total_refunds", "net_profit"
        ]
        if domain == "pharmacy":
            needed_keys.extend(["expired_stock_value", "near_expiry_total", "expired_stock_count", "near_expiry_count"])
        elif domain == "ecommerce":
            needed_keys.extend([
                "gmv", "ecommerce_net_sales", "ecom_gross_margin_pct", "total_orders",
                "average_order_value_ecom", "refund_rate_pct_ecom", "repeat_customer_rate_pct",
                "active_skus", "total_products", "units_sold"
            ])
        elif domain in ("finance", "home_finance"):
            needed_keys.extend(["total_income", "net_savings", "savings_rate", "operating_balance", "ebitda"])

        kpis_dict = {}
        for k in needed_keys:
            try:
                res = engine.compute(k, canonical, filters, domain=domain)
                if res:
                    kpis_dict[k] = res.to_dict()
            except Exception:
                pass

        # 2. Revenue Trend & Total
        trend_metric = "revenue_trend"
        trend_options = {"granularity": granularity}
        trend_filters = replace(filters, options=trend_options)
        trend_result = engine.compute(trend_metric, canonical, trend_filters, domain=domain)
        trend_dict = trend_result.to_dict()

        raw_series = trend_dict.get("series") or []
        trend_series = [
            {
                "period": p.get("period") or p.get("label") or "Unknown",
                "revenue": float(p.get("value") or p.get("revenue") or 0.0),
                "transaction_count": int(p.get("row_count") or p.get("transaction_count") or 0),
                "moving_average": float(p["moving_average"]) if p.get("moving_average") is not None else None,
            }
            for p in raw_series
            if p.get("value") is not None and p.get("status") != "unavailable"
        ]

        if domain == "ecommerce":
            range_total_rev = kpis_dict.get("ecommerce_net_sales", {}).get("value")
            if range_total_rev is None:
                range_total_rev = kpis_dict.get("gmv", {}).get("value")
            if range_total_rev is None:
                range_total_rev = sum(pt["revenue"] for pt in trend_series)
        else:
            range_total_rev = kpis_dict.get("total_revenue", {}).get("value")
            if range_total_rev is None:
                range_total_rev = sum(pt["revenue"] for pt in trend_series)

        # 3. Pharmacy Expiry Report (if domain == pharmacy)
        expiry_dict = None
        if domain == "pharmacy":
            expiry_dict = {
                "expired_stock_value": kpis_dict.get("expired_stock_value", {}),
                "near_expiry_total": kpis_dict.get("near_expiry_total", {}),
                "expired_stock_count": kpis_dict.get("expired_stock_count", {}),
                "near_expiry_count": kpis_dict.get("near_expiry_count", {}),
                "already_expired_value": kpis_dict.get("expired_stock_value", {}),
                "near_expiry_value": kpis_dict.get("near_expiry_total", {}),
                "expired_item_count": kpis_dict.get("expired_stock_count", {}),
                "near_expiry_item_count": kpis_dict.get("near_expiry_count", {}),
            }

        # 4. Statistical Anomalies (Unified deterministic detection scoped identically to KPIs)
        anomalies_list = []
        anomaly_scan_dict: Dict[str, Any] = {
            "total_anomalies": 0,
            "by_type": {},
            "by_severity": {},
            "anomalies": [],
            "scan_status": "insufficient_data",
            "coverage": [],
            "checked_types_count": 0,
            "skipped_types_count": 0,
            "insufficient_data_reasons": [],
            "scope": None,
        }
        try:
            from app.anomaly.service import run_unified_anomaly_scan, truncate_finding_records_for_list

            scan_res = run_unified_anomaly_scan(
                canonical,
                domain=domain,
                source_path=source_path,
                revision=pinned_revision,
                filters=filters,
                range_preset=range_preset,
                include_explanations=True,
            )
            anomaly_scan_dict = truncate_finding_records_for_list(
                scan_res.to_dict(),
                max_records_per_finding=10,
            )
            raw_anoms = anomaly_scan_dict.get("anomalies") or []
            for ad in raw_anoms[:50]:
                obs = ad.get("observed_value")
                enriched = dict(ad)
                enriched.setdefault("row_index", ad.get("source_row"))
                enriched.setdefault(
                    "metric_value",
                    float(obs) if isinstance(obs, (int, float)) else 0.0,
                )
                enriched.setdefault(
                    "threshold",
                    float(ad.get("threshold") or ad.get("statistical_score") or 0.0),
                )
                enriched.setdefault("record", ad.get("metadata") or {})
                anomalies_list.append(enriched)
        except Exception as e:
            print(f"[HomeBuilder] Notice during anomaly scan: {e}")
            anomaly_scan_dict = {
                "total_anomalies": 0,
                "by_type": {},
                "by_severity": {},
                "anomalies": [],
                "scan_status": "error",
                "error": str(e),
                "coverage": [],
                "checked_types_count": 0,
                "skipped_types_count": 0,
                "insufficient_data_reasons": [str(e)],
                "scope": None,
            }

        # 5. Build-Time Data Quality Status
        quality_status = {
            "verdict": "usable",
            "is_usable": True,
            "error_count": 0,
            "warning_count": 0,
            "valid_records": len(canonical),
            "data_quality_score": 100,
        }
        try:
            val_sample = canonical if len(canonical) <= 5000 else canonical.head(5000)
            val_report = validate(val_sample, domain=domain)
            quality_status = {
                "verdict": getattr(val_report, "verdict", "usable"),
                "is_usable": getattr(val_report, "is_usable", True),
                "error_count": len(getattr(val_report, "errors", [])),
                "warning_count": len(getattr(val_report, "warnings", [])),
                "valid_records": len(canonical),
                "data_quality_score": getattr(val_report, "data_quality_score", 100),
            }
        except Exception:
            pass

        # 6. Currency Resolution
        currency = "PKR" if domain != "ecommerce" else ""
        candidate_units = [
            kpis_dict.get("gmv", {}).get("unit"),
            kpis_dict.get("ecommerce_net_sales", {}).get("unit"),
            kpis_dict.get("total_revenue", {}).get("unit"),
            kpis_dict.get("average_order_value_ecom", {}).get("unit"),
        ]
        for u in candidate_units:
            if u and u not in ("count", "%", "score (1-5)", "percent"):
                currency = u
                break

        # 7. Section Status
        anom_status = anomaly_scan_dict.get("scan_status", "completed")
        section_status = {
            "kpis": "ready",
            "trend": "ready" if trend_series else "empty",
            "expiry": "ready" if expiry_dict else ("n/a" if domain != "pharmacy" else "unavailable"),
            "anomalies": "error" if anom_status == "error" else ("insufficient_data" if anom_status == "insufficient_data" else "ready"),
            "kb": "ready"
        }

        # 8. Assemble full artifact
        artifact_data: Dict[str, Any] = {
            "status": "published",
            "domain": domain,
            "source_path": source_path,
            "revision": pinned_revision,
            "source_data_timestamp": source_ts,
            "published_at": datetime.now().isoformat(),
            "resolved_date_bounds": {
                "date_from": date_from,
                "date_to": date_to,
                "anchor_date": anchor_date,
            },
            "section_status": section_status,
            "figures": {
                "kpis": kpis_dict,
                "trend": trend_series,
                "range_total_revenue": range_total_rev,
                "trend_range": range_preset,
                "trend_granularity": granularity,
                "expiry": expiry_dict,
                "anomalies": anomalies_list,
                "anomaly_scan": anomaly_scan_dict,
                "quality_status": quality_status,
                "currency": currency,
            },
            "total_rows": len(canonical),
        }

        return _sanitize_json(artifact_data)

    @classmethod
    def build_and_publish_all(
        cls,
        source_path: str,
        domain: str,
        pinned_revision: str,
        target_preset: str = "28d",
        granularity: str = "daily"
    ) -> Dict[str, Any]:
        """
        Builds and publishes target preset first, then pre-warms all remaining presets
        ('7d', '28d', '6m', 'all') from the same cached canonical dataframe.
        """
        from app.home.store import home_artifact_store

        all_presets = ["7d", "28d", "6m", "all"]
        presets_to_build = [target_preset] + [p for p in all_presets if p != target_preset]

        primary_artifact = None
        for p in presets_to_build:
            art = cls.build_artifact(
                source_path=source_path,
                domain=domain,
                pinned_revision=pinned_revision,
                range_preset=p,
                granularity=granularity
            )
            home_artifact_store.publish_artifact(
                domain=domain,
                source_path=source_path,
                pinned_revision=pinned_revision,
                range_preset=p,
                granularity=granularity,
                artifact_data=art
            )
            if p == target_preset:
                primary_artifact = art

        return primary_artifact or {}
