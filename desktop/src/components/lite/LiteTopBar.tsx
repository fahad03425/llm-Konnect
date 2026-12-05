import React from 'react';
import { useLocation, Link } from 'react-router-dom';
import {
    Sun,
    Moon,
    Clock,
    Store
} from 'lucide-react';
import { useUser } from '../../context/UserContext';
import { useReport } from '../../context/ReportContext';

const ROUTE_TITLES: Record<string, string> = {
    '/': 'Home',
    '/connect': 'Add Data',
    '/files': 'My Data',
    '/chat': 'Ask',
    '/weekly-report': 'Weekly Report'
};

export const LiteTopBar: React.FC = () => {
    const location = useLocation();
    const { user, theme, toggleTheme, openSettings, activeDomainMeta } = useUser();
    const { weeklyIsGenerating } = useReport();

    const title = ROUTE_TITLES[location.pathname] || 'Home';
    const isPharmacy = user.domain === 'pharmacy';
    const shopName =
        user.organization ||
        (isPharmacy
            ? 'Rehman Pharmacy'
            : user.domain === 'finance'
                ? 'Crescent Ledger & Advisory'
                : 'Gul Online Store');

    return (
        <header className="lite-topbar">
            <div style={{ display: 'flex', alignItems: 'center', gap: '16px' }}>
                <h1 style={{ fontSize: '1.25rem', fontWeight: 700, margin: 0, color: 'var(--ink-primary)' }}>
                    {title}
                </h1>
                {weeklyIsGenerating && location.pathname !== '/weekly-report' && (
                    <Link
                        to="/weekly-report"
                        style={{
                            display: 'inline-flex',
                            alignItems: 'center',
                            gap: '6px',
                            padding: '3px 10px',
                            borderRadius: '9999px',
                            background: 'var(--accent-container, #e6f4ea)',
                            color: 'var(--accent-text, #0d652d)',
                            fontSize: 'var(--text-size-label)',
                            fontWeight: 600,
                            textDecoration: 'none'
                        }}
                    >
                        <Clock size={13} className="animate-spin" />
                        Report is being prepared...
                    </Link>
                )}
            </div>

            <div style={{ display: 'flex', alignItems: 'center', gap: '12px' }}>
                <button
                    type="button"
                    onClick={openSettings}
                    title="Switch between Pharmacy and Online Store"
                    style={{
                        display: 'inline-flex',
                        alignItems: 'center',
                        gap: '6px',
                        fontSize: 'var(--text-size-label)',
                        fontWeight: 600,
                        color: 'var(--ink-primary)',
                        background: 'var(--surface-subtle, #f1f4f9)',
                        padding: '4px 12px',
                        borderRadius: '9999px',
                        border: '1px solid var(--border-light, #e3e8ee)',
                        cursor: 'pointer'
                    }}
                >
                    <Store size={14} color="var(--accent, #0f9d58)" />
                    <span>{shopName} · {activeDomainMeta?.name || (isPharmacy ? 'Pharmacy' : 'Online Store')}</span>
                </button>

                {/* Theme Toggle */}
                <button
                    type="button"
                    onClick={toggleTheme}
                    className="icon-btn"
                    title={theme === 'dark' ? 'Switch to Light' : 'Switch to Dark'}
                    style={{
                        background: 'transparent',
                        border: 'none',
                        cursor: 'pointer',
                        color: 'var(--ink-secondary)',
                        padding: '6px',
                        borderRadius: '50%',
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'center'
                    }}
                >
                    {theme === 'dark' ? <Sun size={18} /> : <Moon size={18} />}
                </button>
            </div>
        </header>
    );
};

export default LiteTopBar;

