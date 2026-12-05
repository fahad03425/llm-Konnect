"""
Module 6.3 (Schema Mapping) — mapper.py
Pharmacy-first, offline. No LLM calls. Deterministic: same input → same output every run.

Provides:
  - suggest_mapping(): full pipeline (exact → synonym → fuzzy → value-inference)
  - apply_mapping(): re-exported from normalize.py for convenience
  - map_headers(): legacy thin wrapper (kept for backward compat with routes /normalize)
"""
import re
import difflib
from typing import Dict, List, Optional, Any, Tuple
from pydantic import BaseModel
from app.schema.domain import DomainPack
from app.schema.canonical import CORE_FIELDS
from app.schema.normalize import apply_mapping


# ---------------------------------------------------------------------------
# Public data models
# ---------------------------------------------------------------------------

class MappingSuggestion(BaseModel):
    """Per-column suggestion from suggest_mapping."""
    source_column: str
    canonical_field: Optional[str] = None
    confidence: float = 0.0   # 0..1; <0.5 → unmapped
    reason: str = ""


class MappingProposal(BaseModel):
    """
    Serializable output of suggest_mapping, ready for the frontend
    confirmation UI or the /api/sources/preview endpoint.
    """
    columns: List[str]
    suggestions: List[MappingSuggestion]
    preview_rows: List[Dict[str, Any]]
    unmapped_fields: List[str]          # canonical fields with no source column
    required_fields_missing: List[str]  # required fields that are still unmapped


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _normalize_header_string(h: str) -> str:
    """
    Normalize a raw header string for matching.
    • lowercase + strip
    • remove punctuation (keeps Unicode letters so Urdu script survives)
    • collapse whitespace
    """
    if not isinstance(h, str):
        return ""
    h = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", h)
    h = h.lower().strip()
    # Remove punctuation (ASCII only) — keep Unicode word chars intact
    # Spreadsheet/database exports commonly encode compound labels as snake
    # case (Quantity_Sold, Unit_Cost_Price_USD). Treat underscores as word
    # separators so those headers receive the same synonym matching as their
    # human-readable equivalents.
    h = h.replace("_", " ")
    h = re.sub(r'[^\w\s]', '', h, flags=re.UNICODE)
    h = re.sub(r'\s+', ' ', h).strip()
    return h


def get_canonical_fields(domain_pack: Optional[DomainPack] = None) -> List[str]:
    """Return all canonical fields: core + domain-pack extras."""
    fields = list(CORE_FIELDS)
    if domain_pack:
        fields.extend(domain_pack.extra_fields)
    return fields


def _build_synonym_lookup(domain_pack: Optional[DomainPack]) -> Dict[str, str]:
    """
    Build {normalized_synonym: canonical_field} from the domain pack.
    Core fields themselves are added as synonyms (with underscore and space form).
    """
    lookup: Dict[str, str] = {}
    if domain_pack:
        for canonical_field, raw_synonyms in domain_pack.header_synonyms.items():
            for syn in raw_synonyms:
                norm = _normalize_header_string(syn)
                if norm:
                    if norm not in lookup:
                        lookup[norm] = canonical_field
                    elif lookup[norm] != canonical_field:
                        lookup[norm] = ""
    return {key: value for key, value in lookup.items() if value}


def _infer_from_values(
    values: List[Any],
    canonical_fields: List[str],
) -> Tuple[Optional[str], float, str]:
    """
    Value-only inference is deliberately disabled: types do not establish semantics.
    Opaque columns remain unmapped for review.

    Returns (canonical_field | None, confidence, reason).
    This compatibility helper never assigns a business role from value shape alone.
    """
    # Value shape cannot establish business meaning: 200 may be a key,
    # quantity, price or balance; Panadol 500mg is not an invoice identifier.
    # Keep opaque columns for explicit review rather than auto-accepting a guess.
    return None, 0.0, "Values alone do not establish a business field; review required"


