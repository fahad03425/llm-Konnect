import React, { useEffect, useRef, useState, useCallback } from 'react';
import {
    X,
    Sparkles,
    AlertTriangle,
    RefreshCw,
    FileSpreadsheet,
    Database,
    ShoppingBag,
    CheckCircle2,
    Info,
    ChevronLeft,
    ChevronRight,
    ChevronDown,
} from 'lucide-react';
import { useUser } from '../../context/UserContext';
import { apiFetch } from '../../utils/api';
import {
    type AnomalyDetailResponse,
    type AnomalyExplainResponse,
    type AnomalyFinding,
    type AnomalyRecordReference,
    formatAnomalyType,
    formatFindingValue,
    formatSeverityLabel,
} from '../../types/anomaly';
import {
    formatLitePharmacyTriage,
    formatLiteRecordLocation,
    getPharmacyLitePresentation,
} from '../../utils/pharmacyAlerts';
import './AnomalyDetailDrawer.css';

export interface AnomalyDetailDrawerProps {
    isOpen: boolean;
    finding: AnomalyFinding | null;
    domain?: string;
    sourcePath?: string | null;
    revision?: string | null;
    rangePreset?: string | null;
    filters?: Record<string, any> | null;
    reportId?: string | null;
    currency?: string;
    onClose: () => void;
    onRescan?: () => void;
    onTriageUpdated?: (findingId: string, status: string, note?: string) => void;
}

function getSourceIcon(sourceType?: string | null) {
    const clean = (sourceType || 'file').toLowerCase();
    if (clean === 'shopify') return <ShoppingBag size={14} aria-hidden="true" />;
    if (clean === 'database') return <Database size={14} aria-hidden="true" />;
    return <FileSpreadsheet size={14} aria-hidden="true" />;
}

function formatRecordLocation(ref: AnomalyRecordReference): string {
    const parts: string[] = [];
    if (ref.source_type === 'shopify' || ref.store_id) {
        if (ref.store_id) parts.push(`Store: ${ref.store_id}`);
        if (ref.order_id) parts.push(`Order: ${ref.order_id}`);
        if (ref.product_id) parts.push(`Product: ${ref.product_id}`);
        if (ref.review_id) parts.push(`Review: ${ref.review_id}`);
    } else if (ref.source_type === 'database' || ref.table_name) {
        if (ref.table_name) parts.push(`Table: ${ref.table_name}`);
        if (ref.record_key) parts.push(`Key: ${ref.record_key}`);
        if (ref.invoice_id && ref.invoice_id !== ref.record_key) parts.push(`Invoice: ${ref.invoice_id}`);
        if (ref.source_row != null) parts.push(`Row #${ref.source_row}`);
    } else {
        if (ref.source_file) {
            const fname = ref.source_file.split(/[\\/]/).pop() || ref.source_file;
            parts.push(`File: ${fname}`);
        }
        if (ref.sheet_name) parts.push(`Sheet: ${ref.sheet_name}`);
        if (ref.source_row != null) parts.push(`Row #${ref.source_row}`);
        if (ref.invoice_id) parts.push(`Invoice: ${ref.invoice_id}`);
        if (ref.order_id && ref.order_id !== ref.invoice_id) parts.push(`Order: ${ref.order_id}`);
        if (ref.product_id) parts.push(`Product: ${ref.product_id}`);
    }
    if (ref.date) parts.push(`Date: ${ref.date}`);
    return parts.join(' · ') || 'Source record';
}

