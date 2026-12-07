"""
Module 6.7 (Statistical Anomaly Detection) — models.py

Typed data models for statistical anomaly detection:
- Duplicate invoices (exact duplicates & invoice ID collisions)
- Transaction spikes (via Z-score & IQR analysis)
- Abnormal refund patterns
- Unusual discounts
- Negative or zero pricing
"""

from __future__ import annotations
from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Any, Dict, List, Optional


class AnomalyType(str, Enum):
    DUPLICATE_INVOICE = "duplicate_invoice"
    CONFLICTING_INVOICE_HEADER = "conflicting_invoice_header"
    TRANSACTION_SPIKE = "transaction_spike"
    ABNORMAL_REFUND = "abnormal_refund"
    UNUSUAL_DISCOUNT = "unusual_discount"
    NEGATIVE_OR_ZERO_PRICE = "negative_or_zero_price"
    MARGIN_EROSION = "margin_erosion"
    REFUND_SURGE = "refund_surge"
    REVIEW_RATING_DROP = "review_rating_drop"
    STOCK_MOVEMENT_MISMATCH = "stock_movement_mismatch"
    # Pharmacy (5)
    MEDICINE_DEMAND_ANOMALY = "medicine_demand_anomaly"
    UNUSUAL_QUANTITY = "unusual_quantity"
    MEDICINE_PRICE_ANOMALY = "medicine_price_anomaly"
    STOCK_LEVEL_ANOMALY = "stock_level_anomaly"
    EXPIRY_ANOMALY = "expiry_anomaly"
    # E-commerce / Shopify (4)
    RETURN_RATE_ANOMALY = "return_rate_anomaly"
    REFUND_ANOMALY = "refund_anomaly"
    PRODUCT_SALES_ANOMALY = "product_sales_anomaly"
    SUSPICIOUS_ORDER = "suspicious_order"
    # Finance (1)
    EXPENSE_SPIKE = "expense_spike"


