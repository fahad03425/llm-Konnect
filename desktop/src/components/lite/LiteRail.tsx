import React, { useState, useEffect } from 'react';
import { NavLink } from 'react-router-dom';
import {
    LayoutDashboard,
    ShieldAlert,
    UploadCloud,
    FolderTree,
    MessageSquare,
    CalendarDays,
    Settings,
    Layers,
    Lock,
    PanelLeftClose,
    PanelLeftOpen
} from 'lucide-react';
import AppLogo from '../common/AppLogo';
import { useUser } from '../../context/UserContext';
import { useAuth } from '../../context/AuthContext';

export const LiteRail: React.FC = () => {
    const [collapsed, setCollapsed] = useState(() => localStorage.getItem('llm-konnect-sidebar-collapsed') === 'true');
    const { user, openSettings, toggleAppMode } = useUser();
    const { lockApp } = useAuth();

    useEffect(() => {
        localStorage.setItem('llm-konnect-sidebar-collapsed', String(collapsed));
    }, [collapsed]);

    const isPharmacy = user.domain === 'pharmacy';
    const shopName = user.organization || (isPharmacy ? 'Rehman Pharmacy' : 'Gul Online Store');
    const shopSubtitle = isPharmacy ? 'Pharmacy · Main branch' : 'Online Store · Storefront';
    const avatarLetter = shopName.charAt(0).toUpperCase() || 'K';

    return (
        <aside className={`lite-rail${collapsed ? ' lite-rail--collapsed' : ''}`} aria-label="Main navigation">
            <div className="rail-top">
                {/* Brand Header + Collapse Toggle */}
                <div className="brand lite-brand">
                    {!collapsed && (
                        <>
                            <AppLogo size={18} className="brand-logo-mark" />
                            <strong className="lite-brand-title">
                                LLM-Konnect
                            </strong>
                            <span className="titlebar-badge lite-brand-badge">
                                Lite
                            </span>
                        </>
                    )}
                    <button
                        type="button"
                        className="sidebar-toggle"
                        aria-expanded={!collapsed}
                        aria-controls="lite-workspace-navigation"
                        aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
                        title={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
                        onClick={() => setCollapsed(prev => !prev)}
                    >
                        {collapsed ? <PanelLeftOpen size={20} /> : <PanelLeftClose size={20} />}
                    </button>
                </div>

                {/* Navigation Items (Order: Home -> Add Data -> My Data -> Ask -> Store Alerts -> Weekly Report) */}
                <nav id="lite-workspace-navigation" className="nav-menu lite-nav-menu">
                    <NavLink
                        to="/"
                        end
                        title="Home"
                        className={({ isActive }) => `nav-item ${isActive ? 'active' : ''}`}
                    >
                        <LayoutDashboard size={20} />
                        <span>Home</span>
                    </NavLink>

                    <NavLink
                        to="/connect"
                        title="Add Data"
                        className={({ isActive }) => `nav-item ${isActive ? 'active' : ''}`}
                    >
                        <UploadCloud size={20} />
                        <span>Add Data</span>
                    </NavLink>

                    <NavLink
                        to="/files"
                        title="My Data"
                        className={({ isActive }) => `nav-item ${isActive ? 'active' : ''}`}
                    >
                        <FolderTree size={20} />
                        <span>My Data</span>
                    </NavLink>

                    <NavLink
                        to="/chat"
                        title="Ask"
                        className={({ isActive }) => `nav-item ${isActive ? 'active' : ''}`}
                    >
                        <MessageSquare size={20} />
                        <span>Ask</span>
                    </NavLink>

                    <NavLink
                        to="/anomalies"
                        title="Store Alerts"
                        className={({ isActive }) => `nav-item ${isActive ? 'active' : ''}`}
                    >
                        <ShieldAlert size={20} />
                        <span>Store Alerts</span>
                    </NavLink>

                    <NavLink
                        to="/weekly-report"
                        title="Weekly Report"
                        className={({ isActive }) => `nav-item ${isActive ? 'active' : ''}`}
                    >
                        <CalendarDays size={20} />
                        <span>Weekly Report</span>
                    </NavLink>
                </nav>
            </div>

            {/* Rail Footer */}
            <div className="rail-foot lite-rail-foot">
                {/* Shop Info Card */}
                <div className="rail-shop-info" title={`${shopName} · ${shopSubtitle}`}>
                    <div className="rail-shop-avatar">
                        {avatarLetter}
                    </div>
                    {!collapsed && (
                        <div className="rail-shop-details">
                            <span className="rail-shop-name">{shopName}</span>
                            <span className="rail-shop-type">{shopSubtitle}</span>
                        </div>
                    )}
                </div>

                {/* Pro Switch Button */}
                <button
                    type="button"
                    className="nav-item lite-rail-action lite-rail-action--accent"
                    onClick={toggleAppMode}
                    title="Switch to LLM-Konnect Pro mode"
                >
                    <Layers size={18} />
                    <span>Switch to Pro</span>
                </button>

                {/* Settings Button */}
                <button
                    type="button"
                    className="nav-item lite-rail-action"
                    onClick={openSettings}
                    title="Settings"
                >
                    <Settings size={18} />
                    <span>Settings</span>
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
