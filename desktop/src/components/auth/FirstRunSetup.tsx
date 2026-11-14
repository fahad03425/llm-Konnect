import React, { useState, useMemo } from 'react';
import {
    Sparkles,
    Eye,
    EyeOff,
    Copy,
    Check,
    Download,
    ArrowRight,
    ArrowLeft,
    AlertTriangle,
    ShieldCheck
} from 'lucide-react';
import { useAuth } from '../../context/AuthContext';
import {
    generateRecoveryKey,
    validatePasswordInput,
    normalizeRecoveryKey
} from '../../utils/crypto';
import './AuthStyles.css';

export const FirstRunSetup: React.FC = () => {
    const { setupAccount } = useAuth();

    // Step 1: Password Creation
    // Step 2: Save Recovery Key
    // Step 3: Verification Challenge
    const [step, setStep] = useState<1 | 2 | 3>(1);

    const [password, setPassword] = useState('');
    const [confirmPassword, setConfirmPassword] = useState('');
    const [showPassword, setShowPassword] = useState(false);
    const [showConfirmPassword, setShowConfirmPassword] = useState(false);

    // Generated 128-bit key
    const [recoveryKey, setRecoveryKey] = useState<string>('');
    const [isCopied, setIsCopied] = useState(false);
    const [hasConfirmedSaved, setHasConfirmedSaved] = useState(false);

    // Step 3: Segment challenge
    // The key has 8 segments of 4 chars (e.g. XXXX-XXXX-XXXX-XXXX-XXXX-XXXX-XXXX-XXXX)
    const [challengeSegments, setChallengeSegments] = useState<[number, number]>([2, 5]);
    const [inputSeg1, setInputSeg1] = useState('');
    const [inputSeg2, setInputSeg2] = useState('');
    const [challengeError, setChallengeError] = useState<string | null>(null);

    const [isSubmitting, setIsSubmitting] = useState(false);
    const [setupError, setSetupError] = useState<string | null>(null);

    // Real-time password validation
    const validation = useMemo(() => {
        return validatePasswordInput(password, confirmPassword);
    }, [password, confirmPassword]);

    const handleProceedToKey = () => {
        if (!validation.isValid) return;
        const key = generateRecoveryKey();
        setRecoveryKey(key);
        // Select 2 random distinct segments between 1 and 8
        const segA = Math.floor(Math.random() * 4) + 1; // 1-4
        const segB = Math.floor(Math.random() * 4) + 5; // 5-8
        setChallengeSegments([segA, segB]);
        setStep(2);
    };

    const handleCopyKey = () => {
        navigator.clipboard.writeText(recoveryKey);
        setIsCopied(true);
        setTimeout(() => setIsCopied(false), 3000);
    };

    const handleDownloadKey = () => {
        const content = `LLM KONNECT — OFFLINE RECOVERY KEY\n` +
            `====================================\n\n` +
            `Account: Local Administrator\n` +
            `Issued: ${new Date().toISOString()}\n\n` +
            `RECOVERY KEY:\n${recoveryKey}\n\n` +
            `IMPORTANT NOTICE:\n` +
            `Store this file securely on an external drive or password manager.\n` +
            `Because LLM Konnect runs 100% offline, there is no remote password reset.\n` +
            `This key is required to restore access if you forget your master password.\n`;

        const blob = new Blob([content], { type: 'text/plain;charset=utf-8' });
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = `llm-konnect-recovery-key-${Date.now()}.txt`;
        a.click();
        URL.revokeObjectURL(url);
    };

    const handleVerifyAndFinalize = async () => {
        setChallengeError(null);
        const segments = recoveryKey.split('-');
        const expected1 = normalizeRecoveryKey(segments[challengeSegments[0] - 1]);
        const expected2 = normalizeRecoveryKey(segments[challengeSegments[1] - 1]);

        if (normalizeRecoveryKey(inputSeg1) !== expected1 || normalizeRecoveryKey(inputSeg2) !== expected2) {
            setChallengeError(`Segments do not match. Check Segment #${challengeSegments[0]} and Segment #${challengeSegments[1]}.`);
            return;
        }

        setIsSubmitting(true);
        setSetupError(null);
        try {
            await setupAccount(password, recoveryKey);
        } catch (err: any) {
            setSetupError(err?.message || 'Failed to initialize encrypted vault. Please try again.');
            setIsSubmitting(false);
        }
    };

    // Entropy bar color
    const strengthColor = useMemo(() => {
        switch (validation.strengthLabel) {
            case 'Very Strong': return '#10b981';
            case 'Strong': return '#34d399';
            case 'Fair': return '#fbbf24';
            case 'Weak': return '#f87171';
            default: return '#ef4444';
        }
    }, [validation.strengthLabel]);

    return (
        <div className="auth-fullscreen-container">
            <div className={`auth-card ${step === 2 ? 'auth-card-wide' : ''}`}>
                {/* Header */}
                <div className="auth-header">
                    <div className="auth-badge">
                        <Sparkles size={13} />
                        {step === 1 && 'FIRST-RUN SETUP • STEP 1 OF 3'}
                        {step === 2 && 'CRITICAL SECURITY • STEP 2 OF 3'}
                        {step === 3 && 'KEY CONFIRMATION • STEP 3 OF 3'}
                    </div>
                    <h2 className="auth-title">
                        {step === 1 && 'Create Local Account'}
                        {step === 2 && 'Save Your Recovery Key'}
                        {step === 3 && 'Confirm Recovery Access'}
                    </h2>
                    <p className="auth-subtitle">
                        {step === 1 && 'Your account and encrypted vault are stored entirely on this device. No cloud services or external servers are contacted.'}
                        {step === 2 && 'Because this application operates offline, there is no email reset. This key is the only way back in if you forget your password.'}
                        {step === 3 && 'Confirm segments from your recovery key to verify you have preserved safe offline access.'}
                    </p>
                </div>

                {/* Step 1: Password Setup */}
                {step === 1 && (
                    <div className="auth-body">
                        <div className="auth-form-group">
                            <label className="auth-label">Master Password</label>
                            <div className="auth-input-wrapper">
                                <input
                                    type={showPassword ? 'text' : 'password'}
                                    className="auth-input"
                                    placeholder="Enter at least 15 characters..."
                                    value={password}
                                    onChange={e => setPassword(e.target.value)}
                                    autoFocus
                                />
                                <button
                                    type="button"
                                    className="auth-toggle-btn"
                                    onClick={() => setShowPassword(p => !p)}
                                    title={showPassword ? 'Hide password' : 'Show password'}
                                    aria-label="Toggle password visibility"
                                >
                                    {showPassword ? <EyeOff size={18} /> : <Eye size={18} />}
                                </button>
                            </div>
                            <div className="auth-strength-meter">
                                <div className="auth-strength-track">
                                    <div
                                        className="auth-strength-bar"
                                        style={{
                                            width: `${Math.min(100, (validation.entropyBits / 80) * 100)}%`,
                                            backgroundColor: strengthColor
                                        }}
                                    />
                                </div>
                                <div className="auth-strength-text">
                                    <span>Entropy: ~{validation.entropyBits} bits ({validation.strengthLabel})</span>
                                    <span>Spaces and passphrases supported</span>
                                </div>
                            </div>
                        </div>

                        <div className="auth-form-group">
                            <label className="auth-label">Confirm Password</label>
                            <div className="auth-input-wrapper">
                                <input
                                    type={showConfirmPassword ? 'text' : 'password'}
                                    className="auth-input"
                                    placeholder="Re-enter password to confirm..."
                                    value={confirmPassword}
                                    onChange={e => setConfirmPassword(e.target.value)}
                                    onKeyDown={e => {
                                        if (e.key === 'Enter' && validation.isValid) handleProceedToKey();
                                    }}
                                />
                                <button
                                    type="button"
                                    className="auth-toggle-btn"
                                    onClick={() => setShowConfirmPassword(p => !p)}
                                    title={showConfirmPassword ? 'Hide password' : 'Show password'}
                                    aria-label="Toggle confirm password visibility"
                                >
                                    {showConfirmPassword ? <EyeOff size={18} /> : <Eye size={18} />}
                                </button>
                            </div>
                        </div>

                        {/* Checklist */}
                        <div className="auth-checklist">
                            <div className={`auth-check-item ${validation.hasMinLength ? 'passed' : ''}`}>
                                {validation.hasMinLength ? <Check size={14} /> : <span style={{ width: 14 }}>•</span>}
                                <span>Minimum 15 characters long</span>
                            </div>
                            <div className={`auth-check-item ${validation.passwordsMatch && confirmPassword.length > 0 ? 'passed' : ''}`}>
                                {validation.passwordsMatch && confirmPassword.length > 0 ? <Check size={14} /> : <span style={{ width: 14 }}>•</span>}
                                <span>Passwords match exactly</span>
                            </div>
                            <div className={`auth-check-item ${validation.isNotCommon ? 'passed' : ''}`}>
                                {validation.isNotCommon ? <Check size={14} /> : <span style={{ width: 14 }}>•</span>}
                                <span>Not in local common-password blocklist</span>
                            </div>
                        </div>

                        <button
                            type="button"
                            className="auth-submit-btn"
                            disabled={!validation.isValid}
                            onClick={handleProceedToKey}
                        >
                            <span>Generate Recovery Key</span>
                            <ArrowRight size={18} />
                        </button>
                    </div>
                )}

                {/* Step 2: Save Recovery Key */}
                {step === 2 && (
                    <div className="auth-body">
                        <div className="auth-key-display">
                            {recoveryKey}
                        </div>

                        <div className="auth-key-actions">
                            <button
                                type="button"
                                className="auth-action-btn-sm"
                                onClick={handleCopyKey}
                            >
                                {isCopied ? <Check size={16} color="#10b981" /> : <Copy size={16} />}
                                <span>{isCopied ? 'Copied to Clipboard!' : 'Copy to Clipboard'}</span>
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

                        <div className="auth-callout auth-callout-warning">
                            <AlertTriangle size={20} style={{ flexShrink: 0, marginTop: 2 }} />
                            <div>
                                <strong>Keep this key offline &amp; private:</strong> Anyone who has physical access to your encrypted vault files and this recovery key can reset your master credentials and decrypt your data.
                            </div>
                        </div>

                        <label className="auth-checkbox-row">
                            <input
                                type="checkbox"
                                checked={hasConfirmedSaved}
                                onChange={e => setHasConfirmedSaved(e.target.checked)}
                            />
                            <span>
                                I have written down or safely exported this 128-bit recovery key outside of this device.
                            </span>
                        </label>

                        <div style={{ display: 'flex', gap: '0.75rem' }}>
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
                                disabled={!hasConfirmedSaved}
                                onClick={() => setStep(3)}
                            >
                                <span>Proceed to Verification</span>
                                <ArrowRight size={18} />
                            </button>
                        </div>
                    </div>
                )}

                {/* Step 3: Segment Challenge */}
                {step === 3 && (
                    <div className="auth-body">
                        <p style={{ fontSize: '0.88rem', color: '#94a3b8', margin: 0 }}>
                            Enter the 4 characters from Segment #{challengeSegments[0]} and Segment #{challengeSegments[1]} of your recovery key to prove you saved it:
                        </p>

                        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '1rem' }}>
                            <div className="auth-form-group">
                                <label className="auth-label">Segment #{challengeSegments[0]}</label>
                                <input
                                    type="text"
                                    className="auth-input"
                                    placeholder="4 chars"
                                    maxLength={4}
                                    style={{ textTransform: 'uppercase', fontFamily: 'Roboto Mono', textAlign: 'center' }}
                                    value={inputSeg1}
                                    onChange={e => setInputSeg1(e.target.value.toUpperCase())}
                                    autoFocus
                                />
                            </div>
                            <div className="auth-form-group">
                                <label className="auth-label">Segment #{challengeSegments[1]}</label>
                                <input
                                    type="text"
                                    className="auth-input"
                                    placeholder="4 chars"
                                    maxLength={4}
                                    style={{ textTransform: 'uppercase', fontFamily: 'Roboto Mono', textAlign: 'center' }}
                                    value={inputSeg2}
                                    onChange={e => setInputSeg2(e.target.value.toUpperCase())}
                                    onKeyDown={e => {
                                        if (e.key === 'Enter' && inputSeg1.length === 4 && inputSeg2.length === 4) {
                                            handleVerifyAndFinalize();
                                        }
                                    }}
                                />
                            </div>
                        </div>

                        {challengeError && (
                            <div className="auth-callout auth-callout-error">
                                <AlertTriangle size={18} style={{ flexShrink: 0 }} />
                                <span>{challengeError}</span>
                            </div>
                        )}

                        {setupError && (
                            <div className="auth-callout auth-callout-error">
                                <AlertTriangle size={18} style={{ flexShrink: 0 }} />
                                <span>{setupError}</span>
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
                                disabled={inputSeg1.length < 4 || inputSeg2.length < 4 || isSubmitting}
                                onClick={handleVerifyAndFinalize}
                            >
                                {isSubmitting ? (
                                    <>
                                        <div className="auth-spinner" />
                                        <span>Encrypting &amp; Initializing Vault...</span>
                                    </>
                                ) : (
                                    <>
                                        <ShieldCheck size={18} />
                                        <span>Complete Setup &amp; Open Workspace</span>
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