def _resolve_conflicts(suggestions_map: Dict[str, MappingSuggestion]) -> None:
    """
    Guarantee one-to-one: if multiple source columns map to the same
    canonical field, keep the highest-confidence one; zero out the rest.
    Mutates suggestions_map in place.
    """
    field_to_suggs: Dict[str, List[MappingSuggestion]] = {}
    for sugg in suggestions_map.values():
        if sugg.canonical_field:
            field_to_suggs.setdefault(sugg.canonical_field, []).append(sugg)

    for field, suggs in field_to_suggs.items():
        if len(suggs) <= 1:
            continue
        # Sort descending by confidence, then alphabetically by source_column for determinism
        suggs.sort(key=lambda s: (-s.confidence, _normalize_header_string(s.source_column) != _normalize_header_string(s.canonical_field or ""), s.source_column))
        for loser in suggs[1:]:
            loser.canonical_field = None
            loser.confidence = 0.0
            loser.reason = (
                f"Conflict: '{suggs[0].source_column}' claimed '{field}' "
                f"with higher confidence ({suggs[0].confidence:.2f})"
            )


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def suggest_mapping(
    columns: List[str],
    sample_rows: List[Dict[str, Any]],
    domain_pack: Optional[DomainPack] = None,
    resolve_conflicts: bool = True,
) -> MappingProposal:
    """
    Auto-suggest a canonical mapping for the given source columns.

    Pipeline (in priority order):
      1. Exact match against canonical field names (e.g. "date" → date).
      2. Exact match against domain-pack synonym table (e.g. "qty" → quantity).
      3. Fuzzy match using difflib against canonical fields AND synonyms.
         Threshold: ≥0.86 ratio. Ties broken by score then alpha order.
      4. Value-based inference on sample_rows as a last resort.

    One canonical field is assigned to at most one source column (if resolve_conflicts=True).
    Confidence < 0.5 → suggestion is None (safer than a wrong guess).

    Args:
        columns:           Raw column names from the source.
        sample_rows:       Small preview rows ({col: value}). Used for inference.
        domain_pack:       Active domain pack (e.g. PharmacyDomainPack). None = core only.
        resolve_conflicts: Whether to enforce 1-to-1 canonical field mapping (default: True).

    Returns:
        MappingProposal with per-column suggestions + metadata.
    """
    if not isinstance(columns, list):
        raise ValueError("columns must be a list of strings")

    canonical_fields = get_canonical_fields(domain_pack)
    synonyms = _build_synonym_lookup(domain_pack)
    is_commerce = domain_pack is not None and domain_pack.name == "ecommerce"

    # Pre-build normalized canonical targets once (avoid repeated work in loops)
    norm_canonical = [(cf, _normalize_header_string(cf)) for cf in canonical_fields]

    suggestions_map: Dict[str, MappingSuggestion] = {}

    for col in columns:
        col_str = str(col) if col is not None else ""

        # Skip unnamed / blank columns
        if not col_str.strip() or col_str.startswith("Unnamed:"):
            suggestions_map[col_str] = MappingSuggestion(
                source_column=col_str,
                canonical_field=None,
                confidence=0.0,
                reason="Unnamed/blank column — skipped",
            )
            continue

        header = col_str
        if is_commerce:
            # Keep explicit unit markers and support hyphenated export labels.
            header = re.sub(r"[‐‑–—-]+", " ", header).replace("%", " pct")
        norm_raw = _normalize_header_string(header)
        best_field: Optional[str] = None
        best_conf: float = 0.0
        reason: str = ""

        # --- Stage 1: Exact match on canonical field names ---
        for cf, cf_spaced in norm_canonical:
            if norm_raw in (cf, cf_spaced):
                best_field = cf
                best_conf = 1.0
                reason = "Exact match with canonical field name"
                break

        # --- Stage 2: Exact match in synonym table ---
        if not best_field:
            if norm_raw in synonyms:
                best_field = synonyms[norm_raw]
                best_conf = 1.0
                reason = "Exact match with known synonym"

        if is_commerce and norm_raw == "discount":
            populated = [
                str(value).strip()
                for row in sample_rows
                if (value := row.get(col_str)) is not None and str(value).strip()
            ]
            if populated and any("%" in value for value in populated):
                if all("%" in value for value in populated):
                    best_field, best_conf = "discount_pct", 1.0
                    reason = "Discount values explicitly contain percent signs"
                else:
                    best_field, best_conf = None, 0.0
                    reason = "Discount values mix percentage and unmarked units; review required"

        # Reference identifiers, status flags and totals with explicit units
        # must not acquire unrelated semantics through spelling similarity.
        protected = bool(re.search(r"\b(?:id|code|flag|active|enabled|disable|disabled|returned|mode|index)\b", norm_raw))
        if is_commerce:
            protected |= norm_raw == "discount" or bool(
                re.search(r"\b(?:percent|percentage|pct|profit|margin|shipping|freight)\b", norm_raw)
            )
        # --- Stage 3: Fuzzy match ---
        if not best_field and not protected:
            best_fuzzy_field: Optional[str] = None
            best_fuzzy_score: float = 0.0

            # Check against canonical field names (underscore and space form)
            for cf, cf_spaced in norm_canonical:
                for target in (cf, cf_spaced):
                    score = difflib.SequenceMatcher(None, norm_raw, target).ratio()
                    if score > best_fuzzy_score or (
                        score == best_fuzzy_score and (best_fuzzy_field or "") > cf
                    ):
                        best_fuzzy_score = score
                        best_fuzzy_field = cf

            # Check against synonyms
            for syn, cf in synonyms.items():
                score = difflib.SequenceMatcher(None, norm_raw, syn).ratio()
                if score > best_fuzzy_score or (
                    score == best_fuzzy_score and (best_fuzzy_field or "") > cf
                ):
                    best_fuzzy_score = score
                    best_fuzzy_field = cf

            # Keep fuzzy mapping for genuine typos, but require a strong
            # similarity. A permissive 0.75 threshold incorrectly maps unrelated
            # fields such as Province -> unit_price and Total_Tax -> total_qty.
            if best_fuzzy_score >= 0.86 and best_fuzzy_field:
                best_field = best_fuzzy_field
                best_conf = round(best_fuzzy_score, 4)
                reason = f"Fuzzy match (ratio={best_fuzzy_score:.2f})"

        # --- Stage 4: Value-based inference (last resort) ---
        if not best_field:
            col_values = [row.get(col_str) for row in sample_rows]
            inf_field, inf_conf, inf_reason = _infer_from_values(col_values, canonical_fields)
            if inf_field and inf_conf > best_conf:
                best_field = inf_field
                best_conf = inf_conf
                reason = inf_reason

        # --- Confidence gate: below 0.5 → leave unmapped ---
        if best_conf < 0.5:
            best_field = None
            best_conf = 0.0
            reason = reason or "No confident match found (confidence below threshold)"

        suggestions_map[col_str] = MappingSuggestion(
            source_column=col_str,
            canonical_field=best_field,
            confidence=best_conf,
            reason=reason,
        )

    # Generic relational context: distinguish customer receivables from vendor
    # payables and purchase event dates from bookkeeping modification dates.
    normalized = {_normalize_header_string(str(c)): str(c) for c in columns}
    if domain_pack and getattr(domain_pack, "name", "") == "pharmacy":
        customer = bool({"customer", "customer id", "customer name", "patient name"} & normalized.keys())
        supplier = bool({"vendor id", "supplier id", "supplier name"} & normalized.keys())
        contextual = {}
        if customer != supplier:
            contextual["amount due"] = "customer_balance" if customer else "supplier_payable_amount"
            contextual["due date"] = "customer_due_date" if customer else "supplier_payment_due_date"
        if supplier and ("paid amount" in normalized or "grand total" in normalized or "total" in normalized):
            for candidate in ("delivery date", "sent date"):
                if candidate in normalized:
                    contextual[candidate] = "date"
                    break
        if {"quantity", "purchase price", "sale price"} <= normalized.keys():
            contextual["sale price"] = "unit_price"
        if supplier and "total" in normalized and "quantity" not in normalized:
            contextual["total"] = "invoice_total"
            contextual["sub total"] = "sales_subtotal"
        # Distinguish line discounts/taxes from invoice-level adjustments.
        contextual.update({"total discount": "invoice_discount", "total tax": "invoice_tax"})
        for source, target in contextual.items():
            if source in normalized and target in canonical_fields:
                column = normalized[source]
                suggestions_map[column] = MappingSuggestion(
                    source_column=column, canonical_field=target, confidence=1.0,
                    reason="Relational schema context establishes field meaning")

    # Product-pricing catalog exports use "Discount" for a percentage label
    # (for example "10% Off"), while POS ledgers commonly use it for a money
    # amount. The paired before/after price columns disambiguate this schema.
    normalized_headers = {_normalize_header_string(str(c)) for c in columns}
    has_price_before = bool({"price before", "price_before"} & normalized_headers)
    has_price_after = bool({"price after", "price_after"} & normalized_headers)
    is_pricing_catalog = has_price_before and has_price_after
    if is_pricing_catalog and domain_pack and getattr(domain_pack, "name", "") == "pharmacy":
        for source_column in columns:
            if _normalize_header_string(str(source_column)) == "discount":
                suggestions_map[str(source_column)] = MappingSuggestion(
                    source_column=str(source_column),
                    canonical_field="discount_pct",
                    confidence=1.0,
                    reason="Catalog schema: Discount is a percent paired with before/after prices",
                )

    # When both a product code and a human-readable product name are present,
    # keep the label in the legacy product_id slot used by analytics and
    # preserve the code separately. Without this paired-column rule, both
    # columns claim product_id and alphabetical conflict resolution can retain
    # the opaque code while dropping the name.
    if domain_pack and "product_code" in canonical_fields:
        normalized_by_column = {
            str(column): _normalize_header_string(str(column)) for column in columns
        }
        brand_columns = [
            column for column, normalized in normalized_by_column.items()
            if re.search(r"\bbrand name\b|\bbrand\b", normalized)
        ]
        name_columns = [
            column for column, normalized in normalized_by_column.items()
            if re.search(r"\bproduct name\b|\bmedicine name\b|\bitem name\b|\bdrug name\b", normalized)
        ]
        code_columns = [
            column for column, normalized in normalized_by_column.items()
            if re.search(r"\bproduct id\b|\bmedicine id\b|\bitem id\b|\bdrug id\b|\bsku\b", normalized)
        ]
        if brand_columns and name_columns:
            brand_col = brand_columns[0]
            name_col = name_columns[0]
            if brand_col in suggestions_map and name_col in suggestions_map:
                suggestions_map[brand_col] = MappingSuggestion(
                    source_column=brand_col,
                    canonical_field="product_id",
                    confidence=1.0,
                    reason="Paired schema: Brand name assigned to primary product identity",
                )
                suggestions_map[name_col] = MappingSuggestion(
                    source_column=name_col,
                    canonical_field="description",
                    confidence=1.0,
                    reason="Paired schema: Full medicine name assigned to description",
                )
        elif name_columns and code_columns:
            name_column = name_columns[0]
            code_column = code_columns[0]
            if name_column in suggestions_map and code_column in suggestions_map:
                suggestions_map[name_column] = MappingSuggestion(
                    source_column=name_column,
                    canonical_field="product_id",
                    confidence=1.0,
                    reason="Paired product schema: retain human-readable name as product identity",
                )
                suggestions_map[code_column] = MappingSuggestion(
                    source_column=code_column,
                    canonical_field="product_code",
                    confidence=1.0,
                    reason="Paired product schema: preserve source product identifier separately",
                )

    # --- Conflict resolution ---
    if resolve_conflicts:
        _resolve_conflicts(suggestions_map)

    suggestions = list(suggestions_map.values())
    mapped_canonical = {s.canonical_field for s in suggestions if s.canonical_field}
    unmapped_fields = [f for f in canonical_fields if f not in mapped_canonical]

    # Required-fields logic:
    if domain_pack and getattr(domain_pack, "name", "") == "ecommerce":
        has_date = bool({"date", "order_date", "refund_date", "review_date", "observed_at"} & mapped_canonical)
        has_amount = bool({"amount", "sale_amount", "gross_amount", "net_amount", "order_total_price"} & mapped_canonical)
        has_refund = bool({"refund_amount", "merchandise_refund_amount", "order_refund_amount"} & mapped_canonical)
        has_review = bool({"rating", "review_text", "review_id"} & mapped_canonical)
        has_catalog_or_inv = bool({"product_id", "product_name", "product_sku", "variant_id"} & mapped_canonical)
        has_order_key = bool({"order_id", "invoice_id", "platform_order_id", "display_number"} & mapped_canonical)

        if has_review and not has_order_key:
            required_missing = []
        elif has_refund and (has_order_key or has_date):
            required_missing = [] if has_date else ["refund_date"]
        elif has_catalog_or_inv and not has_order_key and not has_amount:
            required_missing = []
        else:
            required_missing = []
            if not has_date:
                required_missing.append("order_date")
            if not has_amount:
                required_missing.append("sale_amount")
    else:
        # A transaction needs (date + amount). An inventory record needs product_id.
        # If product_id is mapped we treat as inventory → no txn fields required.
        txn_required = ["date", "amount"]
        transaction_fields = {"invoice_id", "transaction_id", "txn_type", "purchase_order_no"}
        if "product_id" in mapped_canonical and not (transaction_fields & mapped_canonical):
            required_missing = []   # Catalog/inventory mode, no transaction identity present.
        else:
            required_missing = [f for f in txn_required if f not in mapped_canonical]

    return MappingProposal(
        columns=[str(c) if c is not None else "" for c in columns],
        suggestions=suggestions,
        preview_rows=sample_rows,
        unmapped_fields=unmapped_fields,
        required_fields_missing=required_missing,
    )


def map_headers(
    raw_headers: List[str],
    domain_pack: Optional[DomainPack] = None,
    resolve_conflicts: bool = True,
) -> Dict[str, str]:
    """
    Legacy helper: returns {raw_header: canonical_field} for all columns
    that receive ANY confident suggestion (not just exact matches).
    Retained for backward compatibility with the /normalize endpoint.
    """
    proposal = suggest_mapping(raw_headers, [], domain_pack, resolve_conflicts=resolve_conflicts)
    return {
        s.source_column: s.canonical_field
        for s in proposal.suggestions
        if s.canonical_field is not None
    }
