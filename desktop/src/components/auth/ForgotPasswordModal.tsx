import React, { useState, useMemo } from 'react';
import {
    KeyRound,
    ArrowLeft,
    ArrowRight,
    Eye,
    EyeOff,
    Check,
    CheckCircle2,
    Copy,
    Download,
    AlertTriangle,
    Clock,
    ShieldCheck
} from 'lucide-react';
import { useAuth } from '../../context/AuthContext';
import {
    validateRecoveryKeyFormat,
    validatePasswordInput
} from '../../utils/crypto';
import './AuthStyles.css';

export const ForgotPasswordModal: React.FC = () => {
    const {
        closeRecovery,
        resetWithRecoveryKey,
        completeRecoveryReset,
        rateLimitCountdown
    } = useAuth();

    // Step 1: Enter existing recovery key + new password (verifies & atomically rotates)
    // Step 2: Password changed successfully — show newly generated key (must copy/download to proceed)
    const [step, setStep] = useState<1 | 2>(1);

    const [recoveryKeyInput, setRecoveryKeyInput] = useState('');
    const [newPassword, setNewPassword] = useState('');
    const [confirmNewPassword, setConfirmNewPassword] = useState('');
    const [showPassword, setShowPassword] = useState(false);
    const [showConfirmPassword, setShowConfirmPassword] = useState(false);

    // Newly generated replacement key (issued only after vault key verification succeeds)
    const [replacementKey, setReplacementKey] = useState('');
    const [isCopied, setIsCopied] = useState(false);
    const [hasSavedNewKey, setHasSavedNewKey] = useState(false);

    const [isSubmitting, setIsSubmitting] = useState(false);
    const [errorMessage, setErrorMessage] = useState<string | null>(null);

    const isKeyFormatValid = useMemo(() => {
        return validateRecoveryKeyFormat(recoveryKeyInput);
    }, [recoveryKeyInput]);

    const passwordValidation = useMemo(() => {
        return validatePasswordInput(newPassword, confirmNewPassword);
    }, [newPassword, confirmNewPassword]);

    const isThrottled = rateLimitCountdown > 0;
    const canSubmitReset = isKeyFormatValid && passwordValidation.isValid && !isSubmitting && !isThrottled;

    const handleResetPassword = async (e?: React.FormEvent) => {
        if (e) e.preventDefault();
        if (!canSubmitReset) return;

        setIsSubmitting(true);
        setErrorMessage(null);

        try {
            const newlyIssuedKey = await resetWithRecoveryKey(recoveryKeyInput, newPassword);
            setReplacementKey(newlyIssuedKey);
            setIsCopied(false);
            setHasSavedNewKey(false);
            // Clear sensitive inputs from state
            setRecoveryKeyInput('');
            setNewPassword('');
            setConfirmNewPassword('');
            setStep(2);
        } catch (err: any) {
            if (err?.message?.startsWith('THROTTLED:')) {
                // Handled by rateLimitCountdown alert
            } else if (err?.message === 'INVALID_RECOVERY_KEY') {
                setErrorMessage('The recovery key you provided is incorrect or does not match this vault.');
            } else if (err?.message === 'NO_VAULT_FOUND') {
                setErrorMessage('No encrypted vault was found on this installation.');
            } else {
                setErrorMessage(err?.message || 'Failed to reset password. Please try again.');
            }
        } finally {
            setIsSubmitting(false);
        }
    };

    const handleCopyKey = async () => {
        try {
            await navigator.clipboard.writeText(replacementKey);
        } catch {
            const ta = document.createElement('textarea');
            ta.value = replacementKey;
            ta.style.position = 'fixed';
            ta.style.opacity = '0';
            document.body.appendChild(ta);
            ta.select();
            document.execCommand('copy');
            document.body.removeChild(ta);
        }
        setIsCopied(true);
        setHasSavedNewKey(true);
        setTimeout(() => setIsCopied(false), 3000);
    };

    const handleDownloadKey = () => {
        const content = `LLM KONNECT — NEW OFFLINE RECOVERY KEY\n` +
            `======================================\n\n` +
            `Account: Local Administrator\n` +
            `Issued: ${new Date().toISOString()}\n\n` +
            `NEW RECOVERY KEY:\n${replacementKey}\n\n` +
            `NOTICE: Your previous recovery key is now permanently invalidated.\n` +
            `Store this file securely on an external drive or password manager.\n`;

        const blob = new Blob([content], { type: 'text/plain;charset=utf-8' });
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = `llm-konnect-new-recovery-key-${Date.now()}.txt`;
        a.click();
        URL.revokeObjectURL(url);
        setHasSavedNewKey(true);
    };

    const handleContinueToSignIn = () => {
        if (!hasSavedNewKey) return;
        setReplacementKey('');
        completeRecoveryReset();
    };

    return (
        <div className="auth-fullscreen-container">
            <div className={`auth-card ${step === 2 ? 'auth-card-wide' : ''}`}>
                {/* Header */}
                <div className="auth-header">
                    <div className={`auth-badge ${step === 1 ? 'warning' : ''}`}>
                        {step === 1 ? <KeyRound size={13} /> : <CheckCircle2 size={13} />}
                        {step === 1 ? 'OFFLINE PASSWORD RESET • STEP 1 OF 2' : 'PASSWORD UPDATED • STEP 2 OF 2'}
                    </div>
                    <h2 className="auth-title">
                        {step === 1 && 'Reset Master Password'}
                        {step === 2 && 'Password Changed Successfully'}
                    </h2>
                    <p className="auth-subtitle">
                        {step === 1 && 'Enter your saved recovery key and choose a new master password.'}
                        {step === 2 && 'Your password has been updated and a new recovery key has been issued. Copy or save this new key before continuing.'}
                    </p>
                </div>

                {/* Step 1: Enter Recovery Key + New Password */}
                {step === 1 && (
                    <form className="auth-body" onSubmit={handleResetPassword}>
                        <div className="auth-form-group">
                            <label className="auth-label">Recovery Key</label>
                            <input
                                type="text"
                                className="auth-input"
                                placeholder="e.g. H7K9-W2M4-P8Q1-Z5V3-X8R2-C4T6-N9B1-Y3D7"
                                value={recoveryKeyInput}
                                onChange={e => setRecoveryKeyInput(e.target.value.toUpperCase())}
                                style={{ fontFamily: 'Roboto Mono', letterSpacing: '0.04em' }}
                                disabled={isSubmitting || isThrottled}
                                autoFocus
                            />
                            <span style={{ fontSize: 'var(--text-size-label)', color: '#94a3b8' }}>
                                8 groups of 4 characters (hyphens and spaces are handled automatically).
                            </span>
                        </div>

                        <div className="auth-form-group">
                            <label className="auth-label">New Master Password</label>
                            <div className="auth-input-wrapper">
                                <input
                                    type={showPassword ? 'text' : 'password'}
                                    className="auth-input"
                                    placeholder="Enter at least 8 characters..."
                                    value={newPassword}
                                    onChange={e => setNewPassword(e.target.value)}
                                    disabled={isSubmitting || isThrottled}
                                />
                                <button
                                    type="button"
                                    className="auth-toggle-btn"
                                    onClick={() => setShowPassword(p => !p)}
                                    aria-label="Toggle new password visibility"
                                >
                                    {showPassword ? <EyeOff size={18} /> : <Eye size={18} />}
                                </button>
                            </div>
                        </div>

                        <div className="auth-form-group">
                            <label className="auth-label">Confirm New Password</label>
                            <div className="auth-input-wrapper">
                                <input
                                    type={showConfirmPassword ? 'text' : 'password'}
                                    className="auth-input"
                                    placeholder="Re-enter new password..."
                                    value={confirmNewPassword}
                                    onChange={e => setConfirmNewPassword(e.target.value)}
                                    disabled={isSubmitting || isThrottled}
                                />
                                <button
                                    type="button"
                                    className="auth-toggle-btn"
                                    onClick={() => setShowConfirmPassword(p => !p)}
                                    aria-label="Toggle confirm password visibility"
                                >
                                    {showConfirmPassword ? <EyeOff size={18} /> : <Eye size={18} />}
                                </button>
                            </div>
                        </div>

                        <div className="auth-checklist">
                            <div className={`auth-check-item ${isKeyFormatValid ? 'passed' : ''}`}>
                                {isKeyFormatValid ? <Check size={14} /> : <span style={{ width: 14 }}>•</span>}
                                <span>Valid 32-character recovery key format</span>
                            </div>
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
                            <div className={`auth-check-item ${passwordValidation.isNotCommon ? 'passed' : ''}`}>
                                {passwordValidation.isNotCommon ? <Check size={14} /> : <span style={{ width: 14 }}>•</span>}
                                <span>Not in common password blocklist</span>
                            </div>
                        </div>

                        {isThrottled && (
                            <div className="auth-callout auth-callout-warning" role="alert" aria-live="polite">
                                <Clock size={18} style={{ flexShrink: 0, marginTop: 2 }} />
                                <div>
                                    <strong>Rate Limit Active:</strong> Too many failed attempts. Try again in <strong>{rateLimitCountdown} seconds</strong>.
                                </div>
                            </div>
                        )}

                        {!isThrottled && errorMessage && (
                            <div className="auth-callout auth-callout-error" role="alert">
                                <AlertTriangle size={18} style={{ flexShrink: 0 }} />
                                <span>{errorMessage}</span>
                            </div>
                        )}

                        <div style={{ display: 'flex', gap: '0.75rem', marginTop: '0.5rem' }}>
                            <button
                                type="button"
                                className="auth-secondary-btn"
                                onClick={closeRecovery}
                                disabled={isSubmitting}
                            >
                                <ArrowLeft size={16} />
                                <span>Cancel</span>
                            </button>
                            <button
                                type="submit"
                                className="auth-submit-btn"
                                style={{ flex: 1 }}
                                disabled={!canSubmitReset}
                            >
                                {isSubmitting ? (
                                    <>
                                        <div className="auth-spinner" />
                                        <span>Verifying Key &amp; Updating Vault...</span>
                                    </>
                                ) : (
                                    <>
                                        <span>Reset Password</span>
                                        <ArrowRight size={18} />
                                    </>
                                )}
                            </button>
                        </div>
                    </form>
                )}

                {/* Step 2: Password Changed Successfully — Must Copy New Key to Proceed */}
                {step === 2 && (
                    <div className="auth-body">
                        <div className="auth-callout auth-callout-info">
                            <CheckCircle2 size={18} color="#10b981" style={{ flexShrink: 0, marginTop: 2 }} />
                            <div>
                                <strong>Password changed successfully.</strong> Your old recovery key is now permanently invalidated. Save this new recovery key before continuing.
                            </div>
                        </div>

                        <div className="auth-key-display">
                            {replacementKey}
                        </div>

                        <div className="auth-key-actions">
                            <button
                                type="button"
                                className="auth-action-btn-sm"
                                onClick={handleCopyKey}
                            >
                                {isCopied ? <Check size={16} color="#10b981" /> : <Copy size={16} />}
                                <span>{isCopied ? 'New Key Copied!' : 'Copy New Key'}</span>
                            </button>
                            <button
                                type="button"
                                className="auth-action-btn-sm"
                                onClick={handleDownloadKey}
                            >
                                <Download size={16} />
                                <span>Save as Text File (.txt)</span>
                            </button>
                        </div>

                        {!hasSavedNewKey && (
                            <div className="auth-callout auth-callout-warning">
                                <AlertTriangle size={18} style={{ flexShrink: 0, marginTop: 2 }} />
                                <div>
                                    <strong>Action Required:</strong> You must copy or download your new recovery key above before you can proceed to Sign In.
                                </div>
                            </div>
                        )}

                        <button
                            type="button"
                            className="auth-submit-btn"
                            style={{ width: '100%', marginTop: '0.25rem' }}
                            disabled={!hasSavedNewKey}
                            onClick={handleContinueToSignIn}
                        >
                            <ShieldCheck size={18} />
                            <span>Continue to Sign In</span>
                        </button>
                    </div>
                )}
            </div>
        </div>
    );
};
