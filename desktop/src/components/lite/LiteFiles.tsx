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
    AlertCircle
} from 'lucide-react';
import { useUser } from '../../context/UserContext';
import { useFilePath } from '../../context/FileContext';
import { apiFetch } from '../../utils/api';
import { getCustomDbGroups } from '../../utils/dbGroups';

interface RealSourceItem {
    id: string;
    name: string;
    path: string;
    type: 'file' | 'pos' | 'shopify';
    format: string;
    desc: string;
    date: string;
    size: string;
    status: 'Ready' | 'Not indexed' | 'Needs review';
    isIngested: boolean;
    tables?: string[];
}

export const LiteFiles: React.FC = () => {
    const { user } = useUser();
    const navigate = useNavigate();
    const { setActivePath } = useFilePath();
    const isPharmacy = user.domain === 'pharmacy';

    const [sources, setSources] = useState<RealSourceItem[]>([]);
    const [loading, setLoading] = useState(true);
    const [filterQuery, setFilterQuery] = useState('');
    const [selectedSource, setSelectedSource] = useState<RealSourceItem | null>(null);

    const loadRealSources = useCallback(async () => {
        try {
            setLoading(true);
            const curDomain = user?.domain || 'pharmacy';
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
                    desc: `Relational database group (${g.dbNames?.length || 1} sources)`,
                    date: 'Active',
                    size: 'Multi-table',
                    status: 'Ready',
                    isIngested: true,
                    tables: g.dbNames || []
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
                        desc: f.source_type === 'shopify' ? 'Shopify orders and products' : (isPharmacy ? 'Pharmacy ledger and inventory records' : 'Store sales and orders'),
                        date: f.modified_at || 'Recently',
                        size: f.file_size_formatted || 'Local file',
                        status: f.is_ingested ? 'Ready' : 'Not indexed',
                        isIngested: Boolean(f.is_ingested),
                        tables: f.table_name ? [f.table_name] : []
                    });
                }
            }

            setSources(items);
        } catch (e) {
            console.error('Error loading real sources for LiteFiles:', e);
        } finally {
            setLoading(false);
        }
    }, [user?.domain, isPharmacy]);

    useEffect(() => {
        void loadRealSources();
    }, [loadRealSources]);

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
                            style={{ width: '100%', padding: '8px 12px 8px 36px', borderRadius: '10px', border: '1px solid var(--border-light)', background: 'var(--surface)', fontSize: '0.88rem', color: 'var(--ink-primary)' }}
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
                        style={{ display: 'inline-flex', alignItems: 'center', gap: '6px', padding: '8px 16px', borderRadius: '10px', fontSize: '0.88rem', fontWeight: 600, background: 'var(--accent, #0f9d58)', color: '#ffffff', textDecoration: 'none' }}
                    >
                        <Plus size={16} />
                        Add Data
                    </Link>
                </div>
            </div>

            {/* Sources Table Card */}
            <div className="card" style={{ background: 'var(--surface)', borderRadius: '16px', border: '1px solid var(--border-light)', boxShadow: 'var(--shadow-sm)', overflow: 'hidden' }}>
                <table className="message-table" style={{ width: '100%', borderCollapse: 'collapse', fontSize: '0.9rem' }}>
                    <thead>
                        <tr style={{ background: 'var(--surface-subtle)', borderBottom: '1px solid var(--border-light)' }}>
                            <th style={{ padding: '12px 18px', textAlign: 'left', fontWeight: 600, color: 'var(--ink-secondary)', fontSize: '0.78rem', textTransform: 'uppercase' }}>Name</th>
                            <th style={{ padding: '12px 18px', textAlign: 'left', fontWeight: 600, color: 'var(--ink-secondary)', fontSize: '0.78rem', textTransform: 'uppercase' }}>What it contains</th>
                            <th style={{ padding: '12px 18px', textAlign: 'left', fontWeight: 600, color: 'var(--ink-secondary)', fontSize: '0.78rem', textTransform: 'uppercase' }}>Size / Date</th>
                            <th style={{ padding: '12px 18px', textAlign: 'left', fontWeight: 600, color: 'var(--ink-secondary)', fontSize: '0.78rem', textTransform: 'uppercase' }}>Status</th>
                            <th style={{ padding: '12px 18px', textAlign: 'right', fontWeight: 600, color: 'var(--ink-secondary)', fontSize: '0.78rem', textTransform: 'uppercase' }}>Action</th>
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
                                            <span style={{ padding: '4px 8px', borderRadius: '6px', fontSize: '0.72rem', fontWeight: 700, background: 'var(--surface-subtle)', color: 'var(--ink-secondary)', border: '1px solid var(--border-light)' }}>
                                                {src.format}
                                            </span>
                                            <button
                                                type="button"
                                                onClick={() => setSelectedSource(src)}
                                                style={{ background: 'transparent', border: 'none', padding: 0, fontWeight: 600, color: 'var(--ink-primary)', fontSize: '0.92rem', cursor: 'pointer', textAlign: 'left' }}
                                            >
                                                {src.name}
                                            </button>
                                        </div>
                                    </td>
                                    <td style={{ padding: '14px 18px', color: 'var(--ink-secondary)', fontSize: '0.85rem' }}>
                                        {src.desc}
                                    </td>
                                    <td style={{ padding: '14px 18px', color: 'var(--ink-secondary)', fontSize: '0.85rem' }}>
                                        <div>{src.size}</div>
                                        <small className="subtle">{src.date}</small>
                                    </td>
                                    <td style={{ padding: '14px 18px' }}>
                                        <span style={{ fontSize: '0.74rem', fontWeight: 600, padding: '2px 8px', borderRadius: 9999, background: src.isIngested ? 'var(--google-green-bg)' : 'var(--google-amber-bg)', color: src.isIngested ? 'var(--google-green)' : 'var(--google-amber)', border: `1px solid ${src.isIngested ? 'var(--google-green-border)' : 'var(--google-amber-border)'}`, display: 'inline-flex', alignItems: 'center', gap: '4px' }}>
                                            {src.isIngested ? <CheckCircle2 size={12} /> : <AlertCircle size={12} />} {src.status}
                                        </span>
                                    </td>
                                    <td style={{ padding: '14px 18px', textAlign: 'right' }}>
                                        <div style={{ display: 'inline-flex', gap: '8px' }}>
                                            <button
                                                type="button"
                                                onClick={() => setSelectedSource(src)}
                                                style={{ padding: '6px 12px', borderRadius: '8px', border: '1px solid var(--border-light)', background: 'var(--surface)', fontSize: '0.82rem', fontWeight: 600, color: 'var(--ink-primary)', cursor: 'pointer', display: 'inline-flex', alignItems: 'center', gap: '4px' }}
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
                                                style={{ padding: '6px 12px', borderRadius: '8px', border: 'none', background: 'var(--accent-container)', fontSize: '0.82rem', fontWeight: 600, color: 'var(--accent-text)', cursor: 'pointer', display: 'inline-flex', alignItems: 'center', gap: '4px' }}
                                            >
                                                <MessageSquare size={13} />
                                                Ask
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
                                <small className="subtle" style={{ textTransform: 'uppercase', fontSize: '0.74rem', fontWeight: 700 }}>Description</small>
                                <div style={{ fontSize: '0.92rem', color: 'var(--ink-primary)', marginTop: '4px' }}>{selectedSource.desc}</div>
                            </div>

                            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '12px' }}>
                                <div style={{ padding: '12px', background: 'var(--surface-subtle)', borderRadius: '10px' }}>
                                    <small className="subtle">Format</small>
                                    <div style={{ fontWeight: 700, fontSize: '0.95rem' }}>{selectedSource.format}</div>
                                </div>
                                <div style={{ padding: '12px', background: 'var(--surface-subtle)', borderRadius: '10px' }}>
                                    <small className="subtle">Size / Footprint</small>
                                    <div style={{ fontWeight: 700, fontSize: '0.95rem' }}>{selectedSource.size}</div>
                                </div>
                            </div>

                            <div style={{ padding: '12px', background: 'var(--surface-subtle)', borderRadius: '10px' }}>
                                <small className="subtle">File / Connection Path</small>
                                <div style={{ fontWeight: 600, fontSize: '0.82rem', wordBreak: 'break-all', marginTop: '2px' }} className="monospaced">
                                    {selectedSource.path}
                                </div>
                            </div>

                            {selectedSource.tables && selectedSource.tables.length > 0 && (
                                <div>
                                    <small className="subtle" style={{ textTransform: 'uppercase', fontSize: '0.74rem', fontWeight: 700 }}>Associated Tables / Sheets</small>
                                    <div style={{ display: 'flex', flexWrap: 'wrap', gap: '6px', marginTop: '6px' }}>
                                        {selectedSource.tables.map((t, idx) => (
                                            <span key={idx} style={{ padding: '4px 10px', background: 'var(--accent-container)', color: 'var(--accent-text)', borderRadius: '6px', fontSize: '0.8rem', fontWeight: 600 }}>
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
        </div>
    );
};

export default LiteFiles;
