import { apiFetch } from '../utils/api';
import { useState, useEffect } from 'react';
import { NavLink } from 'react-router-dom';
import {
    LayoutDashboard,
    Database,
    Files,
    MessageSquare,
    CalendarDays,
    Settings,
    Shield,
    Lock,
    Sparkles,
    RefreshCw,
    PanelLeftClose,
    PanelLeftOpen,
    AlertTriangle
} from 'lucide-react';
import AppLogo from './common/AppLogo';
import { useUser } from '../context/UserContext';
import { useAuth } from '../context/AuthContext';
import { useReport } from '../context/ReportContext';
import { useChat } from '../context/ChatContext';

const Sidebar = () => {
    const [collapsed, setCollapsed] = useState(() => localStorage.getItem('llm-konnect-sidebar-collapsed') === 'true');
    const { openSettings, activeDomainMeta, toggleAppMode } = useUser();
    const { lockApp } = useAuth();
    const { weeklyIsGenerating } = useReport();
    const { isLoading, isGenerating } = useChat();
    const chatIsLoading = Boolean(isGenerating || isLoading);
    const [ollamaActive, setOllamaActive] = useState<boolean | null>(null);
    const statusLabel = ollamaActive ? 'Ollama: Active' : ollamaActive === false ? 'Ollama: Offline' : 'Backend: Connecting';

    useEffect(() => {
        localStorage.setItem('llm-konnect-sidebar-collapsed', String(collapsed));
    }, [collapsed]);

    useEffect(() => {
        let isMounted = true;
        let timerId: ReturnType<typeof setTimeout>;

        const checkOllama = async () => {
            let active: boolean | null = null;
            try {
                const res = await apiFetch('/api/ollama/status');
                if (res.ok) {
                    const data = await res.json();
                    active = data.available === true;
                } else {
                    active = false;
                }
            } catch {
                active = null;
            }

            if (isMounted) {
                setOllamaActive(prev => {
                    if (prev !== true && active === true) {
                        window.dispatchEvent(new CustomEvent('models:updated'));
                    }
                    return prev === true && active === null ? true : active;
                });
                // When offline (e.g. while starting up), poll quickly (3s) to show Active ASAP; when active, poll every 10s
                timerId = setTimeout(checkOllama, active ? 10000 : 3000);
            }
        };

        checkOllama();
        return () => {
            isMounted = false;
            clearTimeout(timerId);
        };
    }, []);

    return (
        <aside className={`sidebar${collapsed ? ' sidebar--collapsed' : ''}`}>
            <div className="brand">
                <div className="brand-header">
                    {!collapsed && <>
                        <AppLogo size={18} className="brand-logo-mark" />
                        <div className="brand-title">LLM-Konnect</div>
                    </>}
                    <button
                        type="button"
                        className="sidebar-toggle"
                        aria-expanded={!collapsed}
                        aria-controls="workspace-navigation"
                        aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
                        title={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
                        onClick={() => setCollapsed(!collapsed)}
                    >
                        {collapsed ? <PanelLeftOpen size={20} /> : <PanelLeftClose size={20} />}
                    </button>
                </div>
                <div className="status-badge" title={statusLabel} style={{ borderColor: ollamaActive ? 'rgba(74, 222, 128, 0.25)' : 'rgba(239, 68, 68, 0.25)' }}>
                    <div className="status-dot" style={{ background: ollamaActive ? '#4ade80' : '#ef4444', boxShadow: ollamaActive ? '0 0 8px rgba(74, 222, 128, 0.6)' : '0 0 8px rgba(239, 68, 68, 0.6)' }} />
                    <span style={{ color: ollamaActive ? '#4ade80' : '#f87171' }}>{statusLabel}</span>
                </div>
            </div>

            <nav id="workspace-navigation" className="nav-menu" aria-label="Workspace">
                <NavLink to="/" title="Dashboard" className={({ isActive }) => `nav-item ${isActive ? 'active' : ''}`}>
                    <LayoutDashboard size={19} />
                    <span>Dashboard</span>
                </NavLink>
                <NavLink to="/connect" title="Connect Source" className={({ isActive }) => `nav-item ${isActive ? 'active' : ''}`}>
                    <Database size={19} />
                    <span>Connect Source</span>
                </NavLink>
                <NavLink to="/files" title="Uploaded Files" className={({ isActive }) => `nav-item ${isActive ? 'active' : ''}`}>
                    <Files size={19} />
                    <span>Uploaded Files</span>
                </NavLink>
                <NavLink to="/chat" title="RAG Chatbot" className={({ isActive }) => `nav-item ${isActive ? 'active' : ''}`}>
                    <MessageSquare size={19} />
                    <span style={{ flex: 1 }}>RAG Chatbot</span>
                    {chatIsLoading && (
                        <RefreshCw size={14} className="animate-spin" style={{ color: 'var(--brand-teal)' }} />
                    )}
                </NavLink>
                <NavLink to="/weekly-report" title="Weekly Report" className={({ isActive }) => `nav-item ${isActive ? 'active' : ''}`}>
                    <CalendarDays size={19} />
                    <span style={{ flex: 1 }}>Weekly Report</span>
                    {weeklyIsGenerating && (
                        <RefreshCw size={14} className="animate-spin" style={{ color: 'var(--brand-teal)' }} />
                    )}
                </NavLink>
                <NavLink to="/anomalies" title="Anomalies" className={({ isActive }) => `nav-item ${isActive ? 'active' : ''}`}>
                    <AlertTriangle size={19} />
                    <span style={{ flex: 1 }}>Anomalies</span>
                </NavLink>
            </nav>

            <div className="sidebar-bottom">
                <button
                    className="nav-item"
                    onClick={toggleAppMode}
                    style={{ marginBottom: '0.25rem', color: '#10b981' }}
                    title="Switch to LLM-Konnect Lite"
                >
                    <Sparkles size={18} />
                    <span style={{ fontWeight: 600 }}>Switch to Lite</span>
                </button>
                <button
                    className="nav-item"
                    onClick={openSettings}
                    title="Settings"
                >
                    <Settings size={18} />
                    <span>Settings</span>
                </button>
                <button
                    className="nav-item"
                    onClick={openSettings}
                    title={`Domain: ${activeDomainMeta.name}`}
                    style={{ marginBottom: '0.25rem' }}
                >
                    <Shield size={18} />
                    <span>Domain: {activeDomainMeta.name}</span>
                </button>
                <button className="btn-lock" onClick={lockApp} title="Lock Workspace (Ctrl+L)">
                    <Lock size={15} />
                    <span>Lock App (Ctrl+L)</span>
                </button>
            </div>
        </aside>
    );
};

export default Sidebar;
