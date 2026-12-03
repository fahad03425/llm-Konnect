import React, { useState } from 'react';
import { AlertTriangle, Archive, Trash2 } from 'lucide-react';
import { useAuth } from '../../context/AuthContext';
import './AuthStyles.css';

interface CleanStartModalProps {
    isOpen: boolean;
    onClose: () => void;
}

export const CleanStartModal: React.FC<CleanStartModalProps> = ({ isOpen, onClose }) => {
    const { performCleanStart } = useAuth();
    const [confirmationText, setConfirmationText] = useState('');

    if (!isOpen) return null;

    const handleConfirm = () => {
        if (confirmationText.trim().toUpperCase() !== 'RESET') return;
        performCleanStart();
        onClose();
    };

    return (
        <div className="auth-fullscreen-container" style={{ background: 'rgba(9, 14, 23, 0.92)', backdropFilter: 'blur(8px)' }}>
            <div className="auth-card" style={{ maxWidth: 480, borderColor: 'rgba(239, 68, 68, 0.3)' }}>
                <div className="auth-header">
                    <div className="auth-badge" style={{ background: 'rgba(239, 68, 68, 0.15)', color: '#f87171', borderColor: 'rgba(239, 68, 68, 0.3)' }}>
                        <AlertTriangle size={13} />
                        DESTRUCTIVE OPERATION
                    </div>
                    <h2 className="auth-title">Reset Application State</h2>
                    <p className="auth-subtitle">
                        Start completely fresh if you cannot access your credentials or recovery key.
                    </p>
                </div>

                <div className="auth-body">
                    <div className="auth-callout auth-callout-error">
                        <div>
                            <strong>Permanent Data Loss Notice:</strong> Because this application uses zero-knowledge encryption, reset will disassociate your current encrypted chats, document embeddings, and model connections.
                        </div>
                    </div>

                    <div className="auth-callout auth-callout-info">
                        <Archive size={18} style={{ flexShrink: 0, marginTop: 2 }} />
                        <span style={{ fontSize: 'var(--text-size-label)' }}>
                            Your current vault will be safely archived to <code>archived_vault_&lt;timestamp&gt;</code> before the application returns to first-run setup.
                        </span>
                    </div>

                    <div className="auth-form-group">
                        <label className="auth-label">Type "RESET" to confirm</label>
                        <input
                            type="text"
                            className="auth-input"
                            placeholder="Type RESET..."
                            value={confirmationText}
                            onChange={e => setConfirmationText(e.target.value)}
                            style={{ textAlign: 'center', letterSpacing: '0.1em', fontWeight: 600 }}
                            autoFocus
                        />
                    </div>

                    <div style={{ display: 'flex', gap: '0.75rem', marginTop: '0.5rem' }}>
                        <button
                            type="button"
                            className="auth-secondary-btn"
                            style={{ flex: 1 }}
                            onClick={onClose}
                        >
                            Cancel
                        </button>
                        <button
                            type="button"
                            className="auth-destructive-btn"
                            style={{ flex: 1.5 }}
                            disabled={confirmationText.trim().toUpperCase() !== 'RESET'}
                            onClick={handleConfirm}
                        >
                            <Trash2 size={16} style={{ display: 'inline', marginRight: 6 }} />
                            Archive &amp; Reset
                        </button>
                    </div>
                </div>
            </div>
        </div>
    );
};
