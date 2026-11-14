import React from 'react';
import { NavLink } from 'react-router-dom';
import {
    LayoutDashboard,
    UploadCloud,
    FolderTree,
    MessageSquare,
    CalendarDays,
    Settings,
    Shield,
    Layers,
    Lock
} from 'lucide-react';
import AppLogo from '../common/AppLogo';
import { useUser } from '../../context/UserContext';
import { useAuth } from '../../context/AuthContext';

export const LiteRail: React.FC = () => {
    const { user, openSettings, toggleAppMode, activeDomainMeta } = useUser();
    const { lockApp } = useAuth();

    const isPharmacy = user.domain === 'pharmacy';
    const shopName = user.organization || (isPharmacy ? 'Rehman Pharmacy' : 'Gul Online Store');
    const shopSubtitle = isPharmacy ? 'Pharmacy · Main branch' : 'Online Store · Storefront';
    const avatarLetter = shopName.charAt(0).toUpperCase() || 'K';

    return (
        <aside className="lite-rail" aria-label="Main navigation">
            <div className="rail-top">
                {/* Brand Header */}
                <div className="brand lite-brand" style={{ padding: '20px 20px 16px', display: 'flex', alignItems: 'center', gap: '10px' }}>
                    <AppLogo size={18} className="brand-logo-mark" />
                    <strong style={{ fontSize: '1.12rem', fontWeight: 700, color: 'var(--ink-primary)', letterSpacing: '-0.01em' }}>
                        LLM-Konnect
                    </strong>
                    <span className="titlebar-badge" style={{ fontSize: '0.68rem', fontWeight: 700, padding: '2px 7px', borderRadius: 9999, background: 'var(--accent-container, #e6f4ea)', color: 'var(--accent-text, #0d652d)', textTransform: 'uppercase' }}>
                        Lite
                    </span>
                </div>

                {/* Navigation Items (Order: Home -> Add Data -> My Data -> Ask -> Weekly Report) */}
                <nav className="nav-menu" style={{ padding: '0 12px', display: 'flex', flexDirection: 'column', gap: '4px' }}>
                    <NavLink
                        to="/"
                        end
                        className={({ isActive }) => `nav-item ${isActive ? 'active' : ''}`}
                    >
                        <LayoutDashboard size={20} />
                        <span>Home</span>
                    </NavLink>

                    <NavLink
                        to="/connect"
                        className={({ isActive }) => `nav-item ${isActive ? 'active' : ''}`}
                    >
                        <UploadCloud size={20} />
                        <span>Add Data</span>
                    </NavLink>

                    <NavLink
                        to="/files"
                        className={({ isActive }) => `nav-item ${isActive ? 'active' : ''}`}
                    >
                        <FolderTree size={20} />
                        <span>My Data</span>
                    </NavLink>

                    <NavLink
                        to="/chat"
                        className={({ isActive }) => `nav-item ${isActive ? 'active' : ''}`}
                    >
                        <MessageSquare size={20} />
                        <span>Ask</span>
                    </NavLink>

                    <NavLink
                        to="/weekly-report"
                        className={({ isActive }) => `nav-item ${isActive ? 'active' : ''}`}
                    >
                        <CalendarDays size={20} />
                        <span>Weekly Report</span>
                    </NavLink>
                </nav>
            </div>

            {/* Rail Footer */}
            <div className="rail-foot" style={{ padding: '16px 12px', borderTop: '1px solid var(--border-color, #d9e4de)', display: 'flex', flexDirection: 'column', gap: '8px' }}>
                {/* Shop Info Card */}
                <div className="rail-shop-info" style={{ display: 'flex', alignItems: 'center', gap: '10px', padding: '10px 12px', background: 'var(--surface-container, #edf3ef)', borderRadius: '12px' }}>
                    <div className="rail-shop-avatar" style={{ width: 34, height: 34, borderRadius: '50%', background: 'var(--accent, #0f9d58)', color: '#ffffff', display: 'flex', alignItems: 'center', justifyContent: 'center', fontWeight: 700, fontSize: '0.92rem' }}>
                        {avatarLetter}
                    </div>
                    <div className="rail-shop-details" style={{ display: 'flex', flexDirection: 'column', overflow: 'hidden' }}>
                        <span className="rail-shop-name" style={{ fontWeight: 600, fontSize: '0.88rem', color: 'var(--ink-primary)', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                            {shopName}
                        </span>
                        <span className="rail-shop-type" style={{ fontSize: '0.74rem', color: 'var(--ink-secondary)' }}>
                            {shopSubtitle}
                        </span>
                    </div>
                </div>

                {/* Pro Switch Button */}
                <button
                    type="button"
                    className="nav-item"
                    onClick={toggleAppMode}
                    style={{ marginBottom: '0.25rem', color: 'var(--accent, #0f9d58)', fontWeight: 600, background: 'transparent', border: 'none', width: '100%', textAlign: 'left', cursor: 'pointer' }}
                    title="Switch to LLM-Konnect Pro mode"
                >
                    <Layers size={18} />
                    <span>Switch to Pro</span>
                </button>

                {/* Settings Button */}
                <button
                    type="button"
                    className="nav-item"
                    onClick={openSettings}
                    style={{ background: 'transparent', border: 'none', width: '100%', textAlign: 'left', cursor: 'pointer' }}
                >
                    <Settings size={18} />
                    <span>Settings</span>
                </button>

                {/* Domain Button */}
                <button
                    type="button"
                    className="nav-item"
                    onClick={openSettings}
                    style={{ marginBottom: '0.25rem', background: 'transparent', border: 'none', width: '100%', textAlign: 'left', cursor: 'pointer' }}
                >
                    <Shield size={18} />
                    <span>Domain: {activeDomainMeta?.name || (isPharmacy ? 'Pharmacy & Health' : 'E-Commerce & Retail')}</span>
                </button>

                {/* Lock App (Ctrl+L) Pill Button */}
                <button
                    type="button"
                    className="btn-lock"
                    onClick={lockApp}
                    title="Lock Application (Ctrl+L)"
                >
                    <Lock size={15} />
                    <span>Lock App (Ctrl+L)</span>
                </button>
            </div>
        </aside>
    );
};

export default LiteRail;