class Severity(str, Enum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


@dataclass
class AnomalyRecordReference:
    """Source-grounded reference to an affected record (file/DB/Shopify)."""

    record_id: str
    source_type: str = "file"  # "file" | "database" | "shopify"
    source_file: str = ""
    sheet_name: Optional[str] = None
    source_row: Optional[int] = None
    table_name: Optional[str] = None
    record_key: Optional[str] = None
    store_id: Optional[str] = None
    order_id: Optional[str] = None
    invoice_id: Optional[str] = None
    product_id: Optional[str] = None
    review_id: Optional[str] = None
    date: Optional[str] = None
    observed_value: Optional[float] = None
    unit: Optional[str] = None
    summary: str = ""
    fields: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class AnomalyCheckCoverage:
    """Coverage & readiness metadata for one deterministic anomaly detector."""

    check_id: str
    label: str
    domain: str
    status: str  # "checked" | "insufficient_data" | "missing_fields"
    records_checked: int = 0
    flagged_count: int = 0
    reason: Optional[str] = None
    missing_columns: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class AnomalyScanScope:
    """Normalized scope of an anomaly scan for stable IDs, caching, and staleness checks."""

    domain: str
    source_path: str
    source_label: str
    source_type: str = "file"
    sheet_name: Optional[str] = None
    table_or_query: Optional[str] = None
    store_id: Optional[str] = None
    revision: str = ""
    range_preset: Optional[str] = None
    date_from: Optional[str] = None
    date_to: Optional[str] = None
    business_filters: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class AnomalyRecord:
    """A single statistically detected anomaly with complete mathematical provenance."""

    id: str
    anomaly_type: AnomalyType
    severity: Severity
    metric_name: str
    observed_value: Any
    expected_range: Optional[str] = None
    statistical_score: Optional[float] = None  # Z-score or IQR distance factor
    method: str = "code_statistical"          # "z-score", "iqr", "frequency_ratio", "collision"
    source_row: Optional[int] = None
    source_file: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)
    explanation: Optional[str] = None
    # Extended evidence & UI review contract fields
    title: str = ""
    description: str = ""
    rule_reason: str = ""
    detector: str = ""
    unit: Optional[str] = None
    reference_value: Optional[float] = None
    threshold: Optional[float] = None
    metric_value: Optional[float] = None
    row_index: Optional[int] = None
    row_ref: Optional[str] = None
    record: Dict[str, Any] = field(default_factory=dict)
    is_grouped: bool = False
    affected_count: int = 1
    affected_records: List[AnomalyRecordReference] = field(default_factory=list)
    affected_records_truncated: bool = False
    unavailable_references_reason: Optional[str] = None
    source_summary: str = ""
    scope: Optional[AnomalyScanScope] = None
    domain: Optional[str] = None
    detected_date: Optional[str] = None
    triage_status: str = "open"  # "open" | "acknowledged" | "dismissed" | "resolved"
    triage_note: Optional[str] = None
    triage_updated_at: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data["anomaly_type"] = self.anomaly_type.value if isinstance(self.anomaly_type, AnomalyType) else str(self.anomaly_type)
        data["severity"] = self.severity.value if isinstance(self.severity, Severity) else str(self.severity)
        data["affected_records"] = [
            r.to_dict() if hasattr(r, "to_dict") else r
            for r in (self.affected_records or [])
        ]
        if hasattr(self.scope, "to_dict"):
            data["scope"] = self.scope.to_dict()
        if not data.get("domain") and isinstance(data.get("scope"), dict):
            data["domain"] = data["scope"].get("domain")
        if not data.get("detected_date"):
            refs = data.get("affected_records") or []
            ref_date = next((r.get("date") for r in refs if isinstance(r, dict) and r.get("date")), None)
            meta_date = (self.metadata or {}).get("date") or (self.metadata or {}).get("period")
            data["detected_date"] = ref_date or (str(meta_date) if meta_date else None)
        # Populate UI-friendly defaults so both legacy and enriched consumers agree
        if data.get("row_index") is None:
            data["row_index"] = self.source_row
        if not data.get("record") and self.metadata:
            data["record"] = dict(self.metadata)
        if data.get("metric_value") is None and isinstance(self.observed_value, (int, float)) and not isinstance(self.observed_value, bool):
            data["metric_value"] = float(self.observed_value)
        if data.get("threshold") is None and isinstance(self.statistical_score, (int, float)):
            data["threshold"] = float(self.statistical_score)
        if not data.get("rule_reason"):
            data["rule_reason"] = self.explanation or self.description or ""
        if not data.get("title"):
            data["title"] = data["anomaly_type"].replace("_", " ").title()
        return data


@dataclass
class AnomalyScanResult:
    """Summary and itemized list of all detected anomalies across a dataset."""

    total_anomalies: int
    by_type: Dict[str, int]
    by_severity: Dict[str, int]
    anomalies: List[AnomalyRecord] = field(default_factory=list)
    domain: str = ""
    total_records_scanned: int = 0
    scan_status: str = "completed"  # "completed" | "partial_coverage" | "insufficient_data"
    coverage: List[AnomalyCheckCoverage] = field(default_factory=list)
    checked_types_count: int = 0
    skipped_types_count: int = 0
    insufficient_data_reasons: List[str] = field(default_factory=list)
    scope: Optional[AnomalyScanScope] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "domain": self.domain,
            "total_records_scanned": self.total_records_scanned,
            "total_anomalies": self.total_anomalies,
            "anomaly_count": self.total_anomalies,
            "by_type": dict(self.by_type),
            "summary_by_type": dict(self.by_type),
            "by_severity": dict(self.by_severity),
            "summary_by_severity": dict(self.by_severity),
            "scan_status": self.scan_status,
            "checked_types_count": self.checked_types_count,
            "skipped_types_count": self.skipped_types_count,
            "insufficient_data_reasons": list(self.insufficient_data_reasons),
            "coverage": [c.to_dict() if hasattr(c, "to_dict") else c for c in (self.coverage or [])],
            "scope": self.scope.to_dict() if hasattr(self.scope, "to_dict") else self.scope,
            "anomalies": [a.to_dict() for a in self.anomalies],
        }
