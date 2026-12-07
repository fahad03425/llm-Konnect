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
    CheckCircle2,
} from 'lucide-react';
import { useAuth } from '../../context/AuthContext';
import {
    validatePasswordInput,
    generateRecoveryKey,
} from '../../utils/crypto';
import { AdvancedSection } from '../settings/AdvancedSection';
import './AuthStyles.css';

export const SecuritySettingsTab: React.FC = () => {
    const {
        idleTimeoutMinutes,
        setIdleTimeoutMinutes,
        lockApp,
        signOut,
        changeMasterPassword,
        replaceRecoveryKey,
    } = useAuth();

    // Change Password state
    const [isChangingPassword, setIsChangingPassword] = useState(false);
    const [currPassword, setCurrPassword] = useState('');
    const [newPassword, setNewPassword] = useState('');
    const [confirmNewPassword, setConfirmNewPassword] = useState('');
    const [showCurrPassword, setShowCurrPassword] = useState(false);
    const [showNewPassword, setShowNewPassword] = useState(false);
    const [pwdSuccess, setPwdSuccess] = useState(false);
    const [pwdError, setPwdError] = useState<string | null>(null);
    const [isPwdSubmitting, setIsPwdSubmitting] = useState(false);

    // Replace Recovery Key state
    const [isRotatingKey, setIsRotatingKey] = useState(false);
    const [rotateStep, setRotateStep] = useState<1 | 2>(1);
    const [rotateCurrPassword, setRotateCurrPassword] = useState('');
    const [newIssuedKey, setNewIssuedKey] = useState('');
    const [isKeyCopied, setIsKeyCopied] = useState(false);
    const [hasSavedRotatedKey, setHasSavedRotatedKey] = useState(false);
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
            setPwdError(
                err?.message === 'INVALID_CREDENTIALS'
                    ? 'Current password is incorrect.'
                    : 'Failed to update password.'
            );
        } finally {
            setIsPwdSubmitting(false);
        }
    };

    const handleStartRotateKey = () => {
        const key = generateRecoveryKey();
        setNewIssuedKey(key);
        setIsKeyCopied(false);
        setHasSavedRotatedKey(false);
        setRotateStep(1);
        setIsRotatingKey(true);
        setRotateError(null);
        setRotateSuccess(false);
    };

    const handleFinalizeKeyRotation = async () => {
        if (!rotateCurrPassword || !hasSavedRotatedKey || isRotateSubmitting) return;

        setIsRotateSubmitting(true);
        setRotateError(null);
        try {
            await replaceRecoveryKey(rotateCurrPassword, newIssuedKey);
            setRotateSuccess(true);
            setTimeout(() => {
                setRotateSuccess(false);
                setIsRotatingKey(false);
                setRotateCurrPassword('');
                setHasSavedRotatedKey(false);
            }, 1800);
        } catch (err: any) {
            setRotateError(
                err?.message?.startsWith('THROTTLED:')
                    ? `Too many failed attempts. Try again in ${err.message.split(':')[1]} seconds.`
                    : err?.message === 'INVALID_CREDENTIALS'
                        ? 'Current password is incorrect.'
                        : 'Failed to replace recovery key.'
            );
        } finally {
            setIsRotateSubmitting(false);
        }
    };

    return (
        <div style={{ display: 'flex', flexDirection: 'column', gap: '1.25rem' }}>
            {/* Auto-Lock */}
            <div className="settings-section">
                <div className="settings-section-header">
                    <span className="settings-section-title">
                        <Clock size={15} /> Auto-Lock Timer
                    </span>
                </div>
                <p className="settings-section-desc">
                    Automatically lock the app when you step away.
                </p>
                <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(72px, 1fr))', gap: '0.45rem' }}>
                    {[5, 10, 15, 30, 60, 0].map(mins => (
                        <button
                            key={mins}
                            type="button"
                            className={`settings-theme-btn ${idleTimeoutMinutes === mins ? 'active theme-dark' : ''}`}
                            onClick={() => setIdleTimeoutMinutes(mins)}
                            style={{ padding: '0.5rem 0.25rem', fontSize: 'var(--text-size-label)' }}
                        >
                            {mins === 0 ? 'Never' : `${mins} min`}
                        </button>
                    ))}
                </div>
                {idleTimeoutMinutes === 0 && (
                    <div className="auth-callout auth-callout-warning" style={{ marginTop: '0.35rem' }}>
                        <AlertTriangle size={15} style={{ flexShrink: 0 }} />
                        <span style={{ fontSize: 'var(--text-size-label)' }}>
                            Auto-lock is off. Anyone at this computer can view your workspace.
                        </span>
                    </div>
                )}
            </div>

            {/* Quick Session Actions */}
            <div className="settings-section">
                <div className="settings-section-header">
                    <span className="settings-section-title">
                        <Shield size={15} /> Session
                    </span>
                </div>
                <div style={{ display: 'flex', gap: '0.65rem', flexWrap: 'wrap' }}>
                    <button
                        type="button"
                        className="settings-model-action"
                        onClick={lockApp}
                        style={{ flex: 1, justifyContent: 'center', minWidth: 150 }}
                    >
                        <Lock size={14} />
                        <span>Lock Now (Ctrl+L)</span>
                    </button>
                    <button
                        type="button"
                        className="settings-model-action"
                        onClick={() => {
                            if (window.confirm('Sign out of your session?')) signOut();
                        }}
                        style={{ flex: 1, justifyContent: 'center', minWidth: 150 }}
                    >
                        <LogOut size={14} />
                        <span>Sign Out</span>
                    </button>
                </div>
            </div>

            {/* Password */}
            <div className="settings-section">
                <div className="settings-section-header">
                    <span className="settings-section-title">
                        <Lock size={15} /> Password
                    </span>
                </div>
                <div>
                    <button
                        type="button"
                        className="settings-model-action"
                        onClick={() => {
                            setIsChangingPassword(p => !p);
                            setIsRotatingKey(false);
                        }}
                    >
                        <Lock size={14} />
                        <span>{isChangingPassword ? 'Cancel' : 'Change Password'}</span>
                    </button>
                </div>

                {isChangingPassword && (
                    <div className="settings-security-form">
                        <h4>Change Master Password</h4>

                        <div className="settings-form-group">
                            <label className="settings-label">Current Password</label>
                            <div className="auth-input-wrapper">
                                <input
                                    type={showCurrPassword ? 'text' : 'password'}
                                    className="settings-input"
                                    placeholder="Enter current password"
                                    value={currPassword}
                                    onChange={e => setCurrPassword(e.target.value)}
                                />
                                <button type="button" className="auth-toggle-btn" onClick={() => setShowCurrPassword(p => !p)}>
                                    {showCurrPassword ? <EyeOff size={15} /> : <Eye size={15} />}
                                </button>
                            </div>
                        </div>

                        <div className="settings-form-group">
                            <label className="settings-label">New Password (min. 8 characters)</label>
                            <div className="auth-input-wrapper">
                                <input
                                    type={showNewPassword ? 'text' : 'password'}
                                    className="settings-input"
                                    placeholder="Enter new strong passphrase"
                                    value={newPassword}
                                    onChange={e => setNewPassword(e.target.value)}
                                />
                                <button type="button" className="auth-toggle-btn" onClick={() => setShowNewPassword(p => !p)}>
                                    {showNewPassword ? <EyeOff size={15} /> : <Eye size={15} />}
                                </button>
                            </div>
                        </div>

                        <div className="settings-form-group">
                            <label className="settings-label">Confirm New Password</label>
                            <input
                                type="password"
                                className="settings-input"
                                placeholder="Re-enter new password"
                                value={confirmNewPassword}
                                onChange={e => setConfirmNewPassword(e.target.value)}
                            />
                        </div>

                        <div className="auth-checklist">
                            <div className={`auth-check-item ${passwordValidation.hasMinLength ? 'passed' : ''}`}>
                                {passwordValidation.hasMinLength ? <Check size={14} /> : <span style={{ width: 14 }}>•</span>}
                                <span>Minimum 8 characters long</span>
                            </div>
                            <div className={`auth-check-item ${passwordValidation.hasUppercase ? 'passed' : ''}`}>
                                {passwordValidation.hasUppercase ? <Check size={14} /> : <span style={{ width: 14 }}>•</span>}
                                <span>At least 1 uppercase letter (A–Z)</span>
                            </div>
                            <div className={`auth-check-item ${passwordValidation.hasLowercase ? 'passed' : ''}`}>
                                {passwordValidation.hasLowercase ? <Check size={14} /> : <span style={{ width: 14 }}>•</span>}
                                <span>At least 1 lowercase letter (a–z)</span>
                            </div>
                            <div className={`auth-check-item ${passwordValidation.hasNumber ? 'passed' : ''}`}>
                                {passwordValidation.hasNumber ? <Check size={14} /> : <span style={{ width: 14 }}>•</span>}
                                <span>At least 1 number (0–9)</span>
                            </div>
                            <div className={`auth-check-item ${passwordValidation.hasSpecialChar ? 'passed' : ''}`}>
                                {passwordValidation.hasSpecialChar ? <Check size={14} /> : <span style={{ width: 14 }}>•</span>}
                                <span>At least 1 special character (!@#$%^&amp;*)</span>
                            </div>
                            <div className={`auth-check-item ${passwordValidation.passwordsMatch && confirmNewPassword.length > 0 ? 'passed' : ''}`}>
                                {passwordValidation.passwordsMatch && confirmNewPassword.length > 0 ? <Check size={14} /> : <span style={{ width: 14 }}>•</span>}
                                <span>Passwords match exactly</span>
                            </div>
                        </div>

                        {pwdError && (
                            <div className="auth-callout auth-callout-error">
                                <AlertTriangle size={15} style={{ flexShrink: 0 }} />
                                <span>{pwdError}</span>
                            </div>
                        )}

                        {pwdSuccess && (
                            <div className="auth-callout auth-callout-info">
                                <CheckCircle2 size={15} style={{ flexShrink: 0 }} color="#10b981" />
                                <span>Password updated successfully.</span>
                            </div>
                        )}

                        <div>
                            <button
                                type="button"
                                className="settings-btn-save"
                                disabled={!passwordValidation.isValid || !currPassword || isPwdSubmitting}
                                onClick={handleChangePasswordSubmit}
                            >
                                {isPwdSubmitting ? 'Updating…' : 'Update Password'}
                            </button>
                        </div>
                    </div>
                )}
            </div>

            {/* Advanced: Recovery Key */}
            <AdvancedSection label="Advanced security" badge="Backup recovery key">
                <p className="settings-model-note">
                    Generate a new backup recovery key if your old one was lost or shared.
                </p>
                <div>
                    <button
                        type="button"
                        className="settings-model-action"
                        onClick={() => {
                            if (isRotatingKey) setIsRotatingKey(false);
                            else handleStartRotateKey();
                            setIsChangingPassword(false);
                        }}
                    >
                        <KeyRound size={14} />
                        <span>{isRotatingKey ? 'Cancel' : 'Replace Recovery Key'}</span>
                    </button>
                </div>

                {isRotatingKey && (
                    <div className="settings-security-form">
                        <h4>Replace Recovery Key</h4>

                        {rotateStep === 1 && (
                            <>
                                <p className="settings-model-note">
                                    Save this new recovery key somewhere safe before continuing.
                                </p>
                                <div className="auth-key-display" style={{ fontSize: 'var(--text-size-body)' }}>
                                    {newIssuedKey}
                                </div>
                                <div className="auth-key-actions">
                                    <button
                                        type="button"
                                        className="settings-model-action"
                                        onClick={() => {
                                            navigator.clipboard.writeText(newIssuedKey);
                                            setIsKeyCopied(true);
                                            setHasSavedRotatedKey(true);
                                            setTimeout(() => setIsKeyCopied(false), 2000);
                                        }}
                                    >
                                        {isKeyCopied ? <Check size={14} color="#10b981" /> : <Copy size={14} />}
                                        <span>{isKeyCopied ? 'Copied!' : 'Copy Key'}</span>
                                    </button>
                                    <button
                                        type="button"
                                        className="settings-model-action"
                                        onClick={() => {
                                            const blob = new Blob([newIssuedKey], { type: 'text/plain' });
                                            const url = URL.createObjectURL(blob);
                                            const a = document.createElement('a');
                                            a.href = url;
                                            a.download = `llm-konnect-recovery-key-${Date.now()}.txt`;
                                            a.click();
                                            URL.revokeObjectURL(url);
                                            setHasSavedRotatedKey(true);
                                        }}
                                    >
                                        <Download size={14} />
                                        <span>Download .txt</span>
                                    </button>
                                </div>
                                {!hasSavedRotatedKey && (
                                    <p className="settings-model-note">
                                        Copy or download your new recovery key above before continuing.
                                    </p>
                                )}
                                <div>
                                    <button
                                        type="button"
                                        className="settings-btn-save"
                                        disabled={!hasSavedRotatedKey}
                                        onClick={() => setRotateStep(2)}
                                    >
                                        Continue
                                    </button>
                                </div>
                            </>
                        )}

                        {rotateStep === 2 && (
                            <>
                                <div className="settings-form-group">
                                    <label className="settings-label">Current Password</label>
                                    <input
                                        type="password"
                                        className="settings-input"
                                        placeholder="Enter current password"
                                        value={rotateCurrPassword}
                                        onChange={e => setRotateCurrPassword(e.target.value)}
                                        autoFocus
                                    />
                                </div>

                                {rotateError && (
                                    <div className="auth-callout auth-callout-error">
                                        <AlertTriangle size={15} style={{ flexShrink: 0 }} />
                                        <span>{rotateError}</span>
                                    </div>
                                )}

                                {rotateSuccess && (
                                    <div className="auth-callout auth-callout-info">
                                        <CheckCircle2 size={15} style={{ flexShrink: 0 }} color="#10b981" />
                                        <span>Recovery key replaced.</span>
                                    </div>
                                )}

                                <div style={{ display: 'flex', gap: '0.6rem' }}>
                                    <button
                                        type="button"
                                        className="settings-btn-cancel"
                                        onClick={() => setRotateStep(1)}
                                    >
                                        Back
                                    </button>
                                    <button
                                        type="button"
                                        className="settings-btn-save"
                                        disabled={!rotateCurrPassword || isRotateSubmitting}
                                        onClick={handleFinalizeKeyRotation}
                                    >
                                        {isRotateSubmitting ? 'Saving…' : 'Confirm Replacement'}
                                    </button>
                                </div>
                            </>
                        )}
                    </div>
                )}
            </AdvancedSection>
        </div>
    );
};
