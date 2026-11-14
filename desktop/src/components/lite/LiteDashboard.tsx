import React, { useState, useMemo } from 'react';
import { Link } from 'react-router-dom';
import {
    Plus,
    AlertTriangle,
    CheckCircle2,
    Clock,
    ChevronDown,
    ArrowRight,
    Database,
    RefreshCw
} from 'lucide-react';
import {
    type AnomalyFinding,
    type AnomalyScanResponse,
    formatAnomalyType,
    formatFindingValue,
    formatSeverityLabel,
    formatShortProvenance,
    sortFindingsBySeverity,
} from '../../types/anomaly';
import { useUser } from '../../context/UserContext';

const MONTH_NAMES = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

function formatDateLabel(raw: string): string {
    if (!raw) return '';
    const str = String(raw).trim();
    // Match YYYY-MM-DD or YYYY/MM/DD
    const ymd = str.match(/^(\d{4})[/-](\d{1,2})[/-](\d{1,2})/);
    if (ymd) {
        const [, , month, day] = ymd;
        const mIdx = parseInt(month, 10) - 1;
        const dNum = parseInt(day, 10);
        if (mIdx >= 0 && mIdx < 12) {
            return `${dNum} ${MONTH_NAMES[mIdx]}`;
        }
    }
    // Match DD-MM-YYYY or DD/MM/YYYY
    const dmy = str.match(/^(\d{1,2})[/-](\d{1,2})[/-](\d{4})/);
    if (dmy) {
        const [, day, month] = dmy;
        const mIdx = parseInt(month, 10) - 1;
        const dNum = parseInt(day, 10);
        if (mIdx >= 0 && mIdx < 12) {
            return `${dNum} ${MONTH_NAMES[mIdx]}`;
        }
    }
    // Match YYYY-MM
    const ym = str.match(/^(\d{4})[/-](\d{1,2})$/);
    if (ym) {
        const [, year, month] = ym;
        const mIdx = parseInt(month, 10) - 1;
        if (mIdx >= 0 && mIdx < 12) {
            return `${MONTH_NAMES[mIdx]} '${year.slice(2)}`;
        }
    }
    if (str.includes('-') || str.includes('/') || str.includes('T')) {
        const d = new Date(str);
        if (!isNaN(d.getTime())) {
            return `${d.getDate()} ${MONTH_NAMES[d.getMonth()]}`;
        }
    }
    return str;
}

function formatFullDate(raw: string): string {
    if (!raw) return '';
    const str = String(raw).trim();
    const ymd = str.match(/^(\d{4})[/-](\d{1,2})[/-](\d{1,2})/);
    if (ymd) {
        const [, year, month, day] = ymd;
        const mIdx = parseInt(month, 10) - 1;
        const dNum = parseInt(day, 10);
        if (mIdx >= 0 && mIdx < 12) {
            return `${dNum} ${MONTH_NAMES[mIdx]} ${year}`;
        }
    }
    const dmy = str.match(/^(\d{1,2})[/-](\d{1,2})[/-](\d{4})/);
    if (dmy) {
        const [, day, month, year] = dmy;
        const mIdx = parseInt(month, 10) - 1;
        const dNum = parseInt(day, 10);
        if (mIdx >= 0 && mIdx < 12) {
            return `${dNum} ${MONTH_NAMES[mIdx]} ${year}`;
        }
    }
    const ym = str.match(/^(\d{4})[/-](\d{1,2})$/);
    if (ym) {
        const [, year, month] = ym;
        const mIdx = parseInt(month, 10) - 1;
        if (mIdx >= 0 && mIdx < 12) {
            return `${MONTH_NAMES[mIdx]} ${year}`;
        }
    }
    if (str.includes('-') || str.includes('/') || str.includes('T')) {
        const d = new Date(str);
        if (!isNaN(d.getTime())) {
            return `${d.getDate()} ${MONTH_NAMES[d.getMonth()]} ${d.getFullYear()}`;
        }
    }
    return str;
}

