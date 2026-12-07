export interface AnomalyRecordReference {
    record_id?: string | null;
    source_type?: string | null;
    source_file?: string | null;
    sheet_name?: string | null;
    source_row?: number | string | null;
    table_name?: string | null;
    record_key?: string | null;
    store_id?: string | null;
    order_id?: string | null;
    invoice_id?: string | null;
    product_id?: string | null;
    review_id?: string | null;
    date?: string | null;
    observed_value?: number | string | null;
    unit?: string | null;
    summary?: string | null;
    fields?: Record<string, any>;
}

export interface AnomalyCheckCoverage {
    check_id: string;
    label: string;
    domain: string;
    status: 'checked' | 'insufficient_data' | 'missing_fields' | string;
    records_checked: number;
    flagged_count: number;
    reason?: string | null;
    missing_columns?: string[];
}

export interface AnomalyScanScope {
    domain: string;
    source_path?: string | null;
    source_label?: string | null;
    source_type?: string | null;
    sheet_name?: string | null;
    table_or_query?: string | null;
    store_id?: string | null;
    revision?: string | null;
    range_preset?: string | null;
    date_from?: string | null;
    date_to?: string | null;
    business_filters?: Record<string, any>;
}

export interface AnomalyFinding {
    id: string;
    anomaly_type: string;
    severity: 'high' | 'medium' | 'low' | 'critical' | string;
    metric_name: string;
    observed_value?: number | string | null;
    expected_range?: string | null;
    statistical_score?: number | null;
    method?: string;
    detector?: string;
    source_row?: number | string | null;
    source_file?: string | null;
    metadata?: Record<string, any>;
    explanation?: string;
    title?: string | null;
    description?: string | null;
    rule_reason?: string | null;
    unit?: string | null;
    reference_value?: number | string | null;
    threshold?: number | null;
    metric_value?: number | null;
    row_index?: number | string | null;
    row_ref?: number | string | null;
    record?: Record<string, any>;
    is_grouped?: boolean;
    affected_count?: number;
    affected_records?: AnomalyRecordReference[];
    affected_records_truncated?: boolean;
    unavailable_references_reason?: string | null;
    source_summary?: string | null;
    scope?: AnomalyScanScope | null;
    domain?: string | null;
    detected_date?: string | null;
    triage_status?: 'open' | 'acknowledged' | 'dismissed' | 'resolved' | string | null;
    triage_note?: string | null;
    triage_updated_at?: string | null;
}

export interface AnomalyScanResponse {
    total_anomalies: number;
    filtered_total?: number;
    page?: number;
    page_size?: number;
    total_pages?: number;
    by_type: Record<string, number>;
    by_severity: Record<string, number>;
    anomalies: AnomalyFinding[];
    domain?: string;
    total_records_scanned?: number;
    scan_status?: 'completed' | 'partial_coverage' | 'insufficient_data' | 'error' | string;
    coverage?: AnomalyCheckCoverage[];
    checked_types_count?: number;
    skipped_types_count?: number;
    insufficient_data_reasons?: string[];
    scope?: AnomalyScanScope | null;
    source?: string;
    revision?: string;
    available_types?: string[];
    error?: string;
}

export interface AnomalyDetailResponse {
    finding: AnomalyFinding;
    pagination: {
        page: number;
        page_size: number;
        total_items: number;
        total_affected: number;
        total_pages: number;
        has_next: boolean;
        has_prev: boolean;
    };
    scope: AnomalyScanScope;
    is_stale: boolean;
    stale_reason?: string | null;
    current_revision?: string | null;
    report_id?: string | null;
}

export interface AnomalyExplainResponse {
    id: string;
    finding_id: string;
    explanation: string;
    rule_based_explanation?: string;
    label: string;
    status: 'llm_generated' | 'rule_based_fallback' | 'rule_based' | string;
    used_llm: boolean;
    verified?: boolean;
    model?: string | null;
    fallback_reason?: string | null;
    error?: string | null;
    is_stale?: boolean;
    stale_reason?: string | null;
}

const SEVERITY_ORDER: Record<string, number> = {
    critical: 0,
    high: 1,
    medium: 2,
    low: 3,
};

