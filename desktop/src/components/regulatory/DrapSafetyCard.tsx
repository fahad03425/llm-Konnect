import React, { useState, useEffect, useCallback } from 'react';
import { Link } from 'react-router-dom';
import { ShieldCheck, RefreshCw, ArrowRight, AlertCircle } from 'lucide-react';
import { apiFetch } from '../../utils/api';

interface DrapSyncJob {
    running: boolean;
    phase: string;
    pages_done: number;
    pages_total: number;
    pdfs_processed: number;
    last_error?: string | null;
}

interface DrapStatus {
    available: boolean;
    last_synced_at: string | null;
    recall_count: number;
    mrp_count: number;
    document_count: number;
    errors?: string[];
    sync_job?: DrapSyncJob;
}

function formatSyncProgress(job?: DrapSyncJob): string {
    if (!job || !job.running) return 'Checking DRAP...';
    const progress = job.pages_total > 0 ? ` (${job.pages_done}/${job.pages_total})` : '';
    if (job.phase === 'wp_posts') return `Fetching DRAP notices${progress}...`;
    if (job.phase === 'pdf_ocr') return `Reading recall PDFs${progress}...`;
    if (job.phase === 'mrp_catalog') return `Updating official prices${progress}...`;
    return 'Syncing DRAP data...';
}

