import React, { useState, useMemo } from 'react';
import {
    Lock,
    KeyRound,
    Clock,
    Shield,
    Check,
    AlertTriangle,
    Eye,
    EyeOff,
    Copy,
    Download,
    LogOut,
    CheckCircle2
} from 'lucide-react';
import { useAuth } from '../../context/AuthContext';
import {
    validatePasswordInput,
    generateRecoveryKey,
    normalizeRecoveryKey
} from '../../utils/crypto';
import './AuthStyles.css';

export const SecuritySettingsTab: React.FC = () => {
    const {
        idleTimeoutMinutes,
        setIdleTimeoutMinutes,
        lockApp,
        signOut,
        changeMasterPassword,
        replaceRecoveryKey
    } = useAuth();

    // Section 1: Change Password Modal / State
    const [isChangingPassword, setIsChangingPassword] = useState(false);
    const [currPassword, setCurrPassword] = useState('');
    const [newPassword, setNewPassword] = useState('');
    const [confirmNewPassword, setConfirmNewPassword] = useState('');
    const [showCurrPassword, setShowCurrPassword] = useState(false);
    const [showNewPassword, setShowNewPassword] = useState(false);
    const [pwdSuccess, setPwdSuccess] = useState(false);
    const [pwdError, setPwdError] = useState<string | null>(null);
    const [isPwdSubmitting, setIsPwdSubmitting] = useState(false);

    // Section 2: Rotate Recovery Key Modal / State
    const [isRotatingKey, setIsRotatingKey] = useState(false);
    const [rotateStep, setRotateStep] = useState<1 | 2>(1);
    const [rotateCurrPassword, setRotateCurrPassword] = useState('');
    const [newIssuedKey, setNewIssuedKey] = useState('');
    const [isKeyCopied, setIsKeyCopied] = useState(false);
    const [hasConfirmedKeySaved, setHasConfirmedKeySaved] = useState(false);
    const [inputSeg, setInputSeg] = useState('');
    const [rotateSuccess, setRotateSuccess] = useState(false);
    const [rotateError, setRotateError] = useState<string | null>(null);
    const [isRotateSubmitting, setIsRotateSubmitting] = useState(false);

    const passwordValidation = useMemo(() => {
        return validatePasswordInput(newPassword, confirmNewPassword);
    }, [newPassword, confirmNewPassword]);

    const handleChangePasswordSubmit = async () => {
        if (!passwordValidation.isValid || !currPassword) return;
        setIsPwdSubmitting(true);
        setPwdError(null);
        try {
            await changeMasterPassword(currPassword, newPassword);
            setPwdSuccess(true);
            setCurrPassword('');
            setNewPassword('');
            setConfirmNewPassword('');
            setTimeout(() => {
                setPwdSuccess(false);
                setIsChangingPassword(false);
            }, 1800);
        } catch (err: any) {
            setPwdError(err?.message === 'INVALID_CREDENTIALS'
                ? 'Current password is incorrect.'
                : 'Failed to update master password.');
        } finally {
            setIsPwdSubmitting(false);
        }
    };

    const handleStartRotateKey = () => {
        const key = generateRecoveryKey();
        setNewIssuedKey(key);
        setRotateStep(1);
        setIsRotatingKey(true);
        setRotateError(null);
        setRotateSuccess(false);
    };

    const handleFinalizeKeyRotation = async () => {
        const seg4 = normalizeRecoveryKey(newIssuedKey.split('-')[3]); // segment 4
        if (normalizeRecoveryKey(inputSeg) !== seg4) {
            setRotateError('Segment #4 does not match. Please verify.');
            return;
        }

        setIsRotateSubmitting(true);
        setRotateError(null);
        try {
            await replaceRecoveryKey(rotateCurrPassword, newIssuedKey);
            setRotateSuccess(true);
            setTimeout(() => {
                setRotateSuccess(false);
                setIsRotatingKey(false);
                setRotateCurrPassword('');
                setInputSeg('');
            }, 1800);
        } catch (err: any) {
            setRotateError(err?.message === 'INVALID_CREDENTIALS'
                ? 'Current password is incorrect.'
                : 'Failed to replace recovery key.');
        } finally {
            setIsRotateSubmitting(false);
        }
    };

    return (
        <div style={{ display: 'flex', flexDirection: 'column', gap: '1.5rem', marginTop: '1rem' }}>
            {/* Inactivity Auto-Lock Settings */}
            <div className="settings-section">
                <div className="settings-section-header">
                    <span className="settings-section-title" style={{ display: 'flex', alignItems: 'center', gap: '0.45rem' }}>
                        <Clock size={16} /> Auto-Lock On Inactivity
                    </span>
                </div>
                <p style={{ fontSize: '0.84rem', color: '#94a3b8', margin: '0 0 0.85rem 0' }}>
                    Automatically hides and suspends workspace access when no physical interaction is detected.
                </p>
                <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(80px, 1fr))', gap: '0.5rem' }}>
                    {[5, 10, 15, 30, 60, 0].map(mins => (
                        <button
                            key={mins}
                            type="button"
                            className={`settings-theme-btn ${idleTimeoutMinutes === mins ? 'active theme-dark' : ''}`}
                            onClick={() => setIdleTimeoutMinutes(mins)}
                            style={{ padding: '0.55rem 0.25rem', fontSize: '0.82rem', textAlign: 'center' }}
                        >
                            {mins === 0 ? 'Never' : `${mins} min`}
                        </button>
                    ))}
                </div>
                {idleTimeoutMinutes === 0 && (
                    <div className="auth-callout auth-callout-warning" style={{ marginTop: '0.75rem' }}>
                        <AlertTriangle size={16} style={{ flexShrink: 0 }} />
                        <span style={{ fontSize: '0.8rem' }}>Warning: Disabling auto-lock leaves your workspace visible if your computer is unattended.</span>
                    </div>
                )}
            </div>

            {/* Quick Actions (Manual Lock / Sign Out) */}
            <div className="settings-section">
                <div className="settings-section-header">
                    <span className="settings-section-title" style={{ display: 'flex', alignItems: 'center', gap: '0.45rem' }}>
                        <Shield size={16} /> Session Access Controls
                    </span>
                </div>
                <div style={{ display: 'flex', gap: '0.75rem', flexWrap: 'wrap' }}>
                    <button
                        type="button"
                        className="auth-action-btn-sm"
                        onClick={lockApp}
                        style={{ flex: 1, minWidth: 160 }}
                    >
                        <Lock size={15} />
                        <span>Lock App Now (Ctrl+L)</span>
                    </button>
                    <button
                        type="button"
                        className="auth-action-btn-sm"
                        onClick={() => {
                            if (window.confirm('Sign out of your local session?')) signOut();
                        }}
                        style={{ flex: 1, minWidth: 160 }}
                    >
                        <LogOut size={15} />
                        <span>Sign Out Across Windows</span>
                    </button>
                </div>
            </div>

            {/* Credential Management */}
            <div className="settings-section">
                <div className="settings-section-header">
                    <span className="settings-section-title" style={{ display: 'flex', alignItems: 'center', gap: '0.45rem' }}>
                        <KeyRound size={16} /> Credential &amp; Key Maintenance
                    </span>
                </div>

                <div style={{ display: 'flex', gap: '0.75rem', flexWrap: 'wrap', marginBottom: '1rem' }}>
                    <button
                        type="button"
                        className="auth-action-btn-sm"
                        onClick={() => {
                            setIsChangingPassword(p => !p);
                            setIsRotatingKey(false);
                        }}
                    >
                        <Lock size={15} />
                        <span>{isChangingPassword ? 'Cancel Change Password' : 'Change Master Password'}</span>
                    </button>

                    <button
                        type="button"
                        className="auth-action-btn-sm"
                        onClick={() => {
                            if (isRotatingKey) setIsRotatingKey(false);
                            else handleStartRotateKey();
                            setIsChangingPassword(false);
                        }}
                    >
                        <KeyRound size={15} />
                        <span>{isRotatingKey ? 'Cancel Key Replacement' : 'Replace Recovery Key'}</span>
                    </button>
                </div>

                {/* Sub-form: Change Password */}
                {isChangingPassword && (
                    <div style={{ background: '#0d131f', padding: '1.25rem', borderRadius: 12, border: '1px solid #334155', display: 'flex', flexDirection: 'column', gap: '1rem' }}>
                        <h4 style={{ margin: 0, fontSize: '0.95rem', color: '#f8fafc' }}>Change Master Password</h4>

                        <div className="auth-form-group">
                            <label className="auth-label">Current Password</label>
                            <div className="auth-input-wrapper">
                                <input
                                    type={showCurrPassword ? 'text' : 'password'}
                                    className="auth-input"
                                    placeholder="Enter current password..."
                                    value={currPassword}
                                    onChange={e => setCurrPassword(e.target.value)}
                                />
                                <button type="button" className="auth-toggle-btn" onClick={() => setShowCurrPassword(p => !p)}>
                                    {showCurrPassword ? <EyeOff size={16} /> : <Eye size={16} />}
                                </button>
                            </div>
                        </div>

                        <div className="auth-form-group">
                            <label className="auth-label">New Password (Min. 15 characters)</label>
                            <div className="auth-input-wrapper">
                                <input
                                    type={showNewPassword ? 'text' : 'password'}
                                    className="auth-input"
                                    placeholder="Enter new strong passphrase..."
                                    value={newPassword}
                                    onChange={e => setNewPassword(e.target.value)}
                                />
                                <button type="button" className="auth-toggle-btn" onClick={() => setShowNewPassword(p => !p)}>
                                    {showNewPassword ? <EyeOff size={16} /> : <Eye size={16} />}
                                </button>
                            </div>
                        </div>

                        <div className="auth-form-group">
                            <label className="auth-label">Confirm New Password</label>
                            <input
                                type="password"
                                className="auth-input"
                                placeholder="Re-enter new password..."
                                value={confirmNewPassword}
                                onChange={e => setConfirmNewPassword(e.target.value)}
                            />
                        </div>

                        {pwdError && (
                            <div className="auth-callout auth-callout-error">
                                <AlertTriangle size={16} style={{ flexShrink: 0 }} />
                                <span>{pwdError}</span>
                            </div>
                        )}

                        {pwdSuccess && (
                            <div className="auth-callout auth-callout-info">
                                <CheckCircle2 size={16} style={{ flexShrink: 0 }} color="#10b981" />
                                <span>Master password successfully updated! Session rotated.</span>
                            </div>
                        )}

                        <button
                            type="button"
                            className="auth-submit-btn"
                            disabled={!passwordValidation.isValid || !currPassword || isPwdSubmitting}
                            onClick={handleChangePasswordSubmit}
                        >
                            {isPwdSubmitting ? 'Updating Vault...' : 'Commit New Password'}
                        </button>
                    </div>
                )}

                {/* Sub-form: Replace Recovery Key */}
                {isRotatingKey && (
                    <div style={{ background: '#0d131f', padding: '1.25rem', borderRadius: 12, border: '1px solid #334155', display: 'flex', flexDirection: 'column', gap: '1rem' }}>
                        <h4 style={{ margin: 0, fontSize: '0.95rem', color: '#f8fafc' }}>Replace 128-bit Recovery Key</h4>

                        {rotateStep === 1 && (
                            <>
                                <p style={{ fontSize: '0.84rem', color: '#94a3b8', margin: 0 }}>
                                    A newly generated 128-bit recovery key has been prepared below. Save it before confirming.
                                </p>
                                <div className="auth-key-display" style={{ fontSize: '0.95rem' }}>
                                    {newIssuedKey}
                                </div>
                                <div className="auth-key-actions">
                                    <button
                                        type="button"
                                        className="auth-action-btn-sm"
                                        onClick={() => {
                                            navigator.clipboard.writeText(newIssuedKey);
                                            setIsKeyCopied(true);
                                            setTimeout(() => setIsKeyCopied(false), 2000);
                                        }}
                                    >
                                        {isKeyCopied ? <Check size={15} color="#10b981" /> : <Copy size={15} />}
                                        <span>{isKeyCopied ? 'Copied!' : 'Copy Key'}</span>
                                    </button>
                                    <button
                                        type="button"
                                        className="auth-action-btn-sm"
                                        onClick={() => {
                                            const blob = new Blob([newIssuedKey], { type: 'text/plain' });
                                            const url = URL.createObjectURL(blob);
                                            const a = document.createElement('a');
                                            a.href = url;
                                            a.download = `llm-konnect-recovery-key-${Date.now()}.txt`;
                                            a.click();
                                            URL.revokeObjectURL(url);
                                        }}
                                    >
                                        <Download size={15} />
                                        <span>Download .txt</span>
                                    </button>
                                </div>
                                <label className="auth-checkbox-row">
                                    <input
                                        type="checkbox"
                                        checked={hasConfirmedKeySaved}
                                        onChange={e => setHasConfirmedKeySaved(e.target.checked)}
                                    />
                                    <span>I have saved this replacement key outside of this device.</span>
                                </label>
                                <button
                                    type="button"
                                    className="auth-submit-btn"
                                    disabled={!hasConfirmedKeySaved}
                                    onClick={() => setRotateStep(2)}
                                >
                                    Proceed to Authentication
                                </button>
                            </>
                        )}

                        {rotateStep === 2 && (
                            <>
                                <div className="auth-form-group">
                                    <label className="auth-label">Enter Current Password to Authorize</label>
                                    <input
                                        type="password"
                                        className="auth-input"
                                        placeholder="Current password..."
                                        value={rotateCurrPassword}
                                        onChange={e => setRotateCurrPassword(e.target.value)}
                                        autoFocus
                                    />
                                </div>

                                <div className="auth-form-group">
                                    <label className="auth-label">Verify Segment #4 from New Key</label>
                                    <input
                                        type="text"
                                        className="auth-input"
                                        placeholder="4 chars"
                                        maxLength={4}
                                        style={{ fontFamily: 'Roboto Mono', textTransform: 'uppercase', textAlign: 'center' }}
                                        value={inputSeg}
                                        onChange={e => setInputSeg(e.target.value.toUpperCase())}
                                    />
                                </div>

                                {rotateError && (
                                    <div className="auth-callout auth-callout-error">
                                        <AlertTriangle size={16} style={{ flexShrink: 0 }} />
                                        <span>{rotateError}</span>
                                    </div>
                                )}

                                {rotateSuccess && (
                                    <div className="auth-callout auth-callout-info">
                                        <CheckCircle2 size={16} style={{ flexShrink: 0 }} color="#10b981" />
                                        <span>Recovery key successfully replaced and old key revoked.</span>
                                    </div>
                                )}

                                <div style={{ display: 'flex', gap: '0.75rem' }}>
                                    <button
                                        type="button"
                                        className="auth-secondary-btn"
                                        onClick={() => setRotateStep(1)}
                                    >
                                        Back
                                    </button>
                                    <button
                                        type="button"
                                        className="auth-submit-btn"
                                        style={{ flex: 1 }}
                                        disabled={!rotateCurrPassword || inputSeg.length < 4 || isRotateSubmitting}
                                        onClick={handleFinalizeKeyRotation}
                                    >
                                        {isRotateSubmitting ? 'Rotating Key in Vault...' : 'Commit Replacement Key'}
                                    </button>
                                </div>
                            </>
                        )}
                    </div>
                )}
            </div>
        </div>
    );
};

