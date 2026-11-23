import React, { useState, useEffect, useCallback } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import {
    Search,
    Plus,
    Database,
    CheckCircle2,
    X,
    MessageSquare,
    Eye,
    RefreshCw,
    AlertCircle,
    Trash2,
    Sparkles
} from 'lucide-react';
import { useUser } from '../../context/UserContext';
import { useFilePath, useConnectSession, markDataChanged } from '../../context/FileContext';
import { apiFetch } from '../../utils/api';
import { getCustomDbGroups, deleteCustomDbGroup } from '../../utils/dbGroups';

interface RealSourceItem {
    id: string;
    name: string;
    path: string;
    type: 'file' | 'pos' | 'shopify';
    format: string;
    desc: string;
    date: string;
    size: string;
    status: 'Ready' | 'Not ready yet' | 'Needs review';
    isIngested: boolean;
    tables?: string[];
    fileId?: string;
    groupName?: string;
    isCustomGroup?: boolean;
}

export const LiteFiles: React.FC = () => {
    const { user } = useUser();
    const navigate = useNavigate();
    const { setActivePath } = useFilePath();
    const { resetConnectSession, setFilePath: setConnectFilePath, setFileName: setConnectFileName, setStep: setConnectStep } = useConnectSession();
    const isPharmacy = user.domain === 'pharmacy';
    const curDomain = user?.domain || 'pharmacy';

    const [sources, setSources] = useState<RealSourceItem[]>([]);
    const [loading, setLoading] = useState(true);
    const [filterQuery, setFilterQuery] = useState('');
    const [selectedSource, setSelectedSource] = useState<RealSourceItem | null>(null);
    const [removeTarget, setRemoveTarget] = useState<RealSourceItem | null>(null);
    const [busySourceId, setBusySourceId] = useState<string | null>(null);
    const [statusNotice, setStatusNotice] = useState<{ type: 'success' | 'error'; text: string } | null>(null);

    const loadRealSources = useCallback(async () => {
        try {
            setLoading(true);
            const res = await apiFetch(`/api/files?domain=${encodeURIComponent(curDomain)}`);
            const items: RealSourceItem[] = [];

            // Add custom DB groups
            const dbGroups = getCustomDbGroups(curDomain);
            for (const g of dbGroups) {
                items.push({
                    id: g.id,
                    name: g.name,
                    path: `group://${g.id}`,
                    type: 'pos',
                    format: 'DB',
                    desc: `Combined database group (${g.dbNames?.length || 1} sources)`,
                    date: 'Active',
                    size: 'Multi-table',
                    status: 'Ready',
                    isIngested: true,
                    tables: g.dbNames || [],
                    isCustomGroup: true
                });
            }

            if (res.ok) {
                const data = await res.json();
                const filesList: any[] = data.files || [];

                for (const f of filesList) {
                    const ext = (f.extension || f.filename?.split('.').pop() || '').replace('.', '').toUpperCase();
                    const isDb = ext === 'DB' || ext === 'SQLITE' || ext === 'SQLITE3' || f.source_type === 'sql';
                    items.push({
                        id: f.file_id || f.file_path,
                        name: f.filename,
                        path: f.file_path,
                        type: isDb ? 'pos' : 'file',
                        format: isDb ? 'DB' : (ext || 'FILE'),
                        desc: f.source_type === 'shopify' ? 'Shopify orders and products' : (isPharmacy ? 'Pharmacy sales and stock records' : 'Store sales and orders'),
                        date: f.modified_at || 'Recently',
                        size: f.file_size_formatted || 'Local file',
                        status: f.is_ingested ? 'Ready' : 'Not ready yet',
                        isIngested: Boolean(f.is_ingested),
                        tables: f.table_name ? [f.table_name] : [],
                        fileId: f.file_id,
                        groupName: f.group_name
                    });
                }
            }

            setSources(items);
        } catch (e) {
            console.error('Error loading real sources for LiteFiles:', e);
        } finally {
            setLoading(false);
        }
    }, [curDomain, isPharmacy]);

    useEffect(() => {
        void loadRealSources();
        const onGroupsChanged = () => void loadRealSources();
        window.addEventListener('custom-db-groups-changed', onGroupsChanged);
        return () => window.removeEventListener('custom-db-groups-changed', onGroupsChanged);
    }, [loadRealSources]);

    const handlePrepareSource = async (src: RealSourceItem) => {
        setBusySourceId(src.id);
        setStatusNotice(null);
        try {
            const res = await apiFetch('/api/files/quick-ingest', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    file_path: src.path,
                    domain: curDomain,
                    strategy: 'row',
                    file_id: src.fileId
                })
            });
            if (!res.ok) {
                const errData = await res.json().catch(() => ({}));
                throw new Error(errData.detail || 'Could not prepare this file');
            }
            const data = await res.json();
            if (data.status === 'mapping_required') {
                resetConnectSession('file');
                setConnectFilePath(src.path);
                setConnectFileName(src.name);
                setConnectStep(1);
                navigate('/connect');
                return;
            }
            markDataChanged();
            setStatusNotice({ type: 'success', text: `${src.name} is now ready for questions and reports.` });
            await loadRealSources();
        } catch (err: any) {
            setStatusNotice({ type: 'error', text: err.message || `Could not prepare ${src.name}.` });
        } finally {
            setBusySourceId(null);
        }
    };

    const handleRefreshDb = async (src: RealSourceItem) => {
        setBusySourceId(src.id);
        setStatusNotice(null);
        try {
            const dbNames = src.isCustomGroup
                ? (src.tables || [])
                : [src.groupName || src.name];
            for (const dbName of dbNames) {
                if (!dbName) continue;
                const res = await apiFetch(`/api/kb/sync-database/${encodeURIComponent(dbName)}?domain=${encodeURIComponent(curDomain)}`, {
                    method: 'POST'
                });
                if (!res.ok) {
                    const errData = await res.json().catch(() => ({}));
                    throw new Error(errData.detail || `Could not refresh ${dbName}`);
                }
            }
            markDataChanged();
            setStatusNotice({ type: 'success', text: `Refreshed ${src.name} with the latest records.` });
            await loadRealSources();
        } catch (err: any) {
            setStatusNotice({ type: 'error', text: err.message || `Could not refresh ${src.name}.` });
        } finally {
            setBusySourceId(null);
        }
    };

    const handleConfirmRemove = async () => {
        if (!removeTarget) return;
        const target = removeTarget;
        setRemoveTarget(null);
        setBusySourceId(target.id);
        setStatusNotice(null);
        try {
            if (target.isCustomGroup) {
                deleteCustomDbGroup(target.id, curDomain);
            } else {
                const params = new URLSearchParams({ domain: curDomain });
                if (target.path) params.append('file_path', target.path);
                if (target.fileId) params.append('file_id', target.fileId);
                if (target.name) params.append('filename', target.name);

                const res = await apiFetch(`/api/files?${params.toString()}`, { method: 'DELETE' });
                if (!res.ok) {
                    const errData = await res.json().catch(() => ({}));
                    throw new Error(errData.detail || 'Could not remove this data');
                }
            }
            if (selectedSource?.id === target.id) {
                setSelectedSource(null);
            }
            markDataChanged();
            setStatusNotice({ type: 'success', text: `Removed ${target.name}.` });
            await loadRealSources();
        } catch (err: any) {
            setStatusNotice({ type: 'error', text: err.message || `Could not remove ${target.name}.` });
        } finally {
            setBusySourceId(null);
        }
    };

    const filtered = sources.filter(s =>
        s.name.toLowerCase().includes(filterQuery.toLowerCase()) ||
        s.desc.toLowerCase().includes(filterQuery.toLowerCase()) ||
        s.format.toLowerCase().includes(filterQuery.toLowerCase())
    );

    return (
        <div className="lite-files-container" style={{ maxWidth: 1040, margin: '0 auto', display: 'flex', flexDirection: 'column', gap: '20px' }}>
            {/* Toolbar */}
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: '16px' }}>
                <div>
                    <h2 style={{ fontSize: '1.35rem', fontWeight: 700, margin: 0, color: 'var(--ink-primary)' }}>Sources</h2>
                    <small className="subtle">{isPharmacy ? 'Pharmacy · Main branch' : 'Online Store · Storefront'}</small>
                </div>

                <div style={{ display: 'flex', alignItems: 'center', gap: '12px' }}>
                    <div style={{ position: 'relative', minWidth: 260 }}>
                        <Search size={16} style={{ position: 'absolute', left: 12, top: '50%', transform: 'translateY(-50%)', color: 'var(--ink-secondary)' }} />
                        <input
                            type="search"
                            value={filterQuery}
                            onChange={e => setFilterQuery(e.target.value)}
                            placeholder="Search sources..."
                            style={{ width: '100%', padding: '8px 12px 8px 36px', borderRadius: '10px', border: '1px solid var(--border-light)', background: 'var(--surface)', fontSize: 'var(--text-size-control)', color: 'var(--ink-primary)' }}
                        />
                    </div>

                    <button
                        type="button"
                        onClick={loadRealSources}
                        className="button quiet"
                        style={{ display: 'inline-flex', alignItems: 'center', gap: '6px', padding: '8px 12px', borderRadius: '10px', border: '1px solid var(--border-light)', background: 'var(--surface)', cursor: 'pointer' }}
                        title="Reload sources"
                    >
                        <RefreshCw size={14} className={loading ? 'animate-spin' : ''} />
                    </button>

                    <Link
                        to="/connect"
                        className="button primary"
                        style={{ display: 'inline-flex', alignItems: 'center', gap: '6px', padding: '8px 16px', borderRadius: '10px', fontSize: 'var(--text-size-control)', fontWeight: 600, background: 'var(--accent, #0f9d58)', color: '#ffffff', textDecoration: 'none' }}
                    >
                        <Plus size={16} />
                        Add Data
                    </Link>
                </div>
            </div>

            {statusNotice && (
                <div
                    role="status"
                    style={{
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'space-between',
                        padding: '12px 16px',
                        borderRadius: '12px',
                        background: statusNotice.type === 'success' ? 'var(--google-green-bg)' : 'var(--google-red-bg)',
                        border: `1px solid ${statusNotice.type === 'success' ? 'var(--google-green-border)' : 'var(--google-red-border)'}`,
                        color: statusNotice.type === 'success' ? 'var(--google-green)' : 'var(--google-red)',
                        fontSize: 'var(--text-size-control)',
                        fontWeight: 500
                    }}
                >
                    <span>{statusNotice.text}</span>
                    <button
                        type="button"
                        onClick={() => setStatusNotice(null)}
                        style={{ background: 'transparent', border: 'none', color: 'inherit', cursor: 'pointer', padding: 2 }}
                        aria-label="Dismiss message"
                    >
                        <X size={15} />
                    </button>
                </div>
            )}

            {/* Sources Table Card */}
            <div className="card" style={{ background: 'var(--surface)', borderRadius: '16px', border: '1px solid var(--border-light)', boxShadow: 'var(--shadow-sm)', overflow: 'hidden' }}>
                <table className="message-table" style={{ width: '100%', borderCollapse: 'collapse', fontSize: 'var(--text-size-body)' }}>
                    <thead>
                        <tr style={{ background: 'var(--surface-subtle)', borderBottom: '1px solid var(--border-light)' }}>
                            <th style={{ padding: '12px 18px', textAlign: 'left', fontWeight: 600, color: 'var(--ink-secondary)', fontSize: 'var(--text-size-label)', textTransform: 'uppercase' }}>Name</th>
                            <th style={{ padding: '12px 18px', textAlign: 'left', fontWeight: 600, color: 'var(--ink-secondary)', fontSize: 'var(--text-size-label)', textTransform: 'uppercase' }}>What it contains</th>
                            <th style={{ padding: '12px 18px', textAlign: 'left', fontWeight: 600, color: 'var(--ink-secondary)', fontSize: 'var(--text-size-label)', textTransform: 'uppercase' }}>Size / Date</th>
                            <th style={{ padding: '12px 18px', textAlign: 'left', fontWeight: 600, color: 'var(--ink-secondary)', fontSize: 'var(--text-size-label)', textTransform: 'uppercase' }}>Status</th>
                            <th style={{ padding: '12px 18px', textAlign: 'right', fontWeight: 600, color: 'var(--ink-secondary)', fontSize: 'var(--text-size-label)', textTransform: 'uppercase' }}>Action</th>
                        </tr>
                    </thead>
                    <tbody>
                        {filtered.length === 0 ? (
                            <tr>
                                <td colSpan={5} style={{ padding: '36px 18px', textAlign: 'center', color: 'var(--ink-secondary)' }}>
                                    {loading ? 'Loading verified sources...' : 'No data sources found. Click "+ Add Data" to import records.'}
                                </td>
                            </tr>
                        ) : (
                            filtered.map(src => (
                                <tr key={src.id} style={{ borderBottom: '1px solid var(--border-light)' }}>
                                    <td style={{ padding: '14px 18px' }}>
                                        <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
                                            <span style={{ padding: '4px 8px', borderRadius: '6px', fontSize: 'var(--text-size-meta)', fontWeight: 700, background: 'var(--surface-subtle)', color: 'var(--ink-secondary)', border: '1px solid var(--border-light)' }}>
                                                {src.format}
                                            </span>
                                            <button
                                                type="button"
                                                onClick={() => setSelectedSource(src)}
                                                style={{ background: 'transparent', border: 'none', padding: 0, fontWeight: 600, color: 'var(--ink-primary)', fontSize: 'var(--text-size-body)', cursor: 'pointer', textAlign: 'left' }}
                                            >
                                                {src.name}
                                            </button>
                                        </div>
                                    </td>
                                    <td style={{ padding: '14px 18px', color: 'var(--ink-secondary)', fontSize: 'var(--text-size-control)' }}>
                                        {src.desc}
                                    </td>
                                    <td style={{ padding: '14px 18px', color: 'var(--ink-secondary)', fontSize: 'var(--text-size-control)' }}>
                                        <div>{src.size}</div>
                                        <small className="subtle">{src.date}</small>
                                    </td>
                                    <td style={{ padding: '14px 18px' }}>
                                        <span style={{ fontSize: 'var(--text-size-meta)', fontWeight: 600, padding: '2px 8px', borderRadius: 9999, background: src.isIngested ? 'var(--google-green-bg)' : 'var(--google-amber-bg)', color: src.isIngested ? 'var(--google-green)' : 'var(--google-amber)', border: `1px solid ${src.isIngested ? 'var(--google-green-border)' : 'var(--google-amber-border)'}`, display: 'inline-flex', alignItems: 'center', gap: '4px' }}>
                                            {src.isIngested ? <CheckCircle2 size={12} /> : <AlertCircle size={12} />} {src.status}
                                        </span>
                                    </td>
                                    <td style={{ padding: '14px 18px', textAlign: 'right' }}>
                                        <div style={{ display: 'inline-flex', gap: '8px', flexWrap: 'wrap', justifyContent: 'flex-end' }}>
                                            {!src.isIngested && (
                                                <button
                                                    type="button"
                                                    onClick={() => { void handlePrepareSource(src); }}
                                                    disabled={busySourceId === src.id}
                                                    title="Prepare this file so you can ask questions about it"
                                                    style={{ padding: '6px 12px', borderRadius: '8px', border: 'none', background: 'var(--google-amber-bg)', fontSize: 'var(--text-size-label)', fontWeight: 600, color: 'var(--google-amber)', cursor: busySourceId === src.id ? 'default' : 'pointer', display: 'inline-flex', alignItems: 'center', gap: '4px' }}
                                                >
                                                    <Sparkles size={13} />
                                                    {busySourceId === src.id ? 'Preparing...' : 'Make ready'}
                                                </button>
                                            )}
                                            {src.type === 'pos' && src.isIngested && (
                                                <button
                                                    type="button"
                                                    onClick={() => { void handleRefreshDb(src); }}
                                                    disabled={busySourceId === src.id}
                                                    title="Pull the latest records from this database"
                                                    style={{ padding: '6px 10px', borderRadius: '8px', border: '1px solid var(--border-light)', background: 'var(--surface)', fontSize: 'var(--text-size-label)', fontWeight: 600, color: 'var(--ink-primary)', cursor: busySourceId === src.id ? 'default' : 'pointer', display: 'inline-flex', alignItems: 'center', gap: '4px' }}
                                                >
                                                    <RefreshCw size={13} className={busySourceId === src.id ? 'animate-spin' : ''} />
                                                    Refresh
                                                </button>
                                            )}
                                            <button
                                                type="button"
                                                onClick={() => setSelectedSource(src)}
                                                style={{ padding: '6px 12px', borderRadius: '8px', border: '1px solid var(--border-light)', background: 'var(--surface)', fontSize: 'var(--text-size-label)', fontWeight: 600, color: 'var(--ink-primary)', cursor: 'pointer', display: 'inline-flex', alignItems: 'center', gap: '4px' }}
                                            >
                                                <Eye size={13} />
                                                View
                                            </button>
                                            <button
                                                type="button"
                                                onClick={() => {
                                                    setActivePath(src.path);
                                                    navigate('/chat');
                                                }}
                                                style={{ padding: '6px 12px', borderRadius: '8px', border: 'none', background: 'var(--accent-container)', fontSize: 'var(--text-size-label)', fontWeight: 600, color: 'var(--accent-text)', cursor: 'pointer', display: 'inline-flex', alignItems: 'center', gap: '4px' }}
                                            >
                                                <MessageSquare size={13} />
                                                Ask
                                            </button>
                                            <button
                                                type="button"
                                                onClick={() => setRemoveTarget(src)}
                                                disabled={busySourceId === src.id}
                                                title={`Remove ${src.name}`}
                                                style={{ padding: '6px 10px', borderRadius: '8px', border: '1px solid var(--border-light)', background: 'var(--surface)', fontSize: 'var(--text-size-label)', fontWeight: 600, color: 'var(--google-red, #d93025)', cursor: busySourceId === src.id ? 'default' : 'pointer', display: 'inline-flex', alignItems: 'center', gap: '4px' }}
                                            >
                                                <Trash2 size={13} />
                                                Remove
                                            </button>
                                        </div>
                                    </td>
                                </tr>
                            ))
                        )}
                    </tbody>
                </table>
            </div>

            {/* Source Inspection Modal */}
            {selectedSource && (
                <div style={{ position: 'fixed', inset: 0, background: 'rgba(0, 0, 0, 0.45)', display: 'flex', alignItems: 'center', justifyContent: 'center', zIndex: 100, padding: '20px' }}>
                    <div style={{ width: 560, maxWidth: '100%', background: 'var(--surface)', borderRadius: '18px', border: '1px solid var(--border-light)', boxShadow: 'var(--shadow-lg)', overflow: 'hidden' }}>
                        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', padding: '18px 24px', borderBottom: '1px solid var(--border-light)' }}>
                            <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
                                <Database size={20} color="var(--accent)" />
                                <strong style={{ fontSize: '1.1rem', color: 'var(--ink-primary)' }}>{selectedSource.name}</strong>
                            </div>
                            <button
                                type="button"
                                onClick={() => setSelectedSource(null)}
                                style={{ background: 'transparent', border: 'none', cursor: 'pointer', color: 'var(--ink-secondary)' }}
                            >
                                <X size={18} />
                            </button>
                        </div>

                        <div style={{ padding: '20px 24px', display: 'flex', flexDirection: 'column', gap: '16px' }}>
                            <div>
                                <small className="subtle" style={{ textTransform: 'uppercase', fontSize: 'var(--text-size-meta)', fontWeight: 700 }}>Description</small>
                                <div style={{ fontSize: 'var(--text-size-body)', color: 'var(--ink-primary)', marginTop: '4px' }}>{selectedSource.desc}</div>
                            </div>

                            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '12px' }}>
                                <div style={{ padding: '12px', background: 'var(--surface-subtle)', borderRadius: '10px' }}>
                                    <small className="subtle">Format</small>
                                    <div style={{ fontWeight: 700, fontSize: 'var(--text-size-body)' }}>{selectedSource.format}</div>
                                </div>
                                <div style={{ padding: '12px', background: 'var(--surface-subtle)', borderRadius: '10px' }}>
                                    <small className="subtle">Size / Footprint</small>
                                    <div style={{ fontWeight: 700, fontSize: 'var(--text-size-body)' }}>{selectedSource.size}</div>
                                </div>
                            </div>

                            <div style={{ padding: '12px', background: 'var(--surface-subtle)', borderRadius: '10px' }}>
                                <small className="subtle">File / Connection Path</small>
                                <div style={{ fontWeight: 600, fontSize: 'var(--text-size-label)', wordBreak: 'break-all', marginTop: '2px' }} className="monospaced">
                                    {selectedSource.path}
                                </div>
                            </div>

                            {selectedSource.tables && selectedSource.tables.length > 0 && (
                                <div>
                                    <small className="subtle" style={{ textTransform: 'uppercase', fontSize: 'var(--text-size-meta)', fontWeight: 700 }}>Associated Tables / Sheets</small>
                                    <div style={{ display: 'flex', flexWrap: 'wrap', gap: '6px', marginTop: '6px' }}>
                                        {selectedSource.tables.map((t, idx) => (
                                            <span key={idx} style={{ padding: '4px 10px', background: 'var(--accent-container)', color: 'var(--accent-text)', borderRadius: '6px', fontSize: 'var(--text-size-label)', fontWeight: 600 }}>
                                                {t}
                                            </span>
                                        ))}
                                    </div>
                                </div>
                            )}
                        </div>

                        <div style={{ padding: '16px 24px', background: 'var(--surface-subtle)', borderTop: '1px solid var(--border-light)', display: 'flex', justifyContent: 'flex-end', gap: '10px' }}>
                            <button
                                type="button"
                                onClick={() => setSelectedSource(null)}
                                className="button quiet"
                                style={{ padding: '8px 16px', borderRadius: '8px', border: '1px solid var(--border-light)', background: 'var(--surface)', fontWeight: 500 }}
                            >
                                Close
                            </button>
                            <button
                                type="button"
                                onClick={() => {
                                    setActivePath(selectedSource.path);
                                    navigate('/chat');
                                }}
                                className="button primary"
                                style={{ padding: '8px 18px', borderRadius: '8px', background: 'var(--accent, #0f9d58)', color: '#fff', border: 'none', fontWeight: 600, cursor: 'pointer', display: 'inline-flex', alignItems: 'center', gap: '6px' }}
                            >
                                <MessageSquare size={14} />
                                Ask about this source
                            </button>
                        </div>
                    </div>
                </div>
            )}

            {/* Friendly Remove Confirmation Modal */}
            {removeTarget && (
                <div
                    onClick={() => setRemoveTarget(null)}
                    style={{ position: 'fixed', inset: 0, background: 'rgba(0, 0, 0, 0.45)', display: 'flex', alignItems: 'center', justifyContent: 'center', zIndex: 110, padding: '20px' }}
                >
                    <div
                        onClick={e => e.stopPropagation()}
                        style={{ width: 440, maxWidth: '100%', background: 'var(--surface)', borderRadius: '18px', border: '1px solid var(--border-light)', boxShadow: 'var(--shadow-lg)', padding: '24px', display: 'flex', flexDirection: 'column', gap: '16px' }}
                    >
                        <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
                            <div style={{ width: 38, height: 38, borderRadius: '50%', background: 'var(--google-red-bg)', color: 'var(--google-red)', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
                                <Trash2 size={18} />
                            </div>
                            <strong style={{ fontSize: '1.08rem', color: 'var(--ink-primary)' }}>
                                Remove {removeTarget.name}?
                            </strong>
                        </div>
                        <p style={{ margin: 0, fontSize: 'var(--text-size-body)', color: 'var(--ink-secondary)', lineHeight: 1.5 }}>
                            This will remove <strong>{removeTarget.name}</strong> from your app so it won&apos;t be used in answers or reports anymore. You can always add it again later.
                        </p>
                        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: '10px', marginTop: '4px' }}>
                            <button
                                type="button"
                                onClick={() => setRemoveTarget(null)}
                                style={{ padding: '8px 16px', borderRadius: '10px', border: '1px solid var(--border-light)', background: 'var(--surface)', color: 'var(--ink-primary)', fontWeight: 600, fontSize: 'var(--text-size-control)', cursor: 'pointer' }}
                            >
                                Keep it
                            </button>
                            <button
                                type="button"
                                onClick={() => { void handleConfirmRemove(); }}
                                style={{ padding: '8px 18px', borderRadius: '10px', border: 'none', background: 'var(--google-red, #d93025)', color: '#ffffff', fontWeight: 600, fontSize: 'var(--text-size-control)', cursor: 'pointer' }}
                            >
                                Yes, remove
                            </button>
                        </div>
                    </div>
                </div>
            )}
        </div>
    );
};

export default LiteFiles;
