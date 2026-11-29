import React, { useEffect, useState } from 'react';
import { Cloud, ShieldCheck } from 'lucide-react';
import { apiFetch } from '../../utils/api';
import { useUser } from '../../context/UserContext';

type Readiness = {
    mode: 'offline' | 'online';
    strict_offline?: boolean;
    overall_ready?: boolean;
    ollama?: { available?: boolean };
    chat_model?: { ready?: boolean };
    embeddings?: { ready?: boolean };
};

export const InferenceModeBadge: React.FC = () => {
    const { openSettings, user } = useUser();
    const [status, setStatus] = useState<Readiness | null | undefined>(undefined);

    useEffect(() => {
        let active = true;
        let current: AbortController | undefined;
        const refresh = async () => {
            current?.abort();
            const controller = new AbortController();
            current = controller;
            const timeout = setTimeout(() => controller.abort(), 3500);
            try {
                const response = await apiFetch(
                    '/api/models/readiness?domain=' + encodeURIComponent(user.domain),
                    { signal: controller.signal },
                );
                if (!response.ok) throw new Error('Readiness unavailable');
                const next: Readiness = await response.json();
                if (active && current === controller) setStatus(next);
            } catch {
                if (active && current === controller) setStatus(null);
            } finally {
                clearTimeout(timeout);
            }
        };
        void refresh();
        const retry = setInterval(refresh, 10000);
        window.addEventListener('models:updated', refresh);
        return () => {
            active = false;
            current?.abort();
            clearInterval(retry);
            window.removeEventListener('models:updated', refresh);
        };
    }, [user.domain]);

    const isOnline = status?.mode === 'online';
    const label = status === undefined ? 'Checking local backend'
        : status === null ? 'Backend unavailable'
        : isOnline ? (status.overall_ready ? 'Online ready' : 'Online setup needed')
        : !status.ollama?.available ? 'Local Ollama unavailable'
        : !status.chat_model?.ready ? 'Local chat model missing'
        : !status.embeddings?.ready ? 'Local embeddings missing'
        : status.strict_offline ? 'Strict offline ready'
        : 'Local AI ready';

    return (
        <button
            type="button"
            onClick={openSettings}
            title={status?.strict_offline ? label + ' (strict offline policy enabled)' : label}
            aria-live="polite"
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
                color: !status?.overall_ready ? 'inherit' : isOnline ? '#3b82f6' : '#10b981',
                whiteSpace: 'nowrap',
            }}
        >
            {isOnline ? <Cloud size={13} /> : <ShieldCheck size={13} />}
            <span>{label}</span>
        </button>
    );
};

export default InferenceModeBadge;
