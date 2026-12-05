import { useState, useEffect } from 'react';
import { useUser, DOMAIN_METAS } from '../../context/UserContext';
import type { DomainType } from '../../context/UserContext';
import { useAuth } from '../../context/AuthContext';
import { apiFetch } from '../../utils/api';
import {
    X,
    Check,
    CheckCircle2,
    RotateCcw,
    Trash2,
    AlertTriangle,
    Sparkles,
    Sun,
    Moon,
    Layers,
    SlidersHorizontal,
    Mic,
    Shield,
} from 'lucide-react';
import './SettingsModal.css';
import ModelSettings from './ModelSettings';
import SpeechSettings from './SpeechSettings';
import { SecuritySettingsTab } from '../auth/SecuritySettingsTab';
import { AdvancedSection } from './AdvancedSection';

type SettingsTabId = 'general' | 'ai' | 'voice' | 'security';

const SETTINGS_TABS: {
    id: SettingsTabId;
    label: string;
    subtitle: string;
    icon: typeof SlidersHorizontal;
}[] = [
        {
            id: 'general',
            label: 'General',
            subtitle: 'App mode, appearance, business type, and profile.',
            icon: SlidersHorizontal,
        },
        {
            id: 'ai',
            label: 'AI Assistant',
            subtitle: 'Choose between private offline AI or fast online AI.',
            icon: Sparkles,
        },
        {
            id: 'voice',
            label: 'Voice',
            subtitle: 'Voice typing language and read-aloud voice.',
            icon: Mic,
        },
        {
            id: 'security',
            label: 'Security',
            subtitle: 'Auto-lock timer, password, and session controls.',
            icon: Shield,
        },
    ];

const SHORT_DOMAIN_DESC: Record<DomainType, string> = {
    pharmacy: 'Stock expiry, medicines, prescriptions & counter sales.',
    ecommerce: 'Orders, products, customers & online store sales.',
    finance: 'Tally ledgers, invoices, expenses, payroll & SME bookkeeping.',
};

