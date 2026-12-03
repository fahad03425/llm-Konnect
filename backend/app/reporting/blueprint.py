"""
Module 6.8 — Typed Blueprint Models for Dual-Mode Dynamic Reporting.

Defines the single structured representation (`ReportBlueprint`) shared by:
- Phase 1: Offline Dynamic Planner (`planner.py`)
- Phase 2: Online Dynamic Report Engine (`online_report.py`)
- Phase 3: Unified Publication Renderer (`report.py` HTML + `pdf_report.py` PDF)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

PRIORITY_CRITICAL = "critical"
PRIORITY_HIGH = "high"
PRIORITY_WATCH = "watch"
PRIORITY_HEALTHY = "healthy"
PRIORITY_INFO = "info"

VALID_REPORT_FOCUSES = (
    "auto",
    "executive_overview",
    "inventory_working_capital",
    "profitability_margins",
    "risk_audit",
)

VALID_RANGE_PRESETS = ("7d", "30d", "90d", "all", "custom")


@dataclass
class DataCapabilityProfile:
    """Detected analytical dimensions actually present in the selected source."""

    domain: str = "pharmacy"
    currency: str = "PKR"
    row_count: int = 0
    date_span_days: int = 0
    has_dates: bool = False
    has_period_comparison: bool = False
    has_revenue: bool = False
    has_cost_margin: bool = False
    has_transactions: bool = False
    has_branches: bool = False
    has_products: bool = False
    has_categories: bool = False
    has_payment_mix: bool = False
    has_expiry: bool = False
    has_suppliers: bool = False
    has_dead_stock: bool = False
    has_stock_levels: bool = False
    has_reorder_alerts: bool = False
    has_cashiers: bool = False
    has_debtors: bool = False
    has_hourly_traffic: bool = False
    has_daily_traffic: bool = False
    has_refunds: bool = False
    has_discounts: bool = False
    has_customers: bool = False
    has_repeat_customers: bool = False
    has_fulfillment: bool = False
    has_reviews: bool = False
    has_anomalies: bool = False

    def active_dimensions(self) -> List[str]:
        dim_flags = [
            ("revenue", self.has_revenue),
            ("cost_margin", self.has_cost_margin),
            ("period_comparison", self.has_period_comparison),
            ("branches", self.has_branches),
            ("products", self.has_products),
            ("categories", self.has_categories),
            ("payment_mix", self.has_payment_mix),
            ("expiry", self.has_expiry),
            ("suppliers", self.has_suppliers),
            ("dead_stock", self.has_dead_stock),
            ("reorder_alerts", self.has_reorder_alerts),
            ("cashiers", self.has_cashiers),
            ("debtors", self.has_debtors),
            ("hourly_traffic", self.has_hourly_traffic),
            ("daily_traffic", self.has_daily_traffic),
            ("refunds", self.has_refunds),
            ("discounts", self.has_discounts),
            ("repeat_customers", self.has_repeat_customers),
            ("fulfillment", self.has_fulfillment),
            ("reviews", self.has_reviews),
            ("anomalies", self.has_anomalies),
        ]
        return [name for name, active in dim_flags if active]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "domain": self.domain,
            "currency": self.currency,
            "row_count": self.row_count,
            "date_span_days": self.date_span_days,
            "active_dimensions": self.active_dimensions(),
            "has_period_comparison": self.has_period_comparison,
            "has_cost_margin": self.has_cost_margin,
            "has_expiry": self.has_expiry,
            "has_suppliers": self.has_suppliers,
            "has_dead_stock": self.has_dead_stock,
            "has_reorder_alerts": self.has_reorder_alerts,
            "has_refunds": self.has_refunds,
            "has_fulfillment": self.has_fulfillment,
            "has_reviews": self.has_reviews,
            "has_anomalies": self.has_anomalies,
        }


@dataclass
class KPICard:
    """Single KPI stat card for the executive dashboard grid."""

    key: str
    label: str
    value_formatted: str
    raw_value: Optional[float] = None
    unit: str = ""
    delta_pct: Optional[float] = None
    delta_label: Optional[str] = None
    status: str = "neutral"  # positive | negative | warning | neutral

    def to_dict(self) -> Dict[str, Any]:
        return {
            "key": self.key,
            "label": self.label,
            "value_formatted": self.value_formatted,
            "raw_value": self.raw_value,
            "unit": self.unit,
            "delta_pct": self.delta_pct,
            "delta_label": self.delta_label,
            "status": self.status,
        }


@dataclass
class TableBlock:
    """Structured tabular artifact embedded inside a report section."""

    title: str
    headers: List[str]
    rows: List[List[str]]
    alignments: List[str] = field(default_factory=list)
    caption: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "title": self.title,
            "headers": list(self.headers),
            "rows": [list(r) for r in self.rows],
            "alignments": list(self.alignments),
            "caption": self.caption,
        }


@dataclass
class BlueprintSection:
    """One dynamically selected and prioritized analytical section."""

    section_id: str
    title: str
    subtitle: str = ""
    priority: str = PRIORITY_INFO
    urgency_score: float = 50.0
    headline_insight: str = ""
    narrative: str = ""
    key_points: List[str] = field(default_factory=list)
    recommended_actions: List[str] = field(default_factory=list)
    chart_keys: List[str] = field(default_factory=list)
    tables: List[TableBlock] = field(default_factory=list)
    cited_fact_ids: List[str] = field(default_factory=list)
    callout_tone: str = "gold"  # gold | green | orange | red | navy

    def to_dict(self) -> Dict[str, Any]:
        return {
            "section_id": self.section_id,
            "title": self.title,
            "subtitle": self.subtitle,
            "priority": self.priority,
            "urgency_score": round(float(self.urgency_score), 1),
            "headline_insight": self.headline_insight,
            "narrative": self.narrative,
            "key_points": list(self.key_points),
            "recommended_actions": list(self.recommended_actions),
            "chart_keys": list(self.chart_keys),
            "tables": [t.to_dict() for t in self.tables],
            "cited_fact_ids": list(self.cited_fact_ids),
            "callout_tone": self.callout_tone,
        }


@dataclass
class ActionItem:
    """Prioritized, owner-executable business recommendation."""

    priority: str  # P1 | P2 | P3
    horizon: str  # Immediate (24-48h) | This Week | This Month
    focus_area: str
    title: str
    evidence: str
    quantified_impact: str
    recommended_action: str
    cited_fact_ids: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "priority": self.priority,
            "horizon": self.horizon,
            "focus_area": self.focus_area,
            "title": self.title,
            "evidence": self.evidence,
            "quantified_impact": self.quantified_impact,
            "recommended_action": self.recommended_action,
            "cited_fact_ids": list(self.cited_fact_ids),
        }


@dataclass
class ReportBlueprint:
    """Complete dynamic specification driving HTML/PDF rendering and verification."""

    report_title: str
    report_subtitle: str
    business_name: str
    domain: str
    currency: str
    reporting_period: str
    source_label: str
    generation_mode: str = "offline_dynamic"  # offline_dynamic | online_dynamic | offline_fallback
    narrative_source: str = "deterministic"  # ollama | online_llm | deterministic
    report_focus: str = "auto"
    range_preset: str = "all"
    provider_used: Optional[str] = None
    model_used: Optional[str] = None
    executive_headline: str = ""
    executive_summary: str = ""
    revenue_bridge_note: Optional[str] = None
    kpi_cards: List[KPICard] = field(default_factory=list)
    sections: List[BlueprintSection] = field(default_factory=list)
    action_plan: List[ActionItem] = field(default_factory=list)
    risks_and_watchouts: List[str] = field(default_factory=list)
    methodology_notes: List[str] = field(default_factory=list)
    capability_profile: DataCapabilityProfile = field(default_factory=DataCapabilityProfile)
    cited_fact_ids: List[str] = field(default_factory=list)
    drilldown_tables: List[TableBlock] = field(default_factory=list)

    def required_chart_keys(self) -> List[str]:
        keys: List[str] = []
        for sec in self.sections:
            for ck in sec.chart_keys:
                if ck and ck not in keys:
                    keys.append(ck)
        return keys

    def to_dict(self) -> Dict[str, Any]:
        return {
            "report_title": self.report_title,
            "report_subtitle": self.report_subtitle,
            "business_name": self.business_name,
            "domain": self.domain,
            "currency": self.currency,
            "reporting_period": self.reporting_period,
            "source_label": self.source_label,
            "generation_mode": self.generation_mode,
            "narrative_source": self.narrative_source,
            "report_focus": self.report_focus,
            "range_preset": self.range_preset,
            "provider_used": self.provider_used,
            "model_used": self.model_used,
            "executive_headline": self.executive_headline,
            "executive_summary": self.executive_summary,
            "revenue_bridge_note": self.revenue_bridge_note,
            "kpi_cards": [c.to_dict() for c in self.kpi_cards],
            "sections": [s.to_dict() for s in self.sections],
            "sections_included": [s.section_id for s in self.sections],
            "action_plan": [a.to_dict() for a in self.action_plan],
            "risks_and_watchouts": list(self.risks_and_watchouts),
            "methodology_notes": list(self.methodology_notes),
            "capability_profile": self.capability_profile.to_dict(),
            "cited_fact_ids": list(self.cited_fact_ids),
            "drilldown_tables": [t.to_dict() for t in self.drilldown_tables],
        }
