import React, { useState } from 'react';
import { Lock, Eye, EyeOff, ArrowRight, LogOut, KeyRound, AlertCircle, Clock, AlertTriangle } from 'lucide-react';
import { useAuth } from '../../context/AuthContext';
import './AuthStyles.css';

export const LockOverlay: React.FC = () => {
    const {
        authState,
        unlockApp,
        signOut,
        openRecovery,
        rateLimitCountdown,
        isPreLockWarningVisible,
        preLockSecondsRemaining,
        dismissPreLockWarning
    } = useAuth();

    const [password, setPassword] = useState('');
    const [showPassword, setShowPassword] = useState(false);
    const [isSubmitting, setIsSubmitting] = useState(false);
    const [errorMessage, setErrorMessage] = useState<string | null>(null);

    const handleUnlock = async (e?: React.FormEvent) => {
        if (e) e.preventDefault();
        if (!password || isSubmitting || rateLimitCountdown > 0) return;

        setIsSubmitting(true);
        setErrorMessage(null);

        try {
            await unlockApp(password);
            setPassword('');
        } catch (err: any) {
            if (err?.message?.startsWith('THROTTLED:')) {
                // Handled by countdown UI
            } else {
                setErrorMessage("Couldn’t unlock workspace. Check your password and try again.");
            }
        } finally {
            setIsSubmitting(false);
        }
    };

    const isThrottled = rateLimitCountdown > 0;

    return (
        <>
            {/* 60-Second Inactivity Warning (Rendered if still active and warning triggered) */}
            {isPreLockWarningVisible && authState === 'signed_in' && (
                <div className="auth-prelock-banner" role="alert" aria-live="assertive">
                    <AlertTriangle size={20} color="#f59e0b" style={{ flexShrink: 0 }} />
                    <div className="auth-prelock-text">
                        Are you still there? LLM Konnect will lock in <strong>{preLockSecondsRemaining} seconds</strong> to protect your workspace.
                    </div>
                    <button
                        type="button"
                        className="auth-prelock-btn"
                        onClick={dismissPreLockWarning}
                    >
                        Keep Working
                    </button>
                </div>
            )}

            {/* Locked Fullscreen Modal (Rendered when authState === 'locked') */}
            {authState === 'locked' && (
                <div className="auth-fullscreen-container" style={{ backdropFilter: 'blur(16px)', background: 'rgba(9, 14, 23, 0.94)' }}>
                    <div className="auth-card" style={{ maxWidth: 460 }}>
                        <div className="auth-header">
                            <div className="auth-badge warning">
                                <Lock size={12} />
                                WORKSPACE SUSPENDED
                            </div>
                            <div style={{
                                width: 52,
                                height: 52,
                                borderRadius: 14,
                                background: 'rgba(245, 158, 11, 0.12)',
                                border: '1px solid rgba(245, 158, 11, 0.25)',
                                display: 'flex',
                                alignItems: 'center',
                                justifyContent: 'center',
                                margin: '0 auto 1rem',
                                color: '#f59e0b'
                            }}>
                                <Lock size={26} />
                            </div>
                            <h2 className="auth-title">Workspace Locked</h2>
                            <p className="auth-subtitle">
                                Enter your master password to resume your session.
                            </p>
                        </div>

                        <form className="auth-body" onSubmit={handleUnlock}>
                            <div className="auth-form-group">
                                <label className="auth-label">Master Password</label>
                                <div className="auth-input-wrapper">
                                    <input
                                        type={showPassword ? 'text' : 'password'}
                                        className="auth-input"
                                        placeholder="Enter password..."
                                        value={password}
                                        onChange={e => setPassword(e.target.value)}
                                        disabled={isSubmitting || isThrottled}
                                        autoFocus
                                    />
                                    <button
                                        type="button"
                                        className="auth-toggle-btn"
                                        onClick={() => setShowPassword(p => !p)}
                                        title={showPassword ? 'Hide password' : 'Show password'}
                                    >
                                        {showPassword ? <EyeOff size={18} /> : <Eye size={18} />}
                                    </button>
                                </div>
                            </div>

                            {isThrottled && (
                                <div className="auth-callout auth-callout-warning" role="alert" aria-live="polite">
                                    <Clock size={18} style={{ flexShrink: 0, marginTop: 2 }} />
                                    <div>
                                        <strong>Rate Limit Active:</strong> Try again in <strong>{rateLimitCountdown} seconds</strong>.
                                    </div>
                                </div>
                            )}

                            {!isThrottled && errorMessage && (
                                <div className="auth-callout auth-callout-error" role="alert">
                                    <AlertCircle size={18} style={{ flexShrink: 0, marginTop: 2 }} />
                                    <span>{errorMessage}</span>
                                </div>
                            )}

                            <button
                                type="submit"
                                className="auth-submit-btn"
                                disabled={!password.trim() || isSubmitting || isThrottled}
                            >
                                {isSubmitting ? (
                                    <>
                                        <div className="auth-spinner" />
                                        <span>Verifying...</span>
                                    </>
                                ) : (
                                    <>
                                        <span>Unlock Workspace</span>
                                        <ArrowRight size={18} />
                                    </>
                                )}
                            </button>

                            <div className="auth-links-row" style={{ marginTop: '0.75rem' }}>
                                <button
                                    type="button"
                                    className="auth-link auth-link-muted"
                                    style={{ display: 'flex', alignItems: 'center', gap: '0.35rem' }}
                                    onClick={() => {
                                        if (window.confirm('Sign out and end your active session? Any unsaved edits will be discarded.')) {
                                            signOut();
                                        }
                                    }}
                                >
                                    <LogOut size={14} />
                                    <span>Sign Out &amp; End Session</span>
                                </button>

                                <button
                                    type="button"
                                    className="auth-link"
                                    style={{ display: 'flex', alignItems: 'center', gap: '0.35rem' }}
                                    onClick={openRecovery}
                                >
                                    <KeyRound size={14} />
                                    <span>Forgot password?</span>
                                </button>
                            </div>
                        </form>
                    </div>
                </div>
            )}
        </>
    );
};

