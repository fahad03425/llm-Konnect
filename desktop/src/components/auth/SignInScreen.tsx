import React, { useState } from 'react';
import { Lock, Eye, EyeOff, ArrowRight, AlertCircle, Clock, Sparkles } from 'lucide-react';
import { useAuth } from '../../context/AuthContext';
import './AuthStyles.css';

interface SignInScreenProps {
    onOpenCleanStart: () => void;
}

export const SignInScreen: React.FC<SignInScreenProps> = ({ onOpenCleanStart }) => {
    const { signIn, rateLimitCountdown, openRecovery } = useAuth();
    const [password, setPassword] = useState('');
    const [showPassword, setShowPassword] = useState(false);
    const [isSubmitting, setIsSubmitting] = useState(false);
    const [errorMessage, setErrorMessage] = useState<string | null>(null);

    const handleSubmit = async (e?: React.FormEvent) => {
        if (e) e.preventDefault();
        if (!password || isSubmitting || rateLimitCountdown > 0) return;

        setIsSubmitting(true);
        setErrorMessage(null);

        try {
            await signIn(password);
        } catch (err: any) {
            if (err?.message?.startsWith('THROTTLED:')) {
                // Throttled by countdown
            } else if (err?.message === 'NO_VAULT_FOUND') {
                setErrorMessage('No encrypted vault was found on this installation.');
            } else {
                setErrorMessage("Couldn’t sign in. Check your details and try again.");
            }
        } finally {
            setIsSubmitting(false);
        }
    };

    const isThrottled = rateLimitCountdown > 0;

    return (
        <div className="auth-fullscreen-container">
            <div className="auth-card">
                {/* Header */}
                <div className="auth-header">
                    <div className="auth-badge">
                        <Sparkles size={13} />
                        OFFLINE LOCAL WORKSPACE
                    </div>
                    <div style={{
                        width: 52,
                        height: 52,
                        borderRadius: 14,
                        background: 'rgba(16, 185, 129, 0.12)',
                        border: '1px solid rgba(16, 185, 129, 0.25)',
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'center',
                        margin: '0 auto 1rem',
                        color: '#10b981'
                    }}>
                        <Lock size={26} />
                    </div>
                    <h2 className="auth-title">Sign in to LLM Konnect</h2>
                    <p className="auth-subtitle">
                        Enter your master password to unlock your offline AI models and documents.
                    </p>
                </div>

                {/* Body Form */}
                <form className="auth-body" onSubmit={handleSubmit}>
                    <div className="auth-form-group">
                        <label className="auth-label">
                            <span>Master Password</span>
                        </label>
                        <div className="auth-input-wrapper">
                            <input
                                type={showPassword ? 'text' : 'password'}
                                className="auth-input"
                                placeholder="Enter master password..."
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
                                aria-label="Toggle password visibility"
                            >
                                {showPassword ? <EyeOff size={18} /> : <Eye size={18} />}
                            </button>
                        </div>
                    </div>

                    {/* Throttled Countdown Alert */}
                    {isThrottled && (
                        <div className="auth-callout auth-callout-warning" role="alert" aria-live="polite">
                            <Clock size={18} style={{ flexShrink: 0, marginTop: 2 }} />
                            <div>
                                <strong>Rate Limit Active:</strong> Too many failed attempts. Try again in <strong>{rateLimitCountdown} seconds</strong>.
                            </div>
                        </div>
                    )}

                    {/* Neutral Error Alert */}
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
                                <span>Decrypting Vault...</span>
                            </>
                        ) : (
                            <>
                                <span>Sign In</span>
                                <ArrowRight size={18} />
                            </>
                        )}
                    </button>

                    {/* Footer Utility Links */}
                    <div className="auth-links-row">
                        <button
                            type="button"
                            className="auth-link"
                            onClick={openRecovery}
                        >
                            Forgot password?
                        </button>

                        <button
                            type="button"
                            className="auth-link auth-link-muted"
                            onClick={onOpenCleanStart}
                        >
                            Reset / Clean Start
                        </button>
                    </div>
                </form>
            </div>
        </div>
    );
};