export const DrapSafetyCard: React.FC = () => {
    const [status, setStatus] = useState<DrapStatus | null>(null);
    const [isSyncing, setIsSyncing] = useState(false);
    const [syncMessage, setSyncMessage] = useState<string | null>(null);
    const [syncError, setSyncError] = useState<string | null>(null);

    const fetchStatus = useCallback(async () => {
        try {
            const res = await apiFetch('/api/regulatory/drap/status');
            if (res.ok) {
                const data: DrapStatus = await res.json();
                setStatus(data);
                const jobRunning = Boolean(data.sync_job?.running);
                setIsSyncing((prev) => {
                    if (prev && !jobRunning) {
                        if (data.sync_job?.last_error) {
                            setSyncError('Updated partially while some DRAP pages were unreachable. Cached data is still active.');
                        } else {
                            setSyncMessage(`Updated from dra.gov.pk: ${data.recall_count} recalls, ${data.mrp_count} official prices, ${data.document_count} notices.`);
                        }
                    }
                    return jobRunning;
                });
            }
        } catch {
            // Non-blocking if backend is starting
        }
    }, []);

    useEffect(() => {
        void fetchStatus();
    }, [fetchStatus]);

    useEffect(() => {
        if (!isSyncing) return;
        const timer = window.setInterval(() => {
            void fetchStatus();
        }, 2500);
        return () => window.clearInterval(timer);
    }, [isSyncing, fetchStatus]);

    const handleSyncDrap = async () => {
        setIsSyncing(true);
        setSyncMessage(null);
        setSyncError(null);
        try {
            const res = await apiFetch('/api/regulatory/drap/sync', { method: 'POST' });
            if (!res.ok) {
                const err = await res.json().catch(() => ({}));
                throw new Error(err?.detail || 'Could not reach dra.gov.pk');
            }
            const data: DrapStatus = await res.json();
            setStatus(data);
            if (!data.sync_job?.running) {
                setIsSyncing(false);
                if (Array.isArray(data.errors) && data.errors.length > 0) {
                    setSyncError('Updated partially while some DRAP pages were unreachable. Cached data is still active.');
                } else {
                    setSyncMessage(`Updated from dra.gov.pk: ${data.recall_count} recalls, ${data.mrp_count} official prices, ${data.document_count} notices.`);
                }
            }
        } catch (err: any) {
            setSyncError(err?.message || 'Offline — using your saved DRAP cache.');
            setIsSyncing(false);
        }
    };

    return (
        <div
            className="card pad drap-safety-card"
            style={{
                background: 'var(--surface)',
                borderRadius: '14px',
                border: '1px solid var(--border-light)',
                padding: '16px 20px',
                display: 'flex',
                flexDirection: 'column',
                gap: '12px',
            }}
        >
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: '10px' }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
                    <div
                        style={{
                            width: 34,
                            height: 34,
                            borderRadius: 9,
                            background: 'var(--google-green-bg, #e6f4ea)',
                            color: 'var(--google-green, #0f9d58)',
                            display: 'flex',
                            alignItems: 'center',
                            justifyContent: 'center',
                        }}
                    >
                        <ShieldCheck size={18} />
                    </div>
                    <div>
                        <strong style={{ fontSize: 'var(--text-size-body)', color: 'var(--ink-primary)' }}>
                            DRAP Safety &amp; Price Check
                        </strong>
                        <div style={{ fontSize: 'var(--text-size-label)', color: 'var(--ink-secondary)' }}>
                            {status?.last_synced_at
                                ? `Last synced from dra.gov.pk: ${status.last_synced_at}`
                                : 'Not synced yet — click Check DRAP Updates while online'}
                        </div>
                    </div>
                </div>

                <button
                    type="button"
                    onClick={() => { void handleSyncDrap(); }}
                    disabled={isSyncing}
                    style={{
                        display: 'inline-flex',
                        alignItems: 'center',
                        gap: '6px',
                        padding: '7px 14px',
                        borderRadius: '9px',
                        border: '1px solid var(--border-light)',
                        background: 'var(--surface-subtle)',
                        color: 'var(--ink-primary)',
                        fontWeight: 600,
                        fontSize: 'var(--text-size-label)',
                        cursor: isSyncing ? 'default' : 'pointer',
                    }}
                >
                    <RefreshCw size={13} className={isSyncing ? 'animate-spin' : ''} />
                    {isSyncing ? formatSyncProgress(status?.sync_job) : 'Check DRAP Updates'}
                </button>
            </div>

            {status && (
                <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(150px, 1fr))', gap: '10px' }}>
                    <div style={{ padding: '10px 12px', borderRadius: '10px', background: 'var(--surface-subtle)' }}>
                        <small className="subtle" style={{ fontSize: 'var(--text-size-meta)', color: 'var(--ink-secondary)' }}>Recall Alerts</small>
                        <div style={{ fontSize: '1.15rem', fontWeight: 700, color: 'var(--ink-primary)' }}>
                            {status.recall_count} batches
                        </div>
                    </div>
                    <div style={{ padding: '10px 12px', borderRadius: '10px', background: 'var(--surface-subtle)' }}>
                        <small className="subtle" style={{ fontSize: 'var(--text-size-meta)', color: 'var(--ink-secondary)' }}>Official MRP Prices</small>
                        <div style={{ fontSize: '1.15rem', fontWeight: 700, color: 'var(--ink-primary)' }}>
                            {status.mrp_count.toLocaleString()} items
                        </div>
                    </div>
                    <div style={{ padding: '10px 12px', borderRadius: '10px', background: 'var(--surface-subtle)' }}>
                        <small className="subtle" style={{ fontSize: 'var(--text-size-meta)', color: 'var(--ink-secondary)' }}>Safety Notices</small>
                        <div style={{ fontSize: '1.15rem', fontWeight: 700, color: 'var(--ink-primary)' }}>
                            {status.document_count} docs
                        </div>
                    </div>
                </div>
            )}

            {syncMessage && (
                <div style={{ fontSize: 'var(--text-size-label)', color: 'var(--google-green, #0f9d58)', fontWeight: 600 }}>
                    {syncMessage}
                </div>
            )}

            {syncError && (
                <div style={{ fontSize: 'var(--text-size-label)', color: 'var(--google-amber, #b45309)', display: 'flex', alignItems: 'center', gap: '6px' }}>
                    <AlertCircle size={14} />
                    <span>{syncError}</span>
                </div>
            )}

            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: '8px', paddingTop: '2px' }}>
                <small style={{ fontSize: 'var(--text-size-meta)', color: 'var(--ink-tertiary)' }}>
                    Official DRAP notifications remain the final regulatory authority.
                </small>
                <Link
                    to="/chat"
                    style={{
                        fontSize: 'var(--text-size-label)',
                        fontWeight: 600,
                        color: 'var(--accent, #0f9d58)',
                        textDecoration: 'none',
                        display: 'inline-flex',
                        alignItems: 'center',
                        gap: '4px',
                    }}
                >
                    Ask about recalls or MRP <ArrowRight size={13} />
                </Link>
            </div>
        </div>
    );
};

export default DrapSafetyCard;