export function sortFindingsBySeverity<T extends Partial<AnomalyFinding>>(items: T[]): T[] {
    return [...items].sort((a, b) => {
        const sa = SEVERITY_ORDER[String(a.severity || 'medium').toLowerCase()] ?? 4;
        const sb = SEVERITY_ORDER[String(b.severity || 'medium').toLowerCase()] ?? 4;
        if (sa !== sb) return sa - sb;
        const scA = Math.abs(Number(a.statistical_score ?? a.threshold ?? 0));
        const scB = Math.abs(Number(b.statistical_score ?? b.threshold ?? 0));
        if (scA !== scB) return scB - scA;
        return String(a.id || a.anomaly_type || '').localeCompare(String(b.id || b.anomaly_type || ''));
    });
}

export function formatAnomalyType(anomalyType?: string): string {
    if (!anomalyType) return 'Anomaly';
    return anomalyType
        .replace(/_/g, ' ')
        .replace(/\b\w/g, (c) => c.toUpperCase());
}

export function formatSeverityLabel(sev?: string): string {
    const clean = (sev || 'medium').toLowerCase();
    if (clean === 'critical') return 'Critical severity';
    if (clean === 'high') return 'High severity';
    if (clean === 'low') return 'Low severity';
    return 'Medium severity';
}

export function formatFindingValue(
    value: number | string | Record<string, any> | null | undefined,
    unit?: string | null,
    fallbackCurrency?: string
): string {
    if (value === null || value === undefined || value === '') return 'N/A';
    if (typeof value === 'object') {
        const entries = Object.entries(value)
            .filter(([, v]) => v !== null && v !== undefined)
            .map(([k, v]) => `${k.replace(/_/g, ' ')}: ${typeof v === 'number' && Number.isFinite(v) ? v.toLocaleString(undefined, { maximumFractionDigits: 2 }) : String(v)}`);
        return entries.length > 0 ? entries.join(', ') : 'N/A';
    }
    if (typeof value === 'string' && (!value.trim() || isNaN(Number(value)))) {
        return value;
    }
    const num = Number(value);
    if (!Number.isFinite(num)) return String(value);
    const effUnit = (unit ?? '').trim();
    if (effUnit === 'percent' || effUnit === '%') {
        return `${num.toFixed(1)}%`;
    }
    if (effUnit === 'rows' || effUnit === 'units' || effUnit === 'orders' || effUnit === 'conflicts') {
        return `${num.toLocaleString()} ${effUnit}`;
    }
    if (effUnit === 'stars') {
        return `${num.toFixed(2)} stars`;
    }
    const curr = effUnit || fallbackCurrency || '';
    if (curr === '$' || curr === 'USD') {
        return `$${num.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}${curr === 'USD' ? ' USD' : ''}`;
    }
    if (curr) {
        return `${curr} ${num.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
    }
    return num.toLocaleString(undefined, { maximumFractionDigits: 2 });
}

export function formatShortProvenance(finding: Partial<AnomalyFinding>): string {
    if (finding.source_summary) return finding.source_summary;
    const refs = finding.affected_records || [];
    if (refs.length > 0) {
        const first = refs[0];
        const parts: string[] = [];
        if (first.source_type === 'shopify' || first.store_id) {
            if (first.store_id) parts.push(`Store: ${first.store_id}`);
            if (first.order_id) parts.push(`Order ${first.order_id}`);
            else if (first.product_id) parts.push(`Product ${first.product_id}`);
            else if (first.review_id) parts.push(`Review ${first.review_id}`);
        } else if (first.source_type === 'database' || first.table_name) {
            if (first.table_name) parts.push(first.table_name);
            if (first.record_key) parts.push(`Key: ${first.record_key}`);
            else if (first.source_row != null) parts.push(`Row #${first.source_row}`);
        } else {
            if (first.source_file) parts.push(first.source_file.split(/[\\/]/).pop() || first.source_file);
            if (first.sheet_name) parts.push(`Sheet: ${first.sheet_name}`);
            if (first.source_row != null) parts.push(`Row #${first.source_row}`);
        }
        const count = finding.affected_count || refs.length;
        if (count > 1) parts.push(`${count} affected records`);
        if (parts.length > 0) return parts.join(' · ');
    }
    const meta = finding.metadata || finding.record || {};
    const fallbackParts = [
        meta.invoice_id ? `Invoice ${meta.invoice_id}` : null,
        meta.order_id ? `Order ${meta.order_id}` : null,
        meta.product_name || meta.product_sku || null,
        finding.source_file ? finding.source_file.split(/[\\/]/).pop() : null,
        (finding.source_row ?? finding.row_index) != null ? `Row #${finding.source_row ?? finding.row_index}` : null,
    ].filter(Boolean);
    return fallbackParts.join(' · ') || 'Source record';
}

