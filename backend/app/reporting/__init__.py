"""
Module 6.8 — Verified Report Generator

Public API exports for dual-mode (Offline Dynamic + Online Dynamic) report
generation, claim verification, blueprint planning, and chart rendering.
"Code computes. The planner structures. The LLM interprets & recommends. A verifier checks."
"""

from app.reporting.blueprint import (
    ActionItem,
    BlueprintSection,
    DataCapabilityProfile,
    KPICard,
    ReportBlueprint,
    TableBlock,
)
from app.reporting.charts import render_charts
from app.reporting.models import ReportData
from app.reporting.narrative import generate_narrative
from app.reporting.online_report import build_online_dynamic_blueprint
from app.reporting.pdf_report import build_blueprint_pdf_report, build_pdf_report
from app.reporting.planner import (
    build_offline_dynamic_blueprint,
    compute_domain_enrichments,
    detect_capabilities,
)
from app.reporting.report import (
    ReportResult,
    build_report,
    gather_report_data,
    generate_report,
)
from app.reporting.verifier import (
    STATUS_MISMATCH,
    STATUS_UNMATCHED,
    STATUS_VERIFIED,
    VerificationReport,
    VerifiedClaim,
    verify,
    verify_report_blueprint,
)

__all__ = [
    "ActionItem",
    "BlueprintSection",
    "DataCapabilityProfile",
    "KPICard",
    "ReportBlueprint",
    "TableBlock",
    "ReportData",
    "ReportResult",
    "VerificationReport",
    "VerifiedClaim",
    "STATUS_VERIFIED",
    "STATUS_UNMATCHED",
    "STATUS_MISMATCH",
    "gather_report_data",
    "detect_capabilities",
    "compute_domain_enrichments",
    "build_offline_dynamic_blueprint",
    "build_online_dynamic_blueprint",
    "render_charts",
    "generate_narrative",
    "verify",
    "verify_report_blueprint",
    "build_pdf_report",
    "build_blueprint_pdf_report",
    "build_report",
    "generate_report",
]
