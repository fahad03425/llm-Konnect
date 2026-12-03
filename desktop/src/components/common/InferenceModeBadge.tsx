import React, { useCallback, useEffect, useState } from 'react';
import { Cloud, ShieldCheck } from 'lucide-react';
import { apiFetch } from '../../utils/api';
import { useUser } from '../../context/UserContext';

type OnlineStatus = {
    mode: 'offline' | 'online';
    provider?: string;
    provider_label?: string;
    model?: string;
    ready?: boolean;
};

export const InferenceModeBadge: React.FC = () => {
    const { openSettings } = useUser();
    const [status, setStatus] = useState<OnlineStatus>({ mode: 'offline' });

    const fetchMode = useCallback(async () => {
        try {
            const resp = await apiFetch('/api/models/online');
            if (!resp.ok) return;
            const data = await resp.json();
            if (data && (data.mode === 'online' || data.mode === 'offline')) {
                setStatus({
                    mode: data.mode,
                    provider: data.provider,
                    provider_label: data.provider_label,
                    model: data.model,
                    ready: Boolean(data.ready),
                });
            }
        } catch {
            // Keep last known state silently
        }
    }, []);

    useEffect(() => {
        fetchMode();
        const handler = () => {
            fetchMode();
        };
        window.addEventListener('models:updated', handler);
        return () => window.removeEventListener('models:updated', handler);
    }, [fetchMode]);

    const isOnline = status.mode === 'online';
    const shortProvider = status.provider
        ? status.provider.charAt(0).toUpperCase() + status.provider.slice(1)
        : 'Cloud';

    return (
        <button
            type="button"
            onClick={openSettings}
            title={
                isOnline
                    ? `Online Mode (${status.provider_label || shortProvider}: ${status.model || 'Not configured'}). Click to configure.`
                    : 'Offline Mode (100% Local Ollama). Click to configure or switch to Online Mode.'
            }
            style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: '6px',
                padding: '4px 10px',
                borderRadius: '9999px',
                fontSize: 'var(--text-size-label, 0.78rem)',
                fontWeight: 600,
                cursor: 'pointer',
                border: isOnline
                    ? '1px solid rgba(59, 130, 246, 0.45)'
                    : '1px solid rgba(16, 185, 129, 0.35)',
                background: isOnline
                    ? 'rgba(59, 130, 246, 0.12)'
                    : 'rgba(16, 185, 129, 0.10)',
                color: isOnline ? '#3b82f6' : '#10b981',
                whiteSpace: 'nowrap',
            }}
        >
            {isOnline ? <Cloud size={13} /> : <ShieldCheck size={13} />}
            <span>{isOnline ? `Online · ${shortProvider}` : 'Offline · Local'}</span>
        </button>
    );
};

export default InferenceModeBadge;