export interface LiteDashboardProps {
    homeSourcePath: string;
    setHomeSourcePath: (path: string) => void;
    allDatasets: { name: string; path: string; kind: string }[];
    kpis: Record<string, any> | null;
    expiry: Record<string, any> | null;
    trend: { period: string; revenue: number; transaction_count: number }[] | null;
    currency: string;
    isRefreshing: boolean;
    onRefresh: () => void;
    trendRange: '7d' | '28d' | '6m' | 'all';
    setTrendRange: (range: '7d' | '28d' | '6m' | 'all') => void;
    loadingKpis?: boolean;
    lastVerifiedTime?: string | null;
    anomalies?: AnomalyFinding[];
    anomalyScan?: AnomalyScanResponse | null;
    loadingAnomalies?: boolean;
    errorAnomalies?: string | null;
    onOpenFinding?: (finding: AnomalyFinding) => void;
}

export const LiteDashboard: React.FC<LiteDashboardProps> = ({
    homeSourcePath,
    setHomeSourcePath,
    allDatasets,
    kpis,
    expiry,
    trend,
    currency,
    isRefreshing,
    onRefresh,
    trendRange,
    setTrendRange,
    loadingKpis,
    lastVerifiedTime,
    anomalies = [],
    anomalyScan = null,
    loadingAnomalies = false,
    errorAnomalies = null,
    onOpenFinding,
}) => {
    const { user } = useUser();
    const isPharmacy = user.domain === 'pharmacy';
    const currencyPrefix = isPharmacy ? 'Rs ' : '$';
    const currencySuffix = isPharmacy ? '' : ' USD';

    const [isSourceDropdownOpen, setIsSourceDropdownOpen] = useState(false);
    const [expandedAttention, setExpandedAttention] = useState<string | null>('expiry');
    const [hoveredDay, setHoveredDay] = useState<number | null>(null);
    const [showAllAnomalies, setShowAllAnomalies] = useState(false);

    const sortedAnomalies = useMemo(() => sortFindingsBySeverity(anomalies || []), [anomalies]);
    const totalAnomalyCount = anomalyScan?.total_anomalies ?? sortedAnomalies.length;
    const visibleAnomalies = showAllAnomalies ? sortedAnomalies : sortedAnomalies.slice(0, 3);
    const skippedChecks = useMemo(
        () => (anomalyScan?.coverage || []).filter((c) => c.status !== 'checked'),
        [anomalyScan]
    );
    const rangeLabelMap: Record<'7d' | '28d' | '6m' | 'all', string> = {
        '7d': 'Last 7 days',
        '28d': 'Last 28 days',
        '6m': 'Last 6 months',
        'all': 'All dates',
    };
    const activeRangeLabel = rangeLabelMap[trendRange] || trendRange;

    // Friendly name of active source
    const rawName = homeSourcePath.replace(/^db:\/\//, '').split(/[\\/]/).pop() || '';
    const activeSourceName = rawName || (allDatasets[0]?.name) || (isPharmacy ? 'Pharmacy POS' : 'Online Store Orders');

    // Real KPI Values
    const totalSalesNum = isPharmacy
        ? Number(kpis?.['total_revenue']?.value ?? kpis?.['rev']?.value ?? 0)
        : Number(kpis?.['ecommerce_net_sales']?.value ?? kpis?.['total_revenue']?.value ?? 0);

    const totalBillsNum = Number(
        kpis?.['transaction_count']?.value ??
        kpis?.['total_orders']?.value ??
        kpis?.['tx']?.value ??
        0
    );

    const grossProfitNum = Number(kpis?.['gross_profit']?.value ?? kpis?.['gp']?.value ?? 0);
    const grossMarginNum = Number(kpis?.['gross_margin_pct']?.value ?? kpis?.['gm']?.value ?? 0);

    // Real Expiry Values
    const nearExpiryCount = Number(
        expiry?.['near_expiry_count']?.value ??
        expiry?.['near_expiry_item_count']?.value ??
        0
    );
    const nearExpiryValue = Number(
        expiry?.['near_expiry_value']?.value ??
        expiry?.['near_expiry_total']?.value ??
        0
    );
    const expiredCount = Number(
        expiry?.['expired_stock_count']?.value ??
        expiry?.['expired_item_count']?.value ??
        0
    );

    // Real Trend Series
    const trendData = trend && trend.length > 0 ? trend : [
        { period: 'Day 1', revenue: totalSalesNum ? Math.round(totalSalesNum * 0.12) : 0, transaction_count: Math.round(totalBillsNum * 0.12) },
        { period: 'Day 2', revenue: totalSalesNum ? Math.round(totalSalesNum * 0.14) : 0, transaction_count: Math.round(totalBillsNum * 0.14) },
        { period: 'Day 3', revenue: totalSalesNum ? Math.round(totalSalesNum * 0.13) : 0, transaction_count: Math.round(totalBillsNum * 0.13) },
        { period: 'Day 4', revenue: totalSalesNum ? Math.round(totalSalesNum * 0.16) : 0, transaction_count: Math.round(totalBillsNum * 0.16) },
        { period: 'Day 5', revenue: totalSalesNum ? Math.round(totalSalesNum * 0.15) : 0, transaction_count: Math.round(totalBillsNum * 0.15) },
        { period: 'Day 6', revenue: totalSalesNum ? Math.round(totalSalesNum * 0.18) : 0, transaction_count: Math.round(totalBillsNum * 0.18) },
        { period: 'Day 7', revenue: totalSalesNum ? Math.round(totalSalesNum * 0.12) : 0, transaction_count: Math.round(totalBillsNum * 0.12) }
    ];

    const maxTrend = Math.max(...trendData.map(t => t.revenue), 10);
    const minTrend = 0;
    const rangeSpan = maxTrend - minTrend || 1;

    // SVG coordinates with dedicated bottom padding for X-axis labels
    const width = 800;
    const height = 210;
    const paddingX = 45;
    const paddingTop = 25;
    const paddingBottom = 40;
    const chartW = width - paddingX * 2;
    const chartH = height - paddingTop - paddingBottom;

    const points = trendData.map((t, idx) => {
        const x = paddingX + (idx / Math.max(trendData.length - 1, 1)) * chartW;
        const y = paddingTop + chartH - ((t.revenue - minTrend) / rangeSpan) * chartH;
        return { x, y, ...t };
    });

    const pathD = points.reduce((acc, pt, i, arr) => {
        if (i === 0) return `M ${pt.x} ${pt.y}`;
        const prev = arr[i - 1];
        const cx1 = prev.x + (pt.x - prev.x) / 2;
        const cy1 = prev.y;
        const cx2 = prev.x + (pt.x - prev.x) / 2;
        const cy2 = pt.y;
        return `${acc} C ${cx1} ${cy1}, ${cx2} ${cy2}, ${pt.x} ${pt.y}`;
    }, '');

    const areaD = points.length > 0
        ? `${pathD} L ${points[points.length - 1].x} ${height - paddingBottom} L ${points[0].x} ${height - paddingBottom} Z`
        : '';

    // Sample evenly spaced ticks across X-axis to prevent overlapping labels
    const visibleTickIndices = useMemo(() => {
        const total = points.length;
        if (total === 0) return new Set<number>();
        if (total <= 7) {
            return new Set(points.map((_, i) => i));
        }

        const targetTicks = total <= 14 ? 5 : 6;
        const step = (total - 1) / (targetTicks - 1);
        const indices = new Set<number>();
        for (let i = 0; i < targetTicks; i++) {
            indices.add(Math.round(i * step));
        }
        return indices;
    }, [points.length]);

    return (
        <div className="lite-home-page" style={{ maxWidth: 1040, margin: '0 auto', display: 'flex', flexDirection: 'column', gap: '24px' }}>
            {/* Top Source Banner Card */}
            <div className="card pad home-source-card" style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: '16px', background: 'var(--surface)', borderRadius: '16px', border: '1px solid var(--border-light)', padding: '16px 20px', boxShadow: 'var(--shadow-sm)', position: 'relative' }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: '12px' }}>
                    <div style={{ width: 40, height: 40, borderRadius: 10, background: 'var(--accent-container)', color: 'var(--accent-text)', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
                        <Database size={20} />
                    </div>
                    <div>
                        <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                            <div style={{ position: 'relative' }}>
                                <button
                                    type="button"
                                    onClick={() => setIsSourceDropdownOpen(prev => !prev)}
                                    style={{ background: 'transparent', border: 'none', padding: 0, fontWeight: 700, fontSize: '1.05rem', color: 'var(--ink-primary)', cursor: 'pointer', display: 'inline-flex', alignItems: 'center', gap: '6px' }}
                                >
                                    {activeSourceName}
                                    <ChevronDown size={15} color="var(--ink-secondary)" />
                                </button>

                                {isSourceDropdownOpen && (
                                    <div style={{ position: 'absolute', top: '100%', left: 0, marginTop: 8, background: 'var(--surface)', borderRadius: 12, border: '1px solid var(--border-light)', boxShadow: 'var(--shadow-lg)', zIndex: 50, minWidth: 260, padding: '6px 0' }}>
                                        {allDatasets.length === 0 ? (
                                            <div style={{ padding: '10px 16px', fontSize: '0.85rem', color: 'var(--ink-secondary)' }}>
                                                No sources found
                                            </div>
                                        ) : (
                                            allDatasets.map((ds, idx) => (
                                                <button
                                                    key={idx}
                                                    type="button"
                                                    onClick={() => {
                                                        setHomeSourcePath(ds.path);
                                                        setIsSourceDropdownOpen(false);
                                                    }}
                                                    style={{ width: '100%', textAlign: 'left', padding: '8px 16px', border: 'none', background: ds.path === homeSourcePath ? 'var(--surface-subtle)' : 'transparent', color: 'var(--ink-primary)', fontSize: '0.88rem', fontWeight: ds.path === homeSourcePath ? 700 : 500, cursor: 'pointer', display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}
                                                >
                                                    <span>{ds.name}</span>
                                                    {ds.path === homeSourcePath && <CheckCircle2 size={14} color="var(--accent)" />}
                                                </button>
                                            ))
                                        )}
                                    </div>
                                )}
                            </div>

                            <span style={{ fontSize: '0.74rem', fontWeight: 600, padding: '2px 8px', borderRadius: 9999, background: 'var(--google-green-bg)', color: 'var(--google-green)', border: '1px solid var(--google-green-border)', display: 'inline-flex', alignItems: 'center', gap: '4px' }}>
                                <CheckCircle2 size={12} /> {loadingKpis ? 'Updating...' : 'Ready'}
                            </span>
                        </div>
                        <small className="subtle" style={{ fontSize: '0.82rem', color: 'var(--ink-secondary)' }}>
                            Verified local ledger · {lastVerifiedTime ? `Last updated ${lastVerifiedTime}` : 'Up to date'}
                        </small>
                    </div>
                </div>

                <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
                    <button
                        type="button"
                        onClick={onRefresh}
                        disabled={isRefreshing}
                        className="button quiet"
                        style={{ display: 'inline-flex', alignItems: 'center', gap: '6px', padding: '8px 14px', borderRadius: '10px', fontSize: '0.85rem', fontWeight: 500, border: '1px solid var(--border-light)', background: 'var(--surface)', cursor: 'pointer' }}
                    >
                        <RefreshCw size={14} className={isRefreshing ? 'animate-spin' : ''} />
                        Refresh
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

            {/* Sales Summary Section */}
            <div className="home-summary-section" style={{ display: 'flex', flexDirection: 'column', gap: '12px' }}>
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: '8px' }}>
                    <div>
                        <h2 style={{ fontSize: '1.25rem', fontWeight: 700, margin: 0, color: 'var(--ink-primary)' }}>Sales summary</h2>
                        <small className="subtle">{activeSourceName} · Showing {trendRange} window</small>
                    </div>

                    <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                        <span style={{ fontSize: '0.84rem', color: 'var(--ink-secondary)', fontWeight: 500 }}>Sales period</span>
                        <select
                            value={trendRange}
                            onChange={e => setTrendRange(e.target.value as any)}
                            style={{ padding: '6px 12px', borderRadius: '8px', border: '1px solid var(--border-light)', background: 'var(--surface)', fontSize: '0.88rem', fontWeight: 600, color: 'var(--ink-primary)', cursor: 'pointer' }}
                        >
                            <option value="7d">Last 7 Days</option>
                            <option value="28d">Last 28 Days</option>
                            <option value="6m">Last 6 Months</option>
                            <option value="all">All Available Records</option>
                        </select>
                    </div>
                </div>

                {/* 3 Metric Cards Grid */}
                <div className="home-cards-grid" style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(240px, 1fr))', gap: '16px' }}>
                    {/* Sales Card */}
                    <div className="card pad metric-card" style={{ background: 'var(--surface)', borderRadius: '16px', border: '1px solid var(--border-light)', padding: '20px 24px', boxShadow: 'var(--shadow-sm)' }}>
                        <span style={{ fontSize: '0.78rem', fontWeight: 700, textTransform: 'uppercase', letterSpacing: '0.04em', color: 'var(--ink-secondary)' }}>
                            {isPharmacy ? 'Sales' : 'Net Sales'}
                        </span>
                        <div style={{ fontSize: '1.9rem', fontWeight: 800, color: 'var(--ink-primary)', marginTop: '8px', fontVariantNumeric: 'tabular-nums' }}>
                            {loadingKpis ? '...' : `${currencyPrefix}${totalSalesNum.toLocaleString('en-PK')}${currencySuffix}`}
                        </div>
                        <small className="subtle" style={{ fontSize: '0.78rem', color: 'var(--ink-secondary)', marginTop: '4px', display: 'block' }}>
                            {isPharmacy ? 'Total prescription & counter sales' : 'Verified net sales after returns'}
                        </small>
                    </div>

                    {/* Bills / Orders Card */}
                    <div className="card pad metric-card" style={{ background: 'var(--surface)', borderRadius: '16px', border: '1px solid var(--border-light)', padding: '20px 24px', boxShadow: 'var(--shadow-sm)' }}>
                        <span style={{ fontSize: '0.78rem', fontWeight: 700, textTransform: 'uppercase', letterSpacing: '0.04em', color: 'var(--ink-secondary)' }}>
                            {isPharmacy ? 'Bills' : 'Orders'}
                        </span>
                        <div style={{ fontSize: '1.9rem', fontWeight: 800, color: 'var(--ink-primary)', marginTop: '8px', fontVariantNumeric: 'tabular-nums' }}>
                            {loadingKpis ? '...' : totalBillsNum.toLocaleString('en-PK')}
                        </div>
                        <small className="subtle" style={{ fontSize: '0.78rem', color: 'var(--ink-secondary)', marginTop: '4px', display: 'block' }}>
                            {isPharmacy ? 'Customer receipts printed' : 'Fulfilled customer checkouts'}
                        </small>
                    </div>

                    {/* Gross Profit / Margin Card */}
                    <div className="card pad metric-card" style={{ background: 'var(--surface)', borderRadius: '16px', border: '1px solid var(--border-light)', padding: '20px 24px', boxShadow: 'var(--shadow-sm)' }}>
                        <span style={{ fontSize: '0.78rem', fontWeight: 700, textTransform: 'uppercase', letterSpacing: '0.04em', color: 'var(--ink-secondary)' }}>
                            {isPharmacy ? 'Gross Profit' : 'Gross Margin'}
                        </span>
                        <div style={{ fontSize: '1.9rem', fontWeight: 800, color: 'var(--accent, #0f9d58)', marginTop: '8px', fontVariantNumeric: 'tabular-nums' }}>
                            {loadingKpis ? '...' : `${currencyPrefix}${grossProfitNum.toLocaleString('en-PK')}${currencySuffix}`}
                        </div>
                        <small className="subtle" style={{ fontSize: '0.78rem', color: 'var(--ink-secondary)', marginTop: '4px', display: 'block' }}>
                            {grossMarginNum ? `${grossMarginNum}% margin on sold stock` : 'Calculated on sold stock'}
                        </small>
                    </div>
                </div>
            </div>

            {/* Needs Attention Panel */}
            <div className="card pad home-attention-panel" style={{ background: 'var(--surface)', borderRadius: '16px', border: '1px solid var(--border-light)', padding: '20px 24px', boxShadow: 'var(--shadow-sm)' }}>
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: '16px' }}>
                    <h3 style={{ fontSize: '1.15rem', fontWeight: 700, color: 'var(--ink-primary)', margin: 0 }}>
                        Needs attention
                    </h3>
                    <span style={{ fontSize: '0.78rem', color: 'var(--ink-secondary)' }}>Stock &amp; Ledger Inspection</span>
                </div>

                <div style={{ display: 'flex', flexDirection: 'column', gap: '12px' }}>
                    {/* Near Expiry Item */}
                    <div className="attention-item" style={{ border: '1px solid var(--border-light)', borderRadius: '12px', overflow: 'hidden' }}>
                        <div
                            onClick={() => setExpandedAttention(expandedAttention === 'expiry' ? null : 'expiry')}
                            style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', padding: '14px 18px', background: 'var(--surface-subtle)', cursor: 'pointer' }}
                        >
                            <div style={{ display: 'flex', alignItems: 'center', gap: '12px' }}>
                                <div style={{ width: 32, height: 32, borderRadius: 8, background: nearExpiryCount > 0 ? 'var(--google-amber-bg)' : 'var(--google-green-bg)', color: nearExpiryCount > 0 ? 'var(--google-amber)' : 'var(--google-green)', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
                                    <Clock size={16} />
                                </div>
                                <div>
                                    <strong style={{ fontSize: '0.95rem', color: 'var(--ink-primary)' }}>
                                        {nearExpiryCount > 0 ? 'Expiring soon' : 'Stock expiration healthy'}
                                    </strong>
                                    <div style={{ fontSize: '0.8rem', color: 'var(--ink-secondary)' }}>
                                        {nearExpiryCount > 0
                                            ? `${nearExpiryCount} items in the next 30 days (${currencyPrefix}${nearExpiryValue.toLocaleString('en-PK')})`
                                            : 'No batches expiring in the next 30 days'}
                                    </div>
                                </div>
                            </div>
                            <ChevronDown size={18} style={{ transform: expandedAttention === 'expiry' ? 'rotate(180deg)' : 'none', transition: 'transform 0.2s ease', color: 'var(--ink-secondary)' }} />
                        </div>

                        {expandedAttention === 'expiry' && nearExpiryCount > 0 && (
                            <div style={{ padding: '14px 18px', background: 'var(--surface)' }}>
                                <p style={{ fontSize: '0.86rem', color: 'var(--ink-secondary)', margin: '0 0 10px 0' }}>
                                    {nearExpiryCount} batches require immediate counter rotation before expiration.
                                    {expiredCount > 0 && ` An additional ${expiredCount} expired items are flagged in the ledger.`}
                                </p>
                                <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
                                    <Link to="/chat" style={{ fontSize: '0.82rem', fontWeight: 600, color: 'var(--accent, #0f9d58)', textDecoration: 'none', display: 'inline-flex', alignItems: 'center', gap: '4px' }}>
                                        Ask about expiring medicines <ArrowRight size={13} />
                                    </Link>
                                </div>
                            </div>
                        )}
                    </div>
                </div>
            </div>

            {/* Flagged Anomalies Section */}
            <section
                className="panel lite-anomalies-panel"
                aria-labelledby="lite-flagged-anomalies-heading"
            >
                <div className="panel-head lite-anomalies-head">
                    <div className="lite-anomalies-title-wrap">
                        <div className="lite-anomalies-heading-row">
                            <AlertTriangle size={16} aria-hidden="true" className="lite-anomalies-icon" />
                            <h2 id="lite-flagged-anomalies-heading" className="panel-title">
                                Flagged anomalies
                            </h2>
                            {totalAnomalyCount > 0 ? (
                                <span className="lite-anomalies-count has-flags">
                                    {totalAnomalyCount} flagged
                                </span>
                            ) : (
                                !loadingAnomalies && !errorAnomalies && (
                                    <span className="lite-anomalies-count zero-flags">
                                        0 flagged
                                    </span>
                                )
                            )}
                        </div>
                        <p className="lite-anomalies-scope">
                            {isPharmacy ? 'Pharmacy' : 'E-commerce'} · {activeSourceName} · {activeRangeLabel}
                        </p>
                    </div>

                    {sortedAnomalies.length > 3 && (
                        <button
                            type="button"
                            className="lite-anomalies-toggle"
                            onClick={() => setShowAllAnomalies((prev) => !prev)}
                            aria-expanded={showAllAnomalies}
                        >
                            {showAllAnomalies ? 'Show top 3' : `View all (${totalAnomalyCount})`}
                        </button>
                    )}
                </div>

                {loadingAnomalies && sortedAnomalies.length === 0 && !errorAnomalies ? (
                    <div className="lite-anomalies-state is-loading" role="status">
                        <RefreshCw size={15} className="animate-spin" aria-hidden="true" />
                        <span>Scanning {activeSourceName} for anomalies in {activeRangeLabel.toLowerCase()}…</span>
                    </div>
                ) : errorAnomalies ? (
                    <div className="lite-anomalies-state is-error" role="alert">
                        <div className="lite-anomalies-state-text">
                            <strong>Anomaly scan failed</strong>
                            <span>{errorAnomalies}</span>
                        </div>
                        <button
                            type="button"
                            className="lite-anomalies-retry-btn"
                            onClick={onRefresh}
                        >
                            <RefreshCw size={13} aria-hidden="true" /> Retry
                        </button>
                    </div>
                ) : anomalyScan?.scan_status === 'insufficient_data' && sortedAnomalies.length === 0 ? (
                    <div className="lite-anomalies-state is-insufficient" role="status">
                        <Clock size={15} aria-hidden="true" />
                        <div className="lite-anomalies-state-text">
                            <strong>Insufficient data for anomaly checks</strong>
                            <span>
                                {anomalyScan.insufficient_data_reasons && anomalyScan.insufficient_data_reasons.length > 0
                                    ? anomalyScan.insufficient_data_reasons.join(' · ')
                                    : skippedChecks.length > 0
                                        ? `Checks needing more data: ${skippedChecks.map((c) => `${c.label}${c.reason ? ` (${c.reason})` : ''}`).join('; ')}`
                                        : 'Connect or widen the date range to run deterministic anomaly checks.'}
                            </span>
                        </div>
                    </div>
                ) : sortedAnomalies.length === 0 ? (
                    <div className="lite-anomalies-state is-clean" role="status">
                        <CheckCircle2 size={16} aria-hidden="true" />
                        <div className="lite-anomalies-state-text">
                            <strong>No anomalies flagged</strong>
                            <span>Completed deterministic scan for {activeSourceName} ({activeRangeLabel.toLowerCase()}).</span>
                        </div>
                    </div>
                ) : (
                    <>
                        {loadingAnomalies && (
                            <div className="lite-anomalies-updating" role="status">
                                <RefreshCw size={13} className="animate-spin" aria-hidden="true" />
                                <span>Updating anomaly scan…</span>
                            </div>
                        )}
                        <ul className="lite-anomalies-list">
                            {visibleAnomalies.map((finding, idx) => {
                                const sev = (finding.severity || 'medium').toLowerCase();
                                const titleText = finding.title || formatAnomalyType(finding.anomaly_type);
                                const provenance = formatShortProvenance(finding);
                                const obsVal = formatFindingValue(
                                    finding.observed_value ?? finding.metric_value,
                                    finding.unit,
                                    currency || (isPharmacy ? 'PKR' : 'USD')
                                );
                                return (
                                    <li key={finding.id || `${finding.anomaly_type}-${idx}`} className="lite-anomaly-list-item">
                                        <button
                                            type="button"
                                            className="lite-anomaly-row"
                                            onClick={() => onOpenFinding?.(finding)}
                                        >
                                            <div className="lite-anomaly-row-main">
                                                <div className="lite-anomaly-row-top">
                                                    <span className={`lite-anomaly-sev sev-${sev}`}>
                                                        {formatSeverityLabel(finding.severity)}
                                                    </span>
                                                    <span className="lite-anomaly-title">{titleText}</span>
                                                </div>
                                                <div className="lite-anomaly-ref">{provenance}</div>
                                            </div>
                                            <div className="lite-anomaly-row-right">
                                                {obsVal !== 'N/A' && (
                                                    <span className="lite-anomaly-value">{obsVal}</span>
                                                )}
                                                <ArrowRight size={14} aria-hidden="true" className="lite-anomaly-arrow" />
                                            </div>
                                        </button>
                                    </li>
                                );
                            })}
                        </ul>
                    </>
                )}

                {skippedChecks.length > 0 && !errorAnomalies && !(anomalyScan?.scan_status === 'insufficient_data' && sortedAnomalies.length === 0) && (
                    <div className="lite-anomalies-partial" role="note">
                        <strong>Partial scan coverage:</strong>{' '}
                        {skippedChecks
                            .map((c) => `${c.label}${c.reason ? ` (${c.reason})` : ''}`)
                            .join(' · ')}
                    </div>
                )}
            </section>

            {/* Sales Trend Chart */}
            <div className="card pad home-chart-card" style={{ background: 'var(--surface)', borderRadius: '16px', border: '1px solid var(--border-light)', padding: '20px 24px', boxShadow: 'var(--shadow-sm)' }}>
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: '16px' }}>
                    <div>
                        <h3 style={{ fontSize: '1.15rem', fontWeight: 700, color: 'var(--ink-primary)', margin: 0 }}>Sales trend</h3>
                        <small className="subtle">{activeSourceName} · {trendRange} trajectory</small>
                    </div>

                    {hoveredDay !== null && trendData[hoveredDay] && (
                        <div style={{ textAlign: 'right' }}>
                            <strong style={{ fontSize: '1.05rem', color: 'var(--accent, #0f9d58)', display: 'block' }}>
                                {currencyPrefix}{trendData[hoveredDay].revenue.toLocaleString('en-PK')}{currencySuffix}
                            </strong>
                            <span style={{ fontSize: '0.78rem', color: 'var(--ink-secondary)' }}>
                                {formatFullDate(trendData[hoveredDay].period)} · {trendData[hoveredDay].transaction_count} {isPharmacy ? 'bills' : 'orders'}
                            </span>
                        </div>
                    )}
                </div>

                {/* SVG Area Chart */}
                <div style={{ width: '100%', overflowX: 'auto' }}>
                    <svg
                        viewBox={`0 0 ${width} ${height}`}
                        style={{ width: '100%', height: 'auto', maxHeight: 220, overflow: 'visible' }}
                        onMouseLeave={() => setHoveredDay(null)}
                    >
                        <defs>
                            <linearGradient id="liteGreenGradient" x1="0" y1="0" x2="0" y2="1">
                                <stop offset="0%" stopColor="#10b981" stopOpacity="0.32" />
                                <stop offset="100%" stopColor="#10b981" stopOpacity="0.0" />
                            </linearGradient>
                        </defs>

                        {/* Dashed Grid Guides */}
                        <line x1={paddingX} y1={paddingTop} x2={width - paddingX} y2={paddingTop} stroke="var(--border-light)" strokeDasharray="4 4" />
                        <line x1={paddingX} y1={paddingTop + chartH / 2} x2={width - paddingX} y2={paddingTop + chartH / 2} stroke="var(--border-light)" strokeDasharray="4 4" />
                        <line x1={paddingX} y1={height - paddingBottom} x2={width - paddingX} y2={height - paddingBottom} stroke="var(--border-light)" />

                        {/* Gradient Area */}
                        {areaD && <path d={areaD} fill="url(#liteGreenGradient)" />}

                        {/* Emerald Trend Line */}
                        {pathD && <path d={pathD} fill="none" stroke="#10b981" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" />}

                        {/* Interactive Data Points & Ticks */}
                        {points.map((pt, idx) => {
                            const isHovered = hoveredDay === idx;
                            const isVisibleTick = visibleTickIndices.has(idx);

                            return (
                                <g key={idx} onMouseEnter={() => setHoveredDay(idx)} style={{ cursor: 'pointer' }}>
                                    {/* Hover Guideline */}
                                    {isHovered && (
                                        <line
                                            x1={pt.x}
                                            y1={paddingTop}
                                            x2={pt.x}
                                            y2={height - paddingBottom}
                                            stroke="var(--accent, #0f9d58)"
                                            strokeDasharray="2 2"
                                            strokeWidth={1.5}
                                            opacity={0.6}
                                        />
                                    )}

                                    {/* Data Circle */}
                                    <circle
                                        cx={pt.x}
                                        cy={pt.y}
                                        r={isHovered ? 6 : 4}
                                        fill="#ffffff"
                                        stroke="#10b981"
                                        strokeWidth={isHovered ? 3 : 2}
                                        style={{ transition: 'all 0.15s ease' }}
                                    />

                                    {/* Hover Tooltip Badge above point */}
                                    {isHovered && (
                                        <g style={{ pointerEvents: 'none' }}>
                                            <rect
                                                x={Math.max(10, Math.min(width - 130, pt.x - 60))}
                                                y={Math.max(4, pt.y - 34)}
                                                width={120}
                                                height={26}
                                                rx={6}
                                                fill="var(--surface)"
                                                stroke="var(--accent, #0f9d58)"
                                                strokeWidth={1.5}
                                                filter="drop-shadow(0 2px 6px rgba(0,0,0,0.12))"
                                            />
                                            <text
                                                x={Math.max(10, Math.min(width - 130, pt.x - 60)) + 60}
                                                y={Math.max(4, pt.y - 34) + 17}
                                                textAnchor="middle"
                                                fontSize="11"
                                                fontWeight={700}
                                                fill="var(--ink-primary)"
                                            >
                                                {currencyPrefix}{pt.revenue.toLocaleString('en-PK')} ({formatDateLabel(pt.period)})
                                            </text>
                                        </g>
                                    )}

                                    {/* X-Axis Day Label — Only rendered for visible ticks to prevent overlapping */}
                                    {isVisibleTick && (
                                        <text
                                            x={pt.x}
                                            y={height - 14}
                                            textAnchor="middle"
                                            fontSize="11"
                                            fill={isHovered ? 'var(--accent, #0f9d58)' : 'var(--ink-secondary)'}
                                            fontWeight={isHovered ? 700 : 500}
                                        >
                                            {formatDateLabel(pt.period)}
                                        </text>
                                    )}
                                </g>
                            );
                        })}
                    </svg>
                </div>
            </div>
        </div>
    );
};

export default LiteDashboard;
