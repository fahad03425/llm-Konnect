import React from 'react';
import { useLocation, Link } from 'react-router-dom';
import {
    Sun,
    Moon,
    Lock,
    Layers,
    Clock
} from 'lucide-react';
import { useUser } from '../../context/UserContext';
import { useAuth } from '../../context/AuthContext';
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
    const { user, theme, toggleTheme, toggleAppMode } = useUser();
    const { lockApp } = useAuth();
    const { weeklyIsGenerating } = useReport();

    const title = ROUTE_TITLES[location.pathname] || 'Home';
    const isPharmacy = user.domain === 'pharmacy';
    const shopName = user.organization || (isPharmacy ? 'Rehman Pharmacy' : 'Gul Online Store');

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
                            fontSize: '0.78rem',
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
                <span className="shop-badge" style={{ fontSize: '0.82rem', fontWeight: 600, color: 'var(--ink-secondary)', background: 'var(--surface-subtle, #f1f4f9)', padding: '4px 12px', borderRadius: '9999px' }}>
                    {shopName}
                </span>

                {/* Switch to Pro Toggle */}
                <button
                    type="button"
                    onClick={toggleAppMode}
                    className="mode-switch-btn"
                    title="Switch to LLM-Konnect Pro mode"
                    style={{
                        display: 'inline-flex',
                        alignItems: 'center',
                        gap: '6px',
                        padding: '4px 12px',
                        borderRadius: '9999px',
                        fontSize: '0.78rem',
                        fontWeight: 600,
                        cursor: 'pointer',
                        background: 'var(--surface-subtle, #f1f4f9)',
                        color: 'var(--ink-primary)',
                        border: '1px solid var(--border-light, #e3e8ee)'
                    }}
                >
                    <Layers size={14} color="var(--accent, #0f9d58)" />
                    <span>Switch to Pro</span>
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

                {/* Lock Workspace */}
                <button
                    type="button"
                    onClick={lockApp}
                    className="icon-btn"
                    title="Lock Workspace (Ctrl+L)"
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
                    <Lock size={17} />
                </button>
            </div>
        </header>
    );
};

export default LiteTopBar;