export const AnomalyDetailDrawer: React.FC<AnomalyDetailDrawerProps> = ({
    isOpen,
    finding,
    domain,
    sourcePath,
    revision,
    rangePreset,
    filters,
    reportId,
    currency,
    onClose,
    onRescan,
    onTriageUpdated,
}) => {
    const { appMode, user } = useUser();
    const isLite = appMode === 'lite';
    const effDomain = domain || user.domain;
    const isPharmacyLite = isLite && effDomain === 'pharmacy';

    const drawerRef = useRef<HTMLDivElement | null>(null);
    const closeBtnRef = useRef<HTMLButtonElement | null>(null);
    const previousFocusRef = useRef<HTMLElement | null>(null);
    const wasOpenRef = useRef(false);

    const detailSeqRef = useRef(0);
    const detailAbortRef = useRef<AbortController | null>(null);
    const explainSeqRef = useRef(0);
    const explainAbortRef = useRef<AbortController | null>(null);

    const [detailData, setDetailData] = useState<AnomalyDetailResponse | null>(null);
    const [detailLoading, setDetailLoading] = useState(false);
    const [detailError, setDetailError] = useState<string | null>(null);
    const [page, setPage] = useState(1);
    const [liteVisibleCount, setLiteVisibleCount] = useState(5);

    const [explainLoading, setExplainLoading] = useState(false);
    const [explainResult, setExplainResult] = useState<AnomalyExplainResponse | null>(null);
    const [explainError, setExplainError] = useState<string | null>(null);
    const [triageSaving, setTriageSaving] = useState(false);
    const [triageStatus, setTriageStatus] = useState<string>('open');
    const [triageError, setTriageError] = useState<string | null>(null);

    const activeFinding: AnomalyFinding | null = detailData?.finding || finding;
    const activeScope = detailData?.scope || activeFinding?.scope || finding?.scope;

    useEffect(() => {
        setTriageStatus(String(activeFinding?.triage_status || 'open').toLowerCase());
        setTriageError(null);
    }, [activeFinding?.id, activeFinding?.triage_status]);

    const handleUpdateTriage = async (nextStatus: 'open' | 'acknowledged' | 'dismissed' | 'resolved') => {
        if (!activeFinding?.id || triageSaving) return;
        setTriageSaving(true);
        setTriageError(null);
        try {
            const res = await apiFetch('/api/anomaly/triage', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    finding_id: activeFinding.id,
                    status: nextStatus,
                    domain: effDomain,
                    source_path: sourcePath ?? activeFinding.scope?.source_path ?? null,
                }),
            });
            if (!res.ok) {
                const err = await res.json().catch(() => null);
                throw new Error(err?.detail || `Failed to save triage status (${res.status})`);
            }
            setTriageStatus(nextStatus);
            setDetailData((prev) =>
                prev ? { ...prev, finding: { ...prev.finding, triage_status: nextStatus } } : prev
            );
            onTriageUpdated?.(activeFinding.id, nextStatus);
        } catch (err: any) {
            setTriageError(err?.message || 'Could not update triage status.');
        } finally {
            setTriageSaving(false);
        }
    };

    // Focus entry, focus restoration, Escape handling, and Tab trapping
    useEffect(() => {
        if (isOpen && !wasOpenRef.current) {
            previousFocusRef.current = document.activeElement as HTMLElement | null;
            requestAnimationFrame(() => {
                closeBtnRef.current?.focus();
            });
        } else if (!isOpen && wasOpenRef.current) {
            const prev = previousFocusRef.current;
            previousFocusRef.current = null;
            if (prev && typeof prev.focus === 'function') {
                requestAnimationFrame(() => prev.focus());
            }
        }
        wasOpenRef.current = isOpen;
    }, [isOpen]);

    useEffect(() => {
        if (!isOpen) return;
        const handleKeyDown = (e: KeyboardEvent) => {
            if (e.key === 'Escape') {
                e.preventDefault();
                onClose();
                return;
            }
            if (e.key === 'Tab' && drawerRef.current) {
                const focusables = drawerRef.current.querySelectorAll<HTMLElement>(
                    'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'
                );
                if (focusables.length === 0) return;
                const first = focusables[0];
                const last = focusables[focusables.length - 1];
                if (e.shiftKey && document.activeElement === first) {
                    e.preventDefault();
                    last.focus();
                } else if (!e.shiftKey && document.activeElement === last) {
                    e.preventDefault();
                    first.focus();
                }
            }
        };
        document.addEventListener('keydown', handleKeyDown);
        return () => document.removeEventListener('keydown', handleKeyDown);
    }, [isOpen, onClose]);

    // Reset per-finding state when finding switches or drawer closes
    const findingId = finding?.id || '';
    useEffect(() => {
        setPage(1);
        setLiteVisibleCount(5);
        setDetailData(null);
        setDetailError(null);

        explainSeqRef.current += 1;
        if (explainAbortRef.current) {
            explainAbortRef.current.abort();
            explainAbortRef.current = null;
        }
        setExplainLoading(false);
        setExplainResult(null);
        setExplainError(null);
    }, [findingId, isOpen]);

    const fetchDetail = useCallback(async (targetPage: number) => {
        if (!isOpen || !findingId) return;
        // Skip backend detail lookup only if legacy synthetic ID has no backend source or report context
        const effSource = sourcePath ?? activeFinding?.scope?.source_path ?? null;
        if (!effSource && !reportId) return;

        const seq = ++detailSeqRef.current;
        if (detailAbortRef.current) detailAbortRef.current.abort();
        const controller = new AbortController();
        detailAbortRef.current = controller;

        setDetailLoading(true);
        setDetailError(null);
        try {
            const res = await apiFetch('/api/anomaly/detail', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                signal: controller.signal,
                body: JSON.stringify({
                    finding_id: findingId,
                    domain: effDomain,
                    source_path: effSource,
                    revision: revision ?? activeFinding?.scope?.revision ?? null,
                    range_preset: rangePreset ?? activeFinding?.scope?.range_preset ?? null,
                    filters: filters ?? activeFinding?.scope?.business_filters ?? null,
                    report_id: reportId ?? null,
                    page: targetPage,
                    page_size: isLite ? 10 : 25,
                }),
            });

            if (seq !== detailSeqRef.current) return;

            if (!res.ok) {
                const errJson = await res.json().catch(() => null);
                const msg =
                    (typeof errJson?.detail === 'string' && errJson.detail) ||
                    errJson?.detail?.message ||
                    `Could not load extended evidence (${res.status}).`;
                setDetailError(msg);
                setDetailLoading(false);
                return;
            }
            const json: AnomalyDetailResponse = await res.json();
            if (seq !== detailSeqRef.current) return;
            setDetailData(json);
            setDetailLoading(false);
        } catch (err: any) {
            if (seq !== detailSeqRef.current || err?.name === 'AbortError') return;
            setDetailError(err?.message || 'Failed to fetch finding evidence.');
            setDetailLoading(false);
        }
    }, [isOpen, findingId, effDomain, sourcePath, revision, rangePreset, filters, reportId, isLite]);

    useEffect(() => {
        if (!isOpen || !findingId) {
            if (detailAbortRef.current) {
                detailAbortRef.current.abort();
                detailAbortRef.current = null;
            }
            return;
        }
        void fetchDetail(page);
    }, [isOpen, findingId, page, fetchDetail]);

    const handleExplainWithAI = async () => {
        if (!activeFinding) return;
        const seq = ++explainSeqRef.current;
        if (explainAbortRef.current) explainAbortRef.current.abort();
        const controller = new AbortController();
        explainAbortRef.current = controller;

        setExplainLoading(true);
        setExplainError(null);
        const effSource = sourcePath ?? activeScope?.source_path ?? null;
        try {
            const payload: Record<string, any> = {
                finding_id: activeFinding.id,
                domain: effDomain,
                source_path: effSource,
                revision: revision ?? activeScope?.revision ?? null,
                range_preset: rangePreset ?? activeScope?.range_preset ?? null,
                filters: filters ?? activeScope?.business_filters ?? null,
                report_id: reportId ?? null,
                use_llm: true,
            };
            const res = await apiFetch('/api/anomaly/explain', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                signal: controller.signal,
                body: JSON.stringify(payload),
            });

            if (seq !== explainSeqRef.current) return;

            if (!res.ok) {
                const errJson = await res.json().catch(() => null);
                const msg =
                    (typeof errJson?.detail === 'string' && errJson.detail) ||
                    errJson?.detail?.message ||
                    `Local AI request failed (HTTP ${res.status}). Deterministic evidence remains valid below.`;
                setExplainError(msg);
                setExplainLoading(false);
                return;
            }

            const data: AnomalyExplainResponse = await res.json();
            if (seq !== explainSeqRef.current) return;
            setExplainResult(data);
            setExplainLoading(false);
        } catch (err: any) {
            if (seq !== explainSeqRef.current || err?.name === 'AbortError') return;
            setExplainError(err?.message || 'Local AI explanation failed or timed out.');
            setExplainLoading(false);
        }
    };

    if (!isOpen || !activeFinding) return null;

    const sev = (activeFinding.severity || 'medium').toLowerCase();
    const sevClass = sev === 'critical' || sev === 'high' ? 'high' : sev === 'low' ? 'low' : 'medium';
    const pharmacyView = isPharmacyLite
        ? getPharmacyLitePresentation(activeFinding, currency || 'PKR')
        : null;
    const title = pharmacyView
        ? pharmacyView.headline
        : (activeFinding.title || formatAnomalyType(activeFinding.anomaly_type));
    const ruleReason =
        activeFinding.rule_reason ||
        activeFinding.explanation ||
        activeFinding.description ||
        'Triggered by deterministic statistical anomaly rules.';
    const plainDescription = pharmacyView
        ? pharmacyView.summary
        : (activeFinding.description || activeFinding.explanation || ruleReason);

    const observedDisplay = pharmacyView
        ? pharmacyView.valueDisplay
        : formatFindingValue(
              activeFinding.observed_value ?? activeFinding.metric_value,
              activeFinding.unit,
              currency
          );
    const expectedDisplay = pharmacyView
        ? pharmacyView.expectedDisplay
        : (activeFinding.expected_range || (
              activeFinding.reference_value !== null && activeFinding.reference_value !== undefined
                  ? formatFindingValue(activeFinding.reference_value, activeFinding.unit, currency)
                  : 'Within normal baseline'
          ));

    const refs: AnomalyRecordReference[] = activeFinding.affected_records || [];
    const totalAffected = detailData?.pagination?.total_affected ?? activeFinding.affected_count ?? refs.length ?? 1;
    const totalPages = detailData?.pagination?.total_pages ?? 1;
    const displayedLiteRefs = refs.slice(0, liteVisibleCount);
    const canRevealMoreLite =
        isLite && (liteVisibleCount < refs.length || Boolean(detailData?.pagination?.has_next) || activeFinding.affected_records_truncated);

    const handleShowMoreLite = () => {
        if (liteVisibleCount + 5 <= refs.length) {
            setLiteVisibleCount((v) => v + 5);
        } else if (detailData?.pagination?.has_next) {
            setPage((p) => p + 1);
            setLiteVisibleCount((v) => v + 10);
        } else {
            setLiteVisibleCount(refs.length);
        }
    };

    const scopeDateText =
        activeScope?.date_from && activeScope?.date_to
            ? `${activeScope.date_from} to ${activeScope.date_to}`
            : activeScope?.range_preset
                ? `Window: ${activeScope.range_preset}`
                : rangePreset
                    ? `Window: ${rangePreset}`
                    : 'All dates';

    const scopeSourceLabel =
        activeScope?.source_label ||
        activeFinding.source_file?.split(/[\\/]/).pop() ||
        sourcePath?.split(/[\\/]/).pop() ||
        'Active dataset';

    return (
        <div
            className="anomaly-drawer-backdrop"
            role="presentation"
            onClick={(e) => {
                if (e.target === e.currentTarget) onClose();
            }}
        >
            <div
                ref={drawerRef}
                className="anomaly-drawer-panel"
                role="dialog"
                aria-modal="true"
                aria-labelledby="anomaly-drawer-title"
            >
                <div className="anomaly-drawer-header">
                    <div className="anomaly-drawer-header-meta">
                        <div className="anomaly-drawer-badges">
                            <span className={`anomaly-sev-pill ${sevClass}`}>
                                {pharmacyView ? pharmacyView.severityLabel : formatSeverityLabel(sev)}
                            </span>
                            <span className="anomaly-type-pill">
                                {pharmacyView ? pharmacyView.shortType : formatAnomalyType(activeFinding.anomaly_type)}
                            </span>
                            {reportId && (
                                <span className="anomaly-scope-pill">Report Scope</span>
                            )}
                            {triageStatus && triageStatus !== 'open' && (
                                <span className="anomaly-scope-pill" style={{ textTransform: 'capitalize' }}>
                                    {isPharmacyLite ? formatLitePharmacyTriage(triageStatus) : triageStatus}
                                </span>
                            )}
                        </div>
                        <h2 id="anomaly-drawer-title" className="anomaly-drawer-title">
                            {title}
                        </h2>
                        <div className="anomaly-drawer-scope-line">
                            <span>{isPharmacyLite ? pharmacyView?.categoryLabel : effDomain.toUpperCase()}</span>
                            <span>·</span>
                            <span>{scopeSourceLabel}</span>
                            <span>·</span>
                            <span>{scopeDateText}</span>
                        </div>
                    </div>
                    <button
                        ref={closeBtnRef}
                        type="button"
                        className="anomaly-drawer-close"
                        onClick={onClose}
                        aria-label="Close anomaly details"
                    >
                        <X size={18} />
                    </button>
                </div>

                <div className="anomaly-drawer-body">
                    {detailData?.is_stale && (
                        <div className="anomaly-banner warning" role="status">
                            <AlertTriangle size={16} aria-hidden="true" />
                            <div style={{ flex: 1 }}>
                                <strong>Source revision changed:</strong>{' '}
                                {detailData.stale_reason || 'Showing saved evidence from an earlier scan.'}
                            </div>
                            {onRescan && (
                                <button type="button" className="anomaly-inline-btn" onClick={onRescan}>
                                    <RefreshCw size={13} /> Rescan
                                </button>
                            )}
                        </div>
                    )}

                    {detailError && (
                        <div className="anomaly-banner info" role="status">
                            <Info size={16} aria-hidden="true" />
                            <div>{detailError} Showing cached summary details.</div>
                        </div>
                    )}

                    <section className="anomaly-metrics-pair" aria-label="Observed versus expected comparison">
                        <div className="anomaly-metric-box observed">
                            <span className="anomaly-metric-lbl">
                                {isPharmacyLite ? 'Recorded in POS' : 'Observed value'}
                            </span>
                            <strong className="anomaly-metric-val">{observedDisplay}</strong>
                        </div>
                        <div className="anomaly-metric-box expected">
                            <span className="anomaly-metric-lbl">
                                {isPharmacyLite ? 'Usual / Normal' : 'Expected benchmark / rule'}
                            </span>
                            <strong className="anomaly-metric-val">{expectedDisplay}</strong>
                        </div>
                    </section>

                    <section className="anomaly-section-card">
                        <h3>{isPharmacyLite ? 'What happened' : 'What was flagged'}</h3>
                        <p className="anomaly-body-text">{plainDescription}</p>
                        {isPharmacyLite && pharmacyView ? (
                            <>
                                <div className="anomaly-lite-action-box">
                                    <span className="anomaly-lite-action-label">What to check at the counter</span>
                                    <p>{pharmacyView.actionTip}</p>
                                </div>
                                <details className="anomaly-lite-tech-details">
                                    <summary>Show technical rule details</summary>
                                    <p>{ruleReason}</p>
                                </details>
                            </>
                        ) : (
                            <div className="anomaly-rule-box">
                                <span className="anomaly-rule-label">Rule-based reason</span>
                                <p>{ruleReason}</p>
                            </div>
                        )}
                    </section>

                    {!isLite && (
                        <section className="anomaly-section-card">
                            <h3>Detection &amp; Scope Provenance</h3>
                            <dl className="anomaly-meta-grid">
                                <div>
                                    <dt>Detector</dt>
                                    <dd>{activeFinding.detector || activeFinding.method || 'Deterministic rule'}</dd>
                                </div>
                                <div>
                                    <dt>Method</dt>
                                    <dd>{activeFinding.method || 'rule_based'}</dd>
                                </div>
                                {activeFinding.statistical_score !== undefined && activeFinding.statistical_score !== null && (
                                    <div>
                                        <dt>Score / Magnitude</dt>
                                        <dd>{activeFinding.statistical_score}</dd>
                                    </div>
                                )}
                                {activeFinding.threshold !== undefined && activeFinding.threshold !== null && (
                                    <div>
                                        <dt>Threshold</dt>
                                        <dd>{activeFinding.threshold}</dd>
                                    </div>
                                )}
                                <div>
                                    <dt>Affected records</dt>
                                    <dd>{totalAffected}</dd>
                                </div>
                                <div>
                                    <dt>Active filters</dt>
                                    <dd>
                                        {activeScope?.business_filters && Object.keys(activeScope.business_filters).length > 0
                                            ? Object.entries(activeScope.business_filters)
                                                  .map(([k, v]) => `${k}=${String(v)}`)
                                                  .join(', ')
                                            : 'None (all matching scope rows)'}
                                    </dd>
                                </div>
                            </dl>
                        </section>
                    )}

                    <section className="anomaly-section-card">
                        <div className="anomaly-section-head">
                            <h3>
                                {isPharmacyLite
                                    ? `Related Bills & Entries (${totalAffected})`
                                    : `Affected Record References (${totalAffected})`}
                            </h3>
                            {detailLoading && <RefreshCw size={14} className="spin-icon" aria-label="Loading records" />}
                        </div>

                        {activeFinding.unavailable_references_reason && !isPharmacyLite && (
                            <p className="anomaly-subtle-note">{activeFinding.unavailable_references_reason}</p>
                        )}

                        {refs.length === 0 ? (
                            <div className="anomaly-empty-refs">
                                <p>
                                    {isPharmacyLite
                                        ? (pharmacyView?.referenceText || 'No individual bill lines listed for this alert.')
                                        : (activeFinding.source_summary ||
                                            (activeFinding.source_row != null
                                                ? `Source row #${activeFinding.source_row}${activeFinding.source_file ? ` in ${activeFinding.source_file}` : ''}`
                                                : 'No granular row references available for this legacy finding.'))}
                                </p>
                            </div>
                        ) : (
                            <>
                                <ul className="anomaly-ref-list">
                                    {(isLite ? displayedLiteRefs : refs).map((ref, idx) => (
                                        <li key={ref.record_id || `${idx}-${ref.source_row}`} className="anomaly-ref-item">
                                            <div className="anomaly-ref-top">
                                                <span className="anomaly-ref-source">
                                                    {getSourceIcon(ref.source_type)}
                                                    {isPharmacyLite ? formatLiteRecordLocation(ref) : formatRecordLocation(ref)}
                                                </span>
                                                {ref.observed_value !== undefined && ref.observed_value !== null && (
                                                    <span className="anomaly-ref-val">
                                                        {formatFindingValue(ref.observed_value, ref.unit || activeFinding.unit, currency)}
                                                    </span>
                                                )}
                                            </div>
                                            {ref.summary && !isPharmacyLite && (
                                                <div className="anomaly-ref-summary">{ref.summary}</div>
                                            )}
                                        </li>
                                    ))}
                                </ul>

                                {isLite && canRevealMoreLite && (
                                    <button
                                        type="button"
                                        className="anomaly-more-btn"
                                        onClick={handleShowMoreLite}
                                    >
                                        <ChevronDown size={14} /> {isPharmacyLite ? 'Show more bills' : 'Show more records'}
                                    </button>
                                )}

                                {!isLite && (totalPages > 1 || activeFinding.affected_records_truncated) && (
                                    <div className="anomaly-pagination">
                                        <button
                                            type="button"
                                            className="anomaly-page-btn"
                                            disabled={!detailData?.pagination?.has_prev && page <= 1}
                                            onClick={() => setPage((p) => Math.max(1, p - 1))}
                                        >
                                            <ChevronLeft size={14} /> Previous
                                        </button>
                                        <span className="anomaly-page-status">
                                            Page {page} of {totalPages} ({totalAffected} records)
                                        </span>
                                        <button
                                            type="button"
                                            className="anomaly-page-btn"
                                            disabled={!detailData?.pagination?.has_next && page >= totalPages}
                                            onClick={() => setPage((p) => p + 1)}
                                        >
                                            Next <ChevronRight size={14} />
                                        </button>
                                    </div>
                                )}
                            </>
                        )}
                    </section>

                    <section className="anomaly-section-card">
                        <div className="anomaly-section-head">
                            <h3>{isPharmacyLite ? 'Mark Status' : 'Review Triage Status'}</h3>
                            <span style={{ fontSize: '0.78rem', fontWeight: 700, textTransform: 'capitalize', color: 'var(--ink-secondary)' }}>
                                {isPharmacyLite
                                    ? `Status: ${formatLitePharmacyTriage(triageStatus)}`
                                    : `Current: ${triageStatus}`}
                            </span>
                        </div>
                        <div style={{ display: 'flex', flexWrap: 'wrap', gap: '8px', marginTop: '8px' }}>
                            {(['acknowledged', 'resolved', 'dismissed', 'open'] as const).map((st) => {
                                const isActive = triageStatus === st;
                                const label = isPharmacyLite
                                    ? st === 'acknowledged'
                                        ? 'Checked'
                                        : st === 'resolved'
                                            ? 'Fixed'
                                            : st === 'dismissed'
                                                ? 'Ignore'
                                                : 'Needs Check'
                                    : st === 'acknowledged'
                                        ? 'Acknowledge'
                                        : st === 'resolved'
                                            ? 'Mark Resolved'
                                            : st === 'dismissed'
                                                ? 'Dismiss'
                                                : 'Reopen';
                                return (
                                    <button
                                        key={st}
                                        type="button"
                                        disabled={triageSaving || isActive}
                                        onClick={() => void handleUpdateTriage(st)}
                                        className="anomaly-inline-btn"
                                        style={{
                                            opacity: isActive ? 0.65 : 1,
                                            fontWeight: isActive ? 700 : 600,
                                        }}
                                    >
                                        {label}
                                    </button>
                                );
                            })}
                        </div>
                        {triageError && (
                            <p className="anomaly-subtle-note" style={{ color: '#b91c1c', marginTop: '6px' }}>
                                {triageError}
                            </p>
                        )}
                    </section>

                    <section className="anomaly-section-card ai-explain-card">
                        <div className="anomaly-section-head">
                            <h3>{isPharmacyLite ? 'Simple AI Explanation' : 'AI Explanation'}</h3>
                            <button
                                type="button"
                                className="anomaly-ai-btn"
                                onClick={handleExplainWithAI}
                                disabled={explainLoading}
                            >
                                {explainLoading ? (
                                    <>
                                        <RefreshCw size={14} className="spin-icon" aria-hidden="true" />
                                        {isPharmacyLite ? 'Explaining...' : 'Generating explanation...'}
                                    </>
                                ) : (
                                    <>
                                        <Sparkles size={14} aria-hidden="true" />
                                        {isPharmacyLite
                                            ? (explainResult ? 'Explain again' : 'Explain simply with AI')
                                            : (explainResult ? 'Regenerate AI explanation' : 'Explain with AI')}
                                    </>
                                )}
                            </button>
                        </div>
                        <p className="anomaly-subtle-note">
                            {isPharmacyLite
                                ? 'Get a plain-language summary of this alert using your store records.'
                                : 'On-demand narration grounded to the deterministic finding above. Never modifies detected metrics.'}
                        </p>

                        {explainError && (
                            <div className="anomaly-banner warning" role="alert">
                                <AlertTriangle size={16} aria-hidden="true" />
                                <div>
                                    <strong>AI explanation unavailable:</strong> {explainError}
                                </div>
                            </div>
                        )}

                        {explainResult && (
                            <div
                                className={`anomaly-ai-output ${explainResult.status === 'llm_generated' ? 'llm' : 'fallback'}`}
                                role="region"
                                aria-live="polite"
                            >
                                <div className="anomaly-ai-output-head">
                                    {explainResult.status === 'llm_generated' ? (
                                        <span className="anomaly-ai-badge llm">
                                            <CheckCircle2 size={13} aria-hidden="true" /> {explainResult.label || 'AI explanation'}
                                            {explainResult.model ? ` · ${explainResult.model}` : ''}
                                        </span>
                                    ) : (
                                        <span className="anomaly-ai-badge fallback">
                                            <Info size={13} aria-hidden="true" /> {explainResult.label || 'Rule-based fallback'}
                                        </span>
                                    )}
                                </div>
                                <p className="anomaly-ai-text">{explainResult.explanation}</p>
                                {explainResult.fallback_reason && (
                                    <p className="anomaly-fallback-reason">
                                        Fallback reason: {explainResult.fallback_reason}
                                    </p>
                                )}
                            </div>
                        )}
                    </section>
                </div>
            </div>
        </div>
    );
};

export default AnomalyDetailDrawer;

