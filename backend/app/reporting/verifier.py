"""Verify structured fact identifiers and grounded report blueprints against deterministic report data.

Free-form numeric prose without structured fact grounding fails closed:
numeric proximity alone cannot verify an ungrounded narrative.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple, Union

try:
    from app.analytics.models import KPIResult, UNIT_CURRENCY, UNIT_PERCENT, UNIT_COUNT
except ImportError:
    KPIResult = None  # type: ignore[assignment,misc]
    UNIT_CURRENCY = "PKR"
    UNIT_PERCENT = "percent"
    UNIT_COUNT = "count"

try:
    from app.reporting.models import ReportData
except ImportError:
    ReportData = None  # type: ignore[assignment,misc]

# ---------------------------------------------------------------------------
# Status literals
# ---------------------------------------------------------------------------
STATUS_VERIFIED = "verified"
STATUS_UNMATCHED = "unmatched"
STATUS_MISMATCH = "mismatch"


@dataclass
class VerifiedClaim:
    """One numeric claim found in the LLM narrative, with its verdict."""

    # The raw substring that contained the number, e.g. "PKR 1,234,567.89"
    matched_text: str

    # Normalised float value extracted from `matched_text`
    extracted_value: float

    # Key/label of the best-matching ground truth figure, or None if unmatched
    matched_kpi_key: Optional[str]

    # "verified" | "unmatched" | "mismatch"
    status: str

    # The engine's ground-truth value (only set when a KPI was found)
    expected_value: Optional[float] = None

    # Human-readable explanation when status != "verified"
    reason: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "matched_text": self.matched_text,
            "extracted_value": self.extracted_value,
            "matched_kpi_key": self.matched_kpi_key,
            "status": self.status,
            "expected_value": self.expected_value,
            "reason": self.reason,
        }


@dataclass
class VerificationReport:
    """Aggregate result of verifying one narrative or blueprint against ground truth."""

    claims: List[VerifiedClaim] = field(default_factory=list)

    @property
    def all_verified(self) -> bool:
        """True only when every claim is verified (no mismatches or unmatched)."""
        return all(c.status == STATUS_VERIFIED for c in self.claims) if self.claims else True

    @property
    def verified_count(self) -> int:
        return sum(1 for c in self.claims if c.status == STATUS_VERIFIED)

    @property
    def unmatched_count(self) -> int:
        return sum(1 for c in self.claims if c.status == STATUS_UNMATCHED)

    @property
    def mismatch_count(self) -> int:
        return sum(1 for c in self.claims if c.status == STATUS_MISMATCH)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "all_verified": self.all_verified,
            "verified_count": self.verified_count,
            "unmatched_count": self.unmatched_count,
            "mismatch_count": self.mismatch_count,
            "claims": [c.to_dict() for c in self.claims],
        }


def _extract_ground_truth_entries(ground_truth: Union[Dict[str, Any], Any]) -> List[Tuple[str, float, str]]:
    """Extract (label, value, unit) tuples from ReportData or a KPI dict."""
    if hasattr(ground_truth, "get_all_verifiable_numbers"):
        return ground_truth.get_all_verifiable_numbers()

    entries: List[Tuple[str, float, str]] = []
    if isinstance(ground_truth, dict):
        for key, res in ground_truth.items():
            val = getattr(res, "value", None)
            if val is None and isinstance(res, dict):
                val = res.get("value")
            unit = getattr(res, "unit", "") or (res.get("unit", "") if isinstance(res, dict) else "")

            if val is not None:
                try:
                    entries.append((key, float(val), unit))
                except (ValueError, TypeError):
                    pass

            # Check breakdowns
            breakdown = getattr(res, "breakdown", None)
            if breakdown is None and isinstance(res, dict):
                breakdown = res.get("breakdown")
            if isinstance(breakdown, list):
                for i, row in enumerate(breakdown):
                    if isinstance(row, dict):
                        for col, v in row.items():
                            if isinstance(v, (int, float)) and not isinstance(v, bool):
                                row_label = str(row.get("name") or row.get("product_id") or row.get("category") or f"{key}_{i}")
                                entries.append((f"{key}:{row_label}:{col}", float(v), unit or UNIT_CURRENCY))

            # Check forecast series
            forecast = getattr(res, "forecast", None)
            if forecast is None and isinstance(res, dict):
                forecast = res.get("forecast")
            if isinstance(forecast, list):
                for pt in forecast:
                    if isinstance(pt, dict):
                        period_label = str(pt.get("period") or "")
                        for f_field, f_val in pt.items():
                            if f_field in ("estimate", "lower", "upper", "value") and isinstance(f_val, (int, float)):
                                entries.append((f"{key}:forecast:{period_label}:{f_field}", float(f_val), unit or UNIT_CURRENCY))

    return entries


def verify(
    narrative: str,
    kpi_results: Union[Dict[str, Any], Any],
) -> VerificationReport:
    """
    Verify *narrative* against *kpi_results* or *ReportData*.

    Returns a VerificationReport with one VerifiedClaim per numeric claim.
    """
    from app.reporting.grounding import (
        GroundedNarrative,
        fact_catalog,
        has_quantity,
        render,
        verify_grounded_prose,
    )

    if isinstance(narrative, GroundedNarrative):
        try:
            if narrative.error:
                raise ValueError(narrative.error)
            catalog = fact_catalog(kpi_results)
            claims_list: List[VerifiedClaim] = []
            meta_by_id = {
                str(m.get("fact_id")): m
                for m in getattr(narrative, "claims_meta", [])
                if isinstance(m, dict) and m.get("fact_id")
            }
            report_period_str = ""
            if hasattr(kpi_results, "period") and getattr(kpi_results, "period") is not None:
                p_obj = getattr(kpi_results, "period")
                report_period_str = f"{getattr(p_obj, 'start', '')}..{getattr(p_obj, 'end', '')}"

            if getattr(narrative, "prose_mode", False):
                # Validate explicitly cited fact IDs exist in catalog
                for key in narrative.fact_ids:
                    if key not in catalog:
                        claims_list.append(
                            VerifiedClaim(
                                key,
                                0.0,
                                None,
                                STATUS_UNMATCHED,
                                None,
                                reason=f"Cited fact_id '{key}' does not exist in ground-truth catalog.",
                            )
                        )
                        continue
                    exp_val, exp_unit, _ = catalog[key]
                    meta = meta_by_id.get(key)
                    if meta:
                        if meta.get("value") is not None:
                            claimed_val = float(meta["value"])
                            if abs(claimed_val - exp_val) > max(0.01, abs(exp_val) * 0.005):
                                claims_list.append(
                                    VerifiedClaim(
                                        key,
                                        claimed_val,
                                        key,
                                        STATUS_MISMATCH,
                                        exp_val,
                                        reason=f"Claimed value {claimed_val} for '{key}' does not match ground truth {exp_val}",
                                    )
                                )
                                continue
                        claimed_unit = str(meta.get("unit") or meta.get("currency") or "").strip()
                        if claimed_unit and exp_unit and claimed_unit.upper() != str(exp_unit).upper():
                            claims_list.append(
                                VerifiedClaim(
                                    key,
                                    exp_val,
                                    key,
                                    STATUS_MISMATCH,
                                    exp_val,
                                    reason=f"Claimed currency/unit '{claimed_unit}' for '{key}' does not match ground truth '{exp_unit}'",
                                )
                            )
                            continue
                        claimed_period = str(meta.get("period") or "").strip()
                        if claimed_period and report_period_str and claimed_period not in report_period_str:
                            claims_list.append(
                                VerifiedClaim(
                                    key,
                                    exp_val,
                                    key,
                                    STATUS_MISMATCH,
                                    exp_val,
                                    reason=f"Claimed period '{claimed_period}' for '{key}' does not match report period '{report_period_str}'",
                                )
                            )
                            continue
                    claims_list.append(VerifiedClaim(key, exp_val, key, STATUS_VERIFIED, exp_val))

                # Also verify EVERY numeric token written inside the prose (with metric + period binding)
                verified_prose, failed_prose = verify_grounded_prose(
                    str(narrative),
                    narrative.fact_ids,
                    catalog,
                    report_period=report_period_str or None,
                )
                seen_verified_keys = {c.matched_kpi_key for c in claims_list if c.status == STATUS_VERIFIED}
                for item in verified_prose:
                    if item["matched_kpi_key"] not in seen_verified_keys:
                        claims_list.append(
                            VerifiedClaim(
                                item["matched_text"],
                                float(item["extracted_value"]),
                                item["matched_kpi_key"],
                                STATUS_VERIFIED,
                                item["expected_value"],
                            )
                        )
                        seen_verified_keys.add(item["matched_kpi_key"])
                for item in failed_prose:
                    status = STATUS_MISMATCH if item.get("matched_kpi_key") else STATUS_UNMATCHED
                    claims_list.append(
                        VerifiedClaim(
                            item["matched_text"],
                            float(item["extracted_value"]),
                            item.get("matched_kpi_key"),
                            status,
                            item.get("expected_value"),
                            reason=item.get("reason"),
                        )
                    )
                return VerificationReport(claims=claims_list)

            # Strict catalog-render verification path (legacy contract)
            expected = render(narrative.fact_ids, narrative.commentary, catalog)
            if str(narrative) != expected:
                raise ValueError("Narrative differs from its grounded facts")
            for key in narrative.fact_ids:
                exp_val, exp_unit, _ = catalog[key]
                meta = meta_by_id.get(key)
                if meta:
                    # Verify value if explicitly asserted
                    if meta.get("value") is not None:
                        claimed_val = float(meta["value"])
                        if abs(claimed_val - exp_val) > max(0.01, abs(exp_val) * 0.005):
                            claims_list.append(
                                VerifiedClaim(
                                    key,
                                    claimed_val,
                                    key,
                                    STATUS_MISMATCH,
                                    exp_val,
                                    reason=f"Claimed value {claimed_val} for '{key}' does not match ground truth {exp_val}",
                                )
                            )
                            continue
                    # Verify unit/currency if explicitly asserted
                    claimed_unit = str(meta.get("unit") or meta.get("currency") or "").strip()
                    if claimed_unit and exp_unit and claimed_unit.upper() != str(exp_unit).upper():
                        claims_list.append(
                            VerifiedClaim(
                                key,
                                exp_val,
                                key,
                                STATUS_MISMATCH,
                                exp_val,
                                reason=f"Claimed currency/unit '{claimed_unit}' for '{key}' does not match ground truth '{exp_unit}'",
                            )
                        )
                        continue
                    # Verify period if explicitly asserted
                    claimed_period = str(meta.get("period") or "").strip()
                    if claimed_period and report_period_str and claimed_period not in report_period_str:
                        claims_list.append(
                            VerifiedClaim(
                                key,
                                exp_val,
                                key,
                                STATUS_MISMATCH,
                                exp_val,
                                reason=f"Claimed period '{claimed_period}' for '{key}' does not match report period '{report_period_str}'",
                            )
                        )
                        continue
                claims_list.append(VerifiedClaim(key, exp_val, key, STATUS_VERIFIED, exp_val))
            return VerificationReport(claims=claims_list)
        except (ValueError, TypeError, KeyError) as exc:
            return VerificationReport(claims=[VerifiedClaim(
                str(narrative), 0.0, None, STATUS_MISMATCH, reason=str(exc)
            )])

    # Legacy free-form numeric prose cannot establish metric/entity/period
    # identity. Fail closed instead of matching a convenient nearby number.
    if has_quantity(narrative):
        return VerificationReport(claims=[
            VerifiedClaim(
                narrative, 0.0, None, STATUS_MISMATCH,
                reason="Numeric prose has no structured fact identifiers; regenerate using the fact catalog."
            ),
            VerifiedClaim(
                narrative, 0.0, None, STATUS_UNMATCHED,
                reason="Numeric prose has no structured fact identifiers; regenerate using the fact catalog."
            )
        ])
    return VerificationReport()


def verify_report_blueprint(
    blueprint: Any,
    report_data: Any,
) -> VerificationReport:
    """
    Verify all numeric claims across an entire dynamic `ReportBlueprint`
    (executive headline, summary, dynamic sections, and action plan) against
    the deterministic ground-truth Fact Catalog.
    """
    from app.reporting.grounding import fact_catalog, verify_grounded_prose

    catalog = fact_catalog(report_data)
    report_period_str = ""
    if hasattr(report_data, "period") and getattr(report_data, "period") is not None:
        p_obj = getattr(report_data, "period")
        report_period_str = f"{getattr(p_obj, 'start', '')}..{getattr(p_obj, 'end', '')}"
    elif getattr(blueprint, "reporting_period", None):
        report_period_str = str(blueprint.reporting_period)
    claims: List[VerifiedClaim] = []
    seen_verified: set[Tuple[str, Optional[str]]] = set()

    def _check_block(text: str, cited_ids: List[str], scope_label: str) -> None:
        if not text or not text.strip():
            return
        ver, fail = verify_grounded_prose(
            text, cited_ids, catalog, report_period=report_period_str or None
        )
        for v in ver:
            sig = (str(v["matched_text"]), v["matched_kpi_key"])
            if sig not in seen_verified:
                seen_verified.add(sig)
                claims.append(
                    VerifiedClaim(
                        matched_text=f"[{scope_label}] {v['matched_text']}",
                        extracted_value=float(v["extracted_value"]),
                        matched_kpi_key=v["matched_kpi_key"],
                        status=STATUS_VERIFIED,
                        expected_value=v["expected_value"],
                    )
                )
        for f in fail:
            status = STATUS_MISMATCH if f.get("matched_kpi_key") else STATUS_UNMATCHED
            claims.append(
                VerifiedClaim(
                    matched_text=f"[{scope_label}] {f['matched_text']}",
                    extracted_value=float(f["extracted_value"]),
                    matched_kpi_key=f.get("matched_kpi_key"),
                    status=status,
                    expected_value=f.get("expected_value"),
                    reason=f.get("reason"),
                )
            )

    top_cited = list(getattr(blueprint, "cited_fact_ids", []) or [])
    _check_block(getattr(blueprint, "report_subtitle", ""), top_cited, "report_subtitle")
    _check_block(getattr(blueprint, "executive_headline", ""), top_cited, "executive_headline")
    _check_block(getattr(blueprint, "executive_summary", ""), top_cited, "executive_summary")

    for sec in getattr(blueprint, "sections", []) or []:
        sec_cited = list(getattr(sec, "cited_fact_ids", []) or []) or top_cited
        sid = getattr(sec, "section_id", "section")
        _check_block(getattr(sec, "title", ""), sec_cited, f"{sid}.title")
        _check_block(getattr(sec, "subtitle", ""), sec_cited, f"{sid}.subtitle")
        _check_block(getattr(sec, "headline_insight", ""), sec_cited, f"{sid}.headline")
        _check_block(getattr(sec, "narrative", ""), sec_cited, f"{sid}.narrative")
        for kp_idx, kp in enumerate(getattr(sec, "key_points", []) or []):
            _check_block(kp, sec_cited, f"{sid}.key_point_{kp_idx + 1}")
        for idx, act in enumerate(getattr(sec, "recommended_actions", []) or []):
            _check_block(act, sec_cited, f"{sid}.action_{idx + 1}")

    for idx, item in enumerate(getattr(blueprint, "action_plan", []) or []):
        act_cited = list(getattr(item, "cited_fact_ids", []) or []) or top_cited
        _check_block(getattr(item, "title", ""), act_cited, f"action_plan_{idx + 1}.title")
        _check_block(getattr(item, "evidence", ""), act_cited, f"action_plan_{idx + 1}.evidence")
        _check_block(getattr(item, "quantified_impact", ""), act_cited, f"action_plan_{idx + 1}.impact")
        _check_block(getattr(item, "recommended_action", ""), act_cited, f"action_plan_{idx + 1}.step")

    for r_idx, risk_txt in enumerate(getattr(blueprint, "risks_and_watchouts", []) or []):
        _check_block(risk_txt, top_cited, f"risk_{r_idx + 1}")

    return VerificationReport(claims=claims)


def sanitize_unverified_blueprint_claims(
    blueprint: Any,
    fallback_blueprint: Any,
    report_data: Any,
) -> Tuple[Any, int]:
    """
    Surgically replace any individual section or summary block whose prose
    still contains an unverified numeric claim after retry with its verified
    deterministic fallback, preserving all verified online insights.
    Returns (blueprint, sanitized_count).
    """
    from app.reporting.grounding import fact_catalog, verify_grounded_prose

    catalog = fact_catalog(report_data)
    report_period_str = ""
    if hasattr(report_data, "period") and getattr(report_data, "period") is not None:
        p_obj = getattr(report_data, "period")
        report_period_str = f"{getattr(p_obj, 'start', '')}..{getattr(p_obj, 'end', '')}"
    elif getattr(blueprint, "reporting_period", None):
        report_period_str = str(blueprint.reporting_period)
    eff_period = report_period_str or None

    sanitized = 0
    top_cited = list(getattr(blueprint, "cited_fact_ids", []) or [])

    _, fail_sub = verify_grounded_prose(getattr(blueprint, "report_subtitle", ""), top_cited, catalog, report_period=eff_period)
    if fail_sub and getattr(fallback_blueprint, "report_subtitle", ""):
        blueprint.report_subtitle = fallback_blueprint.report_subtitle
        sanitized += 1

    _, fail_hl = verify_grounded_prose(getattr(blueprint, "executive_headline", ""), top_cited, catalog, report_period=eff_period)
    if fail_hl and getattr(fallback_blueprint, "executive_headline", ""):
        blueprint.executive_headline = fallback_blueprint.executive_headline
        sanitized += 1

    _, fail_sum = verify_grounded_prose(getattr(blueprint, "executive_summary", ""), top_cited, catalog, report_period=eff_period)
    if fail_sum and getattr(fallback_blueprint, "executive_summary", ""):
        blueprint.executive_summary = fallback_blueprint.executive_summary
        sanitized += 1

    fb_sections = {s.section_id: s for s in (getattr(fallback_blueprint, "sections", []) or [])}
    for sec in getattr(blueprint, "sections", []) or []:
        sec_cited = list(getattr(sec, "cited_fact_ids", []) or []) or top_cited
        fb_sec = fb_sections.get(sec.section_id)
        _, f_title = verify_grounded_prose(sec.title, sec_cited, catalog, report_period=eff_period)
        if f_title and fb_sec:
            sec.title = fb_sec.title
            sanitized += 1
        _, f_sub = verify_grounded_prose(sec.subtitle, sec_cited, catalog, report_period=eff_period)
        if f_sub:
            sec.subtitle = fb_sec.subtitle if fb_sec else ""
            sanitized += 1
        _, f_hl = verify_grounded_prose(sec.headline_insight, sec_cited, catalog, report_period=eff_period)
        if f_hl:
            sec.headline_insight = (
                fb_sec.headline_insight
                if fb_sec
                else re.sub(r"(?<!\w)(?:PKR|USD|EUR|GBP|Rs\.?|\$)?\s*\d[\d,.\-%]*(?!\s*(?:mg|ml|mcg|iu|gm|g|kg)\b)", "[verified in table]", sec.headline_insight)
            )
            sanitized += 1
        _, f_nar = verify_grounded_prose(sec.narrative, sec_cited, catalog, report_period=eff_period)
        if f_nar:
            sec.narrative = fb_sec.narrative if fb_sec else "See verified metrics and deterministic table below for exact figures."
            sanitized += 1
        if getattr(sec, "key_points", None):
            clean_kps = []
            for kp in sec.key_points:
                _, f_kp = verify_grounded_prose(kp, sec_cited, catalog, report_period=eff_period)
                if f_kp:
                    sanitized += 1
                else:
                    clean_kps.append(kp)
            sec.key_points = clean_kps
        clean_actions = []
        for act in sec.recommended_actions:
            _, f_act = verify_grounded_prose(act, sec_cited, catalog, report_period=eff_period)
            if f_act:
                sanitized += 1
                if fb_sec and fb_sec.recommended_actions:
                    continue
            else:
                clean_actions.append(act)
        if not clean_actions and fb_sec and fb_sec.recommended_actions:
            clean_actions = list(fb_sec.recommended_actions)
        sec.recommended_actions = clean_actions

    clean_plan = []
    for item in getattr(blueprint, "action_plan", []) or []:
        act_cited = list(getattr(item, "cited_fact_ids", []) or []) or top_cited
        combined = f"{item.title} {item.evidence} {item.quantified_impact} {item.recommended_action}"
        _, f_item = verify_grounded_prose(combined, act_cited, catalog, report_period=eff_period)
        if not f_item:
            clean_plan.append(item)
        else:
            sanitized += 1
    if not clean_plan and getattr(fallback_blueprint, "action_plan", None):
        blueprint.action_plan = list(fallback_blueprint.action_plan)
    else:
        blueprint.action_plan = clean_plan

    clean_risks = []
    for r_txt in getattr(blueprint, "risks_and_watchouts", []) or []:
        _, f_risk = verify_grounded_prose(r_txt, top_cited, catalog, report_period=eff_period)
        if not f_risk:
            clean_risks.append(r_txt)
        else:
            sanitized += 1
    if not clean_risks and getattr(fallback_blueprint, "risks_and_watchouts", None):
        blueprint.risks_and_watchouts = list(fallback_blueprint.risks_and_watchouts)
    else:
        blueprint.risks_and_watchouts = clean_risks

    return blueprint, sanitized