export default function SettingsModal() {
    const {
        user,
        setDomain,
        updateProfile,
        resetProfile,
        isSettingsOpen,
        closeSettings,
        theme,
        setTheme,
        appMode,
        setAppMode,
    } = useUser();
    const { performCleanStart } = useAuth();

    const [activeTab, setActiveTab] = useState<SettingsTabId>('general');
    const [accountName, setAccountName] = useState(user.accountName);
    const [organization, setOrganization] = useState(user.organization);
    const [email, setEmail] = useState(user.email);
    const [activeDomain, setActiveDomain] = useState<DomainType>(user.domain);
    const [savedMsg, setSavedMsg] = useState(false);
    const [isResetDialogOpen, setIsResetDialogOpen] = useState(false);
    const [isResettingApp, setIsResettingApp] = useState(false);
    const [resetError, setResetError] = useState<string | null>(null);

    useEffect(() => {
        if (isSettingsOpen) {
            setAccountName(user.accountName);
            setOrganization(user.organization);
            setEmail(user.email);
            setActiveDomain(user.domain);
            setSavedMsg(false);
        }
    }, [isSettingsOpen, user.accountName, user.organization, user.email, user.domain]);

    useEffect(() => {
        if (!isSettingsOpen) return;
        const onKeyDown = (e: KeyboardEvent) => {
            if (e.key === 'Escape') {
                closeSettings();
            }
        };
        window.addEventListener('keydown', onKeyDown);
        return () => window.removeEventListener('keydown', onKeyDown);
    }, [isSettingsOpen, closeSettings]);

    const hasGeneralChanges =
        accountName.trim() !== user.accountName ||
        organization.trim() !== user.organization ||
        email.trim() !== user.email ||
        activeDomain !== user.domain;

    const handleSave = () => {
        updateProfile({
            accountName: accountName.trim() || 'Admin User',
            organization: organization.trim() || 'My Workspace',
            email: email.trim() || 'admin@konnect.ai',
            domain: activeDomain,
        });
        setDomain(activeDomain);
        setSavedMsg(true);
        setTimeout(() => {
            setSavedMsg(false);
            closeSettings();
        }, 650);
    };

    const handleResetOnboarding = () => {
        if (window.confirm('Reset first-time setup and recreate your account profile?')) {
            resetProfile();
            closeSettings();
        }
    };

    const handleConfirmResetApplication = async () => {
        if (isResettingApp) return;
        setIsResettingApp(true);
        setResetError(null);
        try {
            const res = await apiFetch('/api/security/reset-application', { method: 'POST' });
            if (!res.ok) {
                const body = await res.json().catch(() => ({}));
                throw new Error(body?.detail || `Reset failed (${res.status})`);
            }
            localStorage.clear();
            sessionStorage.clear();
            performCleanStart();
            resetProfile();
            setIsResetDialogOpen(false);
            closeSettings();
            window.location.reload();
        } catch (err: any) {
            setResetError(err?.message || 'Failed to reset application data. Please try again.');
        } finally {
            setIsResettingApp(false);
        }
    };

    const currentTabMeta = SETTINGS_TABS.find(t => t.id === activeTab) || SETTINGS_TABS[0];

    return (
        <div
            className="settings-overlay"
            style={{ display: isSettingsOpen ? 'flex' : 'none' }}
            onClick={closeSettings}
        >
            <div
                className="settings-card"
                role="dialog"
                aria-modal="true"
                aria-label="Settings"
                onClick={e => e.stopPropagation()}
            >
                {/* Header */}
                <div className="settings-header">
                    <div className="settings-header-text">
                        <h2 className="settings-title">Settings</h2>
                        <p className="settings-subtitle">{currentTabMeta.subtitle}</p>
                    </div>
                    <button
                        type="button"
                        className="settings-close-btn"
                        onClick={closeSettings}
                        title="Close Settings (Esc)"
                        aria-label="Close"
                    >
                        <X size={17} />
                    </button>
                </div>

                {/* Main Split: Left Navigation + Right Content */}
                <div className="settings-layout">
                    <nav className="settings-sidebar" aria-label="Settings categories">
                        {SETTINGS_TABS.map(tab => {
                            const Icon = tab.icon;
                            const isActive = activeTab === tab.id;
                            return (
                                <button
                                    key={tab.id}
                                    type="button"
                                    className={`settings-nav-item ${isActive ? 'active' : ''}`}
                                    onClick={() => setActiveTab(tab.id)}
                                    aria-current={isActive ? 'page' : undefined}
                                >
                                    <Icon size={16} />
                                    <span>{tab.label}</span>
                                    {tab.id === 'general' && hasGeneralChanges && (
                                        <span className="settings-nav-dot" title="Unsaved changes" />
                                    )}
                                </button>
                            );
                        })}
                    </nav>

                    <div className="settings-body">
                        {/* TAB 1: GENERAL */}
                        {activeTab === 'general' && (
                            <>
                                {/* App View */}
                                <div className="settings-section">
                                    <div className="settings-section-header">
                                        <span className="settings-section-title">App View</span>
                                    </div>
                                    <div className="settings-domain-grid">
                                        <button
                                            type="button"
                                            className={`settings-domain-card ${appMode === 'lite' ? 'selected' : ''}`}
                                            onClick={() => setAppMode('lite')}
                                        >
                                            <div className="settings-domain-top">
                                                <span className="settings-domain-title">
                                                    <Sparkles size={15} color="var(--brand-green)" />
                                                    Lite
                                                </span>
                                                {appMode === 'lite' && <CheckCircle2 size={15} color="var(--brand-green)" />}
                                            </div>
                                            <p className="settings-domain-desc">
                                                Simple view for daily counter work.
                                            </p>
                                        </button>

                                        <button
                                            type="button"
                                            className={`settings-domain-card ${appMode === 'pro' ? 'selected' : ''}`}
                                            onClick={() => setAppMode('pro')}
                                        >
                                            <div className="settings-domain-top">
                                                <span className="settings-domain-title">
                                                    <Layers size={15} color="var(--brand-teal, var(--brand-green))" />
                                                    Pro
                                                </span>
                                                {appMode === 'pro' && <CheckCircle2 size={15} color="var(--brand-teal, var(--brand-green))" />}
                                            </div>
                                            <p className="settings-domain-desc">
                                                Full analytics, charts, and advanced tools.
                                            </p>
                                        </button>
                                    </div>
                                </div>

                                {/* Appearance */}
                                <div className="settings-section">
                                    <div className="settings-section-header">
                                        <span className="settings-section-title">Theme</span>
                                    </div>
                                    <div className="settings-theme-grid">
                                        <button
                                            type="button"
                                            onClick={() => setTheme('light')}
                                            className={`settings-theme-btn ${theme === 'light' ? 'active theme-light' : ''}`}
                                        >
                                            <Sun size={16} />
                                            <span>Light</span>
                                        </button>
                                        <button
                                            type="button"
                                            onClick={() => setTheme('dark')}
                                            className={`settings-theme-btn ${theme === 'dark' ? 'active theme-dark' : ''}`}
                                        >
                                            <Moon size={16} />
                                            <span>Dark</span>
                                        </button>
                                    </div>
                                </div>

                                {/* Business Type */}
                                <div className="settings-section">
                                    <div className="settings-section-header">
                                        <span className="settings-section-title">Business Type</span>
                                    </div>
                                    <div className="settings-domain-grid">
                                        {(Object.keys(DOMAIN_METAS) as DomainType[]).map(key => {
                                            const meta = DOMAIN_METAS[key];
                                            const isSelected = activeDomain === key;
                                            return (
                                                <button
                                                    type="button"
                                                    key={key}
                                                    className={`settings-domain-card ${isSelected ? 'selected' : ''}`}
                                                    onClick={() => setActiveDomain(key)}
                                                >
                                                    <div className="settings-domain-top">
                                                        <span className="settings-domain-title">{meta.name}</span>
                                                        {isSelected && <CheckCircle2 size={15} color="var(--brand-green)" />}
                                                    </div>
                                                    <p className="settings-domain-desc">
                                                        {SHORT_DOMAIN_DESC[key] || meta.description}
                                                    </p>
                                                </button>
                                            );
                                        })}
                                    </div>
                                </div>

                                {/* Profile */}
                                <div className="settings-section">
                                    <div className="settings-section-header">
                                        <span className="settings-section-title">Profile</span>
                                    </div>
                                    <div className="settings-form-row">
                                        <div className="settings-form-group">
                                            <label className="settings-label">Your Name</label>
                                            <input
                                                type="text"
                                                className="settings-input"
                                                value={accountName}
                                                onChange={e => setAccountName(e.target.value)}
                                                placeholder="e.g. Fahad"
                                            />
                                        </div>
                                        <div className="settings-form-group">
                                            <label className="settings-label">Business Name</label>
                                            <input
                                                type="text"
                                                className="settings-input"
                                                value={organization}
                                                onChange={e => setOrganization(e.target.value)}
                                                placeholder="e.g. City Pharmacy"
                                            />
                                        </div>
                                    </div>
                                    <div className="settings-form-group">
                                        <label className="settings-label">Email</label>
                                        <input
                                            type="email"
                                            className="settings-input"
                                            value={email}
                                            onChange={e => setEmail(e.target.value)}
                                            placeholder="e.g. admin@konnect.ai"
                                        />
                                    </div>
                                </div>

                                {/* Reset Application */}
                                <div className="settings-section">
                                    <div className="settings-section-header">
                                        <span className="settings-section-title">Reset Application</span>
                                    </div>
                                    <div className="settings-reset-row">
                                        <div>
                                            <div className="settings-reset-title">Reset Application Data</div>
                                            <div className="settings-reset-desc">
                                                Permanently deletes all local documents, chat history, databases, settings, credentials, encryption keys, and cached data.
                                            </div>
                                        </div>
                                        <button
                                            type="button"
                                            onClick={() => {
                                                setResetError(null);
                                                setIsResetDialogOpen(true);
                                            }}
                                            className="settings-reset-btn"
                                        >
                                            <Trash2 size={13} /> Reset Application
                                        </button>
                                    </div>
                                </div>

                                {/* Advanced: Reset Setup */}
                                <AdvancedSection label="Advanced" badge="Reset">
                                    <div className="settings-reset-row">
                                        <div>
                                            <div className="settings-reset-title">Re-run First-Time Setup</div>
                                            <div className="settings-reset-desc">
                                                Clears saved profile preferences and reopens the setup wizard.
                                            </div>
                                        </div>
                                        <button
                                            type="button"
                                            onClick={handleResetOnboarding}
                                            className="settings-reset-btn"
                                        >
                                            <RotateCcw size={13} /> Reset Setup
                                        </button>
                                    </div>
                                </AdvancedSection>
                            </>
                        )}

                        {/* TAB 2: AI ASSISTANT */}
                        {activeTab === 'ai' && <ModelSettings />}

                        {/* TAB 3: VOICE */}
                        {activeTab === 'voice' && <SpeechSettings />}

                        {/* TAB 4: SECURITY */}
                        {activeTab === 'security' && <SecuritySettingsTab />}
                    </div>
                </div>

                {/* Footer */}
                <div className="settings-footer">
                    {activeTab === 'general' || hasGeneralChanges ? (
                        <>
                            <button type="button" className="settings-btn-cancel" onClick={closeSettings}>
                                Cancel
                            </button>
                            <button type="button" className="settings-btn-save" onClick={handleSave}>
                                {savedMsg ? (
                                    <>Saved <Check size={16} /></>
                                ) : (
                                    <>Save Changes <Check size={16} /></>
                                )}
                            </button>
                        </>
                    ) : (
                        <>
                            <span className="settings-footer-hint">Changes in this tab apply right away.</span>
                            <button type="button" className="settings-btn-save" onClick={closeSettings}>
                                Done
                            </button>
                        </>
                    )}
                </div>
            </div>

            {isResetDialogOpen && (
                <div
                    className="settings-overlay"
                    style={{ zIndex: 10050 }}
                    onClick={() => !isResettingApp && setIsResetDialogOpen(false)}
                >
                    <div
                        className="settings-card"
                        role="alertdialog"
                        aria-modal="true"
                        aria-labelledby="reset-app-dialog-title"
                        style={{ maxWidth: 460, height: 'auto', padding: '1.5rem' }}
                        onClick={e => e.stopPropagation()}
                    >
                        <div style={{ display: 'flex', alignItems: 'center', gap: '0.65rem', marginBottom: '0.75rem' }}>
                            <AlertTriangle size={20} color="#dc2626" />
                            <h3 id="reset-app-dialog-title" className="settings-title" style={{ margin: 0 }}>
                                Reset Application?
                            </h3>
                        </div>
                        <p className="settings-subtitle" style={{ marginBottom: '1rem', lineHeight: 1.5 }}>
                            All locally stored application data will be permanently deleted, including uploaded documents, chat history, local databases, saved settings, credentials, encryption keys, and cached data. The application will return to its initial setup state.
                        </p>
                        {resetError && (
                            <p style={{ color: '#dc2626', fontSize: 'var(--text-size-label)', marginBottom: '0.75rem' }}>
                                {resetError}
                            </p>
                        )}
                        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: '0.6rem' }}>
                            <button
                                type="button"
                                className="settings-btn-cancel"
                                disabled={isResettingApp}
                                onClick={() => setIsResetDialogOpen(false)}
                            >
                                Cancel
                            </button>
                            <button
                                type="button"
                                className="settings-reset-btn"
                                disabled={isResettingApp}
                                onClick={handleConfirmResetApplication}
                            >
                                <Trash2 size={13} />
                                {isResettingApp ? 'Resetting…' : 'Confirm Reset'}
                            </button>
                        </div>
                    </div>
                </div>
            )}
        </div>
    );
}
