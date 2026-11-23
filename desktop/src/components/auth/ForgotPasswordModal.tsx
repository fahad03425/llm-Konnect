import React, { useState, useMemo } from 'react';
import {
    KeyRound,
    ArrowLeft,
    ArrowRight,
    Eye,
    EyeOff,
    Check,
    Copy,
    Download,
    AlertTriangle,
    ShieldCheck
} from 'lucide-react';
import { useAuth } from '../../context/AuthContext';
import {
    validateRecoveryKeyFormat,
    generateRecoveryKey,
    validatePasswordInput,
    normalizeRecoveryKey
} from '../../utils/crypto';
import './AuthStyles.css';

export const ForgotPasswordModal: React.FC = () => {
    const { closeRecovery, resetWithRecoveryKey, rateLimitCountdown } = useAuth();

    // 1: Enter recovery key
    // 2: Set new password
    // 3: Save & confirm replacement recovery key
    const [step, setStep] = useState<1 | 2 | 3>(1);

    const [recoveryKeyInput, setRecoveryKeyInput] = useState('');
    const [newPassword, setNewPassword] = useState('');
    const [confirmNewPassword, setConfirmNewPassword] = useState('');
    const [showPassword, setShowPassword] = useState(false);
    const [showConfirmPassword, setShowConfirmPassword] = useState(false);

    // Newly generated replacement key
    const [replacementKey, setReplacementKey] = useState('');
    const [isCopied, setIsCopied] = useState(false);
    const [hasConfirmedSaved, setHasConfirmedSaved] = useState(false);

    // Segment confirmation for replacement key
    const [challengeSegments, setChallengeSegments] = useState<[number, number]>([3, 7]);
    const [inputSeg1, setInputSeg1] = useState('');
    const [inputSeg2, setInputSeg2] = useState('');
    const [challengeError, setChallengeError] = useState<string | null>(null);

    const [isSubmitting, setIsSubmitting] = useState(false);
    const [errorMessage, setErrorMessage] = useState<string | null>(null);

    const isKeyValid = useMemo(() => {
        return validateRecoveryKeyFormat(recoveryKeyInput);
    }, [recoveryKeyInput]);

    const passwordValidation = useMemo(() => {
        return validatePasswordInput(newPassword, confirmNewPassword);
    }, [newPassword, confirmNewPassword]);

    const handleProceedToPassword = () => {
        if (!isKeyValid) return;
        setErrorMessage(null);
        setStep(2);
    };

    const handleProceedToReplacementKey = () => {
        if (!passwordValidation.isValid) return;
        const newKey = generateRecoveryKey();
        setReplacementKey(newKey);
        const segA = Math.floor(Math.random() * 4) + 1;
        const segB = Math.floor(Math.random() * 4) + 5;
        setChallengeSegments([segA, segB]);
        setStep(3);
    };

    const handleCopyKey = () => {
        navigator.clipboard.writeText(replacementKey);
        setIsCopied(true);
        setTimeout(() => setIsCopied(false), 3000);
    };

    const handleDownloadKey = () => {
        const content = `LLM KONNECT — REPLACEMENT OFFLINE RECOVERY KEY\n` +
            `===============================================\n\n` +
            `Account: Local Administrator\n` +
            `Issued: ${new Date().toISOString()}\n\n` +
            `NEW RECOVERY KEY:\n${replacementKey}\n\n` +
            `NOTICE: Your previous recovery key is now permanently invalidated.\n` +
            `Store this file securely on an external drive or password manager.\n`;

        const blob = new Blob([content], { type: 'text/plain;charset=utf-8' });
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = `llm-konnect-replacement-key-${Date.now()}.txt`;
        a.click();
        URL.revokeObjectURL(url);
    };

    const handleFinalizeReset = async () => {
        setChallengeError(null);
        const segments = replacementKey.split('-');
        const expected1 = normalizeRecoveryKey(segments[challengeSegments[0] - 1]);
        const expected2 = normalizeRecoveryKey(segments[challengeSegments[1] - 1]);

        if (normalizeRecoveryKey(inputSeg1) !== expected1 || normalizeRecoveryKey(inputSeg2) !== expected2) {
            setChallengeError(`Segments do not match. Check Segment #${challengeSegments[0]} and Segment #${challengeSegments[1]}.`);
            return;
        }

        setIsSubmitting(true);
        setErrorMessage(null);

        try {
            await resetWithRecoveryKey(recoveryKeyInput, newPassword, replacementKey);
        } catch (err: any) {
            if (err?.message === 'INVALID_RECOVERY_KEY') {
                setErrorMessage('The recovery key you provided is incorrect or does not match this vault.');
                setStep(1);
            } else {
                setErrorMessage(err?.message || 'Failed to complete credential reset. Please try again.');
            }
        } finally {
            setIsSubmitting(false);
        }
    };

    const isThrottled = rateLimitCountdown > 0;

    return (
        <div className="auth-fullscreen-container">
            <div className={`auth-card ${step === 3 ? 'auth-card-wide' : ''}`}>
                {/* Header */}
                <div className="auth-header">
                    <div className="auth-badge warning">
                        <KeyRound size={13} />
                        OFFLINE RECOVERY • STEP {step} OF 3
                    </div>
                    <h2 className="auth-title">
                        {step === 1 && 'Enter Recovery Key'}
                        {step === 2 && 'Set New Master Password'}
                        {step === 3 && 'Save Replacement Recovery Key'}
                    </h2>
                    <p className="auth-subtitle">
                        {step === 1 && 'This app works offline. Use the 128-bit recovery key you saved when you set up your account.'}
                        {step === 2 && 'Choose a new strong passphrase for your local administrator account.'}
                        {step === 3 && 'A new recovery key has been issued. Save and confirm it before completing credential reset.'}
                    </p>
                </div>

                {/* Step 1: Input Recovery Key */}
                {step === 1 && (
                    <div className="auth-body">
                        <div className="auth-form-group">
                            <label className="auth-label">128-bit Recovery Key</label>
                            <input
                                type="text"
                                className="auth-input"
                                placeholder="e.g. H7K9-W2M4-P8Q1-Z5V3-X8R2-C4T6-N9B1-Y3D7"
                                value={recoveryKeyInput}
                                onChange={e => setRecoveryKeyInput(e.target.value.toUpperCase())}
                                style={{ fontFamily: 'Roboto Mono', letterSpacing: '0.04em' }}
                                autoFocus
                            />
                            <span style={{ fontSize: 'var(--text-size-label)', color: '#94a3b8' }}>
                                Format: 8 groups of 4 characters. Spaces and hyphens are automatically handled.
                            </span>
                        </div>

                        {errorMessage && (
                            <div className="auth-callout auth-callout-error">
                                <AlertTriangle size={18} style={{ flexShrink: 0 }} />
                                <span>{errorMessage}</span>
                            </div>
                        )}

                        <div className="auth-callout auth-callout-info">
                            <div>
                                <strong>Authorization Note:</strong> Verifying this recovery key authorizes credential reset only. Workspace content remains locked until a new password is set.
                            </div>
                        </div>

                        <div style={{ display: 'flex', gap: '0.75rem', marginTop: '0.5rem' }}>
                            <button
                                type="button"
                                className="auth-secondary-btn"
                                onClick={closeRecovery}
                            >
                                <ArrowLeft size={16} />
                                <span>Cancel</span>
                            </button>
                            <button
                                type="button"
                                className="auth-submit-btn"
                                style={{ flex: 1 }}
                                disabled={!isKeyValid || isThrottled}
                                onClick={handleProceedToPassword}
                            >
                                <span>Verify Recovery Key</span>
                                <ArrowRight size={18} />
                            </button>
                        </div>
                    </div>
                )}

                {/* Step 2: Set New Password */}
                {step === 2 && (
                    <div className="auth-body">
                        <div className="auth-form-group">
                            <label className="auth-label">New Master Password</label>
                            <div className="auth-input-wrapper">
                                <input
                                    type={showPassword ? 'text' : 'password'}
                                    className="auth-input"
                                    placeholder="Enter at least 15 characters..."
                                    value={newPassword}
                                    onChange={e => setNewPassword(e.target.value)}
                                    autoFocus
                                />
                                <button
                                    type="button"
                                    className="auth-toggle-btn"
                                    onClick={() => setShowPassword(p => !p)}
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
                                />
                                <button
                                    type="button"
                                    className="auth-toggle-btn"
                                    onClick={() => setShowConfirmPassword(p => !p)}
                                >
                                    {showConfirmPassword ? <EyeOff size={18} /> : <Eye size={18} />}
                                </button>
                            </div>
                        </div>

                        <div className="auth-checklist">
                            <div className={`auth-check-item ${passwordValidation.hasMinLength ? 'passed' : ''}`}>
                                {passwordValidation.hasMinLength ? <Check size={14} /> : <span style={{ width: 14 }}>•</span>}
                                <span>Minimum 15 characters long</span>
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

                        <div style={{ display: 'flex', gap: '0.75rem', marginTop: '0.5rem' }}>
                            <button
                                type="button"
                                className="auth-secondary-btn"
                                onClick={() => setStep(1)}
                            >
                                <ArrowLeft size={16} />
                                <span>Back</span>
                            </button>
                            <button
                                type="button"
                                className="auth-submit-btn"
                                style={{ flex: 1 }}
                                disabled={!passwordValidation.isValid}
                                onClick={handleProceedToReplacementKey}
                            >
                                <span>Issue Replacement Key</span>
                                <ArrowRight size={18} />
                            </button>
                        </div>
                    </div>
                )}

                {/* Step 3: Save & Confirm Replacement Key */}
                {step === 3 && (
                    <div className="auth-body">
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
                                <span>{isCopied ? 'Copied to Clipboard!' : 'Copy Key'}</span>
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

                        <label className="auth-checkbox-row">
                            <input
                                type="checkbox"
                                checked={hasConfirmedSaved}
                                onChange={e => setHasConfirmedSaved(e.target.checked)}
                            />
                            <span>
                                I have safely saved this replacement recovery key. (My old key is now invalidated).
                            </span>
                        </label>

                        {hasConfirmedSaved && (
                            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '1rem', marginTop: '0.25rem' }}>
                                <div className="auth-form-group">
                                    <label className="auth-label">Confirm Segment #{challengeSegments[0]}</label>
                                    <input
                                        type="text"
                                        className="auth-input"
                                        maxLength={4}
                                        style={{ fontFamily: 'Roboto Mono', textAlign: 'center', textTransform: 'uppercase' }}
                                        value={inputSeg1}
                                        onChange={e => setInputSeg1(e.target.value.toUpperCase())}
                                        placeholder="4 chars"
                                        autoFocus
                                    />
                                </div>
                                <div className="auth-form-group">
                                    <label className="auth-label">Confirm Segment #{challengeSegments[1]}</label>
                                    <input
                                        type="text"
                                        className="auth-input"
                                        maxLength={4}
                                        style={{ fontFamily: 'Roboto Mono', textAlign: 'center', textTransform: 'uppercase' }}
                                        value={inputSeg2}
                                        onChange={e => setInputSeg2(e.target.value.toUpperCase())}
                                        placeholder="4 chars"
                                    />
                                </div>
                            </div>
                        )}

                        {challengeError && (
                            <div className="auth-callout auth-callout-error">
                                <AlertTriangle size={18} style={{ flexShrink: 0 }} />
                                <span>{challengeError}</span>
                            </div>
                        )}

                        {errorMessage && (
                            <div className="auth-callout auth-callout-error">
                                <AlertTriangle size={18} style={{ flexShrink: 0 }} />
                                <span>{errorMessage}</span>
                            </div>
                        )}

                        <div style={{ display: 'flex', gap: '0.75rem', marginTop: '0.5rem' }}>
                            <button
                                type="button"
                                className="auth-secondary-btn"
                                onClick={() => setStep(2)}
                                disabled={isSubmitting}
                            >
                                <ArrowLeft size={16} />
                                <span>Back</span>
                            </button>
                            <button
                                type="button"
                                className="auth-submit-btn"
                                style={{ flex: 1 }}
                                disabled={!hasConfirmedSaved || inputSeg1.length < 4 || inputSeg2.length < 4 || isSubmitting}
                                onClick={handleFinalizeReset}
                            >
                                {isSubmitting ? (
                                    <>
                                        <div className="auth-spinner" />
                                        <span>Rewrapping Vault...</span>
                                    </>
                                ) : (
                                    <>
                                        <ShieldCheck size={18} />
                                        <span>Commit Credentials &amp; Return to Sign In</span>
                                    </>
                                )}
                            </button>
                        </div>
                    </div>
                )}
            </div>
        </div>
    );
};

