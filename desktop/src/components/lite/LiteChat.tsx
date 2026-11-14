import React, { useRef, useEffect, useState, useMemo } from 'react';
import {
    Sparkles,
    Send,
    Database,
    Plus,
    ArrowRight,
    ChevronDown,
    RefreshCw,
    Clock,
    X,
    Check,
    Layers,
    Table2,
    FileSpreadsheet,
    Files
} from 'lucide-react';
import { useUser } from '../../context/UserContext';
import { useChat } from '../../context/ChatContext';
import { useFilePath } from '../../context/FileContext';
import { apiFetch } from '../../utils/api';
import { MessageBubble } from '../chat/MessageBubble';
import { TypingIndicator } from '../chat/TypingIndicator';
import { getCustomDbGroups, type CustomDbGroup } from '../../utils/dbGroups';

export const LiteChat: React.FC = () => {
    const { user, openSettings } = useUser();
    const { activePath } = useFilePath();
    const isPharmacy = user.domain === 'pharmacy';
    const [chatModelReady, setChatModelReady] = useState<boolean>(true);
    const [recommendedModel, setRecommendedModel] = useState<string>('phi4-mini');

    const {
        messages,
        input,
        setInput,
        isLoading,
        isGenerating,
        availableFiles,
        selectedFileIds,
        setSelectedFileIds,
        sessionId,
        sessions,
        isLoadingSessions,
        fetchSessions,
        handleResumeSession,
        handleSend,
        handleNewChat
    } = useChat();

    const [isSourceMenuOpen, setIsSourceMenuOpen] = useState(false);
    const [isPastChatsOpen, setIsPastChatsOpen] = useState(false);
    const [searchQuery, setSearchQuery] = useState('');

    const messagesEndRef = useRef<HTMLDivElement>(null);
    const inputRef = useRef<HTMLInputElement>(null);
    const sourceMenuRef = useRef<HTMLDivElement>(null);

    // Auto-scroll to bottom as new messages stream in
    useEffect(() => {
        messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' });
    }, [messages, isGenerating, isLoading]);

    // Focus input on load
    useEffect(() => {
        inputRef.current?.focus();
    }, []);

    useEffect(() => {
        let cancelled = false;
        const checkModel = async () => {
            try {
                const res = await apiFetch(`/api/models?domain=${encodeURIComponent(user.domain)}`);
                if (!res.ok || cancelled) return;
                const data = await res.json();
                const ready = Boolean(
                    data.readiness?.chat_model?.ready ??
                        (data.ollama?.available && Boolean(data.ollama?.resolved_model))
                );
                setChatModelReady(ready);
                const rec =
                    data.hardware?.primary_recommendation ||
                    data.readiness?.chat_model?.recommended_model ||
                    data.hardware?.recommended_models?.[0] ||
                    'phi4-mini';
                setRecommendedModel(rec);
            } catch {
                // Keep non-blocking on network error
            }
        };
        void checkModel();
        const handler = () => void checkModel();
        window.addEventListener('models:updated', handler);
        return () => {
            cancelled = true;
            window.removeEventListener('models:updated', handler);
        };
    }, [user.domain]);

    // Outside-click listener to close source dropdown
    useEffect(() => {
        const handleClickOutside = (e: MouseEvent) => {
            if (sourceMenuRef.current && !sourceMenuRef.current.contains(e.target as Node)) {
                setIsSourceMenuOpen(false);
            }
        };
        if (isSourceMenuOpen) {
            document.addEventListener('mousedown', handleClickOutside);
        }
        return () => {
            document.removeEventListener('mousedown', handleClickOutside);
        };
    }, [isSourceMenuOpen]);

    // Load custom DB groups
    const customDbGroups: CustomDbGroup[] = useMemo(() => {
        return getCustomDbGroups(user.domain || 'pharmacy');
    }, [user.domain]);

    // Group available files by database name
    const { wholeDbGroups, dbTables, standaloneFiles } = useMemo(() => {
        const wholeDbGroups: Record<string, typeof availableFiles> = {};
        const dbTables: typeof availableFiles = [];
        const standaloneFiles: typeof availableFiles = [];

        availableFiles.forEach(f => {
            if (f.source_type === 'database' || f.group_name) {
                const grp = f.group_name || 'Database';
                if (!wholeDbGroups[grp]) wholeDbGroups[grp] = [];
                wholeDbGroups[grp].push(f);
                dbTables.push(f);
            } else {
                standaloneFiles.push(f);
            }
        });

        return { wholeDbGroups, dbTables, standaloneFiles };
    }, [availableFiles]);

    // Compute friendly label for current source selection
    const activeSourceName = useMemo(() => {
        if (selectedFileIds.length === 0) {
            return 'All Knowledge Base';
        }

        // 1. Check if matches a custom DB group
        for (const grp of customDbGroups) {
            const memberFiles = availableFiles.filter(f =>
                f.group_name && grp.dbNames.some(d => d.toLowerCase().trim() === f.group_name?.toLowerCase().trim())
            );
            if (memberFiles.length > 0) {
                const memberIds = memberFiles.map(f => f.file_id);
                if (memberIds.length === selectedFileIds.length && memberIds.every(id => selectedFileIds.includes(id))) {
                    return `${grp.name} (Group)`;
                }
            }
        }

        // 2. Check if matches a whole database
        for (const [dbName, files] of Object.entries(wholeDbGroups)) {
            const dbFileIds = files.map(f => f.file_id);
            if (dbFileIds.length > 1 && dbFileIds.length === selectedFileIds.length && dbFileIds.every(id => selectedFileIds.includes(id))) {
                return `${dbName} (Whole DB)`;
            }
        }

        // 3. Single file / table match
        if (selectedFileIds.length === 1) {
            const file = availableFiles.find(f => f.file_id === selectedFileIds[0]);
            if (file) {
                if (file.group_name && file.table_name) {
                    return `${file.group_name} — ${file.table_name}`;
                }
                return file.filename || file.group_name || file.file_id;
            }
        }

        // Fallback
        if (selectedFileIds.length > 1) {
            return `${selectedFileIds.length} sources selected`;
        }

        return activePath || (isPharmacy ? 'Pharmacy POS' : 'Online Store Orders');
    }, [selectedFileIds, customDbGroups, availableFiles, wholeDbGroups, activePath, isPharmacy]);

    const starterPrompts = isPharmacy ? [
        'Which medicines expire in the next 30 days?',
        'How much did we sell last week?',
        'Kaunsi dawa ka stock kam hai?'
    ] : [
        'Which orders still need dispatch?',
        'What were my best-selling products last week?',
        'What is our return rate?'
    ];

    const handlePromptClick = (promptText: string) => {
        void handleSend(promptText);
    };

    const handleFormSubmit = (e?: React.FormEvent) => {
        if (e) e.preventDefault();
        if (!input.trim() || isGenerating || isLoading) return;
        void handleSend();
    };

    const lastMessage = messages[messages.length - 1];
    const showTyping = (isLoading || isGenerating) && (!lastMessage || lastMessage.role === 'user');

    return (
        <div className="lite-chat-layout" style={{ maxWidth: 960, margin: '0 auto', display: 'flex', flexDirection: 'column', width: '100%', minHeight: '100%', boxSizing: 'border-box' }}>
            {!chatModelReady && (
                <div
                    style={{
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'space-between',
                        flexWrap: 'wrap',
                        gap: '12px',
                        padding: '12px 16px',
                        marginBottom: '12px',
                        borderRadius: '12px',
                        border: '1px solid rgba(245, 158, 11, 0.35)',
                        background: 'rgba(245, 158, 11, 0.08)',
                        fontSize: '0.84rem',
                        color: 'var(--ink-primary)',
                    }}
                >
                    <div>
                        <strong>Local chat model setup needed for open-ended AI narration.</strong>{' '}
                        Exact record lookups, invoice totals, and deterministic KPI calculations still work now without a model.
                        Set up recommended model <code>{recommendedModel}</code> for full conversational explanations.
                    </div>
                    <button
                        type="button"
                        onClick={openSettings}
                        style={{
                            padding: '6px 14px',
                            borderRadius: '8px',
                            border: '1px solid var(--border-light)',
                            background: 'var(--surface)',
                            color: 'var(--ink-primary)',
                            fontWeight: 600,
                            fontSize: '0.8rem',
                            cursor: 'pointer',
                        }}
                    >
                        Set Up Model
                    </button>
                </div>
            )}
            {/* Top Bar Actions: Sleek Unified Source Picker on left, Past Chats + New Question on right */}
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', paddingBottom: '16px', borderBottom: '1px solid var(--border-light)', flexShrink: 0, position: 'relative' }}>
                {/* Unified Source Dropdown Picker */}
                <div style={{ position: 'relative' }} ref={sourceMenuRef}>
                    <button
                        type="button"
                        onClick={() => setIsSourceMenuOpen(!isSourceMenuOpen)}
                        style={{
                            display: 'inline-flex',
                            alignItems: 'center',
                            gap: '8px',
                            padding: '7px 16px',
                            borderRadius: '9999px',
                            border: '1px solid var(--border-light)',
                            background: 'var(--surface)',
                            fontSize: '0.86rem',
                            fontWeight: 600,
                            color: 'var(--ink-primary)',
                            cursor: 'pointer',
                            boxShadow: 'var(--shadow-sm)',
                            transition: 'all 0.15s ease'
                        }}
                        title="Click to select database, grouped database, table, or file"
                    >
                        <Database size={15} color="var(--accent, #0f9d58)" />
                        <span>Using {activeSourceName}</span>
                        <ChevronDown size={14} color="var(--ink-secondary)" style={{ transform: isSourceMenuOpen ? 'rotate(180deg)' : 'none', transition: 'transform 0.2s ease' }} />
                    </button>

                    {/* Floating Source Selection Menu */}
                    {isSourceMenuOpen && (
                        <div
                            style={{
                                position: 'absolute',
                                top: 'calc(100% + 8px)',
                                left: 0,
                                width: 340,
                                maxHeight: 420,
                                overflowY: 'auto',
                                background: 'var(--surface)',
                                borderRadius: '16px',
                                border: '1px solid var(--border-light)',
                                boxShadow: 'var(--shadow-lg)',
                                padding: '8px 0',
                                zIndex: 60
                            }}
                        >
                            {/* Option 1: Entire Knowledge Base */}
                            <button
                                type="button"
                                onClick={() => {
                                    setSelectedFileIds([]);
                                    setIsSourceMenuOpen(false);
                                }}
                                style={{
                                    width: '100%',
                                    textAlign: 'left',
                                    padding: '10px 18px',
                                    display: 'flex',
                                    alignItems: 'center',
                                    justifyContent: 'space-between',
                                    border: 'none',
                                    background: selectedFileIds.length === 0 ? 'var(--accent-container)' : 'transparent',
                                    color: selectedFileIds.length === 0 ? 'var(--accent-text)' : 'var(--ink-primary)',
                                    fontWeight: selectedFileIds.length === 0 ? 700 : 500,
                                    fontSize: '0.86rem',
                                    cursor: 'pointer'
                                }}
                            >
                                <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                                    <Files size={16} color="var(--accent, #0f9d58)" />
                                    <div>
                                        <div>All Knowledge Base</div>
                                        <small style={{ color: 'var(--ink-secondary)', fontSize: '0.74rem' }}>Query all connected sources</small>
                                    </div>
                                </div>
                                {selectedFileIds.length === 0 && <Check size={15} color="var(--accent, #0f9d58)" />}
                            </button>

                            {/* Section: Custom Database Groups */}
                            {customDbGroups.length > 0 && (
                                <div style={{ borderTop: '1px solid var(--border-light)', marginTop: '6px', paddingTop: '6px' }}>
                                    <div style={{ padding: '6px 18px 4px', fontSize: '0.72rem', fontWeight: 700, textTransform: 'uppercase', color: 'var(--ink-tertiary)', letterSpacing: '0.04em' }}>
                                        Database Groups
                                    </div>
                                    {customDbGroups.map(grp => {
                                        const memberFiles = availableFiles.filter(f =>
                                            f.group_name && grp.dbNames.some(d => d.toLowerCase().trim() === f.group_name?.toLowerCase().trim())
                                        );
                                        const memberIds = memberFiles.map(f => f.file_id);
                                        const isSelected = memberIds.length > 0 && memberIds.length === selectedFileIds.length && memberIds.every(id => selectedFileIds.includes(id));

                                        return (
                                            <button
                                                key={grp.id}
                                                type="button"
                                                onClick={() => {
                                                    setSelectedFileIds(memberIds);
                                                    setIsSourceMenuOpen(false);
                                                }}
                                                style={{
                                                    width: '100%',
                                                    textAlign: 'left',
                                                    padding: '9px 18px',
                                                    display: 'flex',
                                                    alignItems: 'center',
                                                    justifyContent: 'space-between',
                                                    border: 'none',
                                                    background: isSelected ? 'var(--accent-container)' : 'transparent',
                                                    color: isSelected ? 'var(--accent-text)' : 'var(--ink-primary)',
                                                    fontWeight: isSelected ? 700 : 500,
                                                    fontSize: '0.86rem',
                                                    cursor: 'pointer'
                                                }}
                                            >
                                                <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                                                    <Layers size={15} color="var(--accent, #0f9d58)" />
                                                    <span>{grp.name} ({memberFiles.length} tables)</span>
                                                </div>
                                                {isSelected && <Check size={15} color="var(--accent, #0f9d58)" />}
                                            </button>
                                        );
                                    })}
                                </div>
                            )}

                            {/* Section: Whole Databases */}
                            {Object.keys(wholeDbGroups).length > 0 && (
                                <div style={{ borderTop: '1px solid var(--border-light)', marginTop: '6px', paddingTop: '6px' }}>
                                    <div style={{ padding: '6px 18px 4px', fontSize: '0.72rem', fontWeight: 700, textTransform: 'uppercase', color: 'var(--ink-tertiary)', letterSpacing: '0.04em' }}>
                                        Databases (All Tables)
                                    </div>
                                    {Object.entries(wholeDbGroups).map(([dbName, files]) => {
                                        const dbIds = files.map(f => f.file_id);
                                        const isSelected = dbIds.length > 1 && dbIds.length === selectedFileIds.length && dbIds.every(id => selectedFileIds.includes(id));

                                        return (
                                            <button
                                                key={dbName}
                                                type="button"
                                                onClick={() => {
                                                    setSelectedFileIds(dbIds);
                                                    setIsSourceMenuOpen(false);
                                                }}
                                                style={{
                                                    width: '100%',
                                                    textAlign: 'left',
                                                    padding: '9px 18px',
                                                    display: 'flex',
                                                    alignItems: 'center',
                                                    justifyContent: 'space-between',
                                                    border: 'none',
                                                    background: isSelected ? 'var(--accent-container)' : 'transparent',
                                                    color: isSelected ? 'var(--accent-text)' : 'var(--ink-primary)',
                                                    fontWeight: isSelected ? 700 : 500,
                                                    fontSize: '0.86rem',
                                                    cursor: 'pointer'
                                                }}
                                            >
                                                <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                                                    <Database size={15} color="var(--accent, #0f9d58)" />
                                                    <span>{dbName} (Whole DB, {files.length} tables)</span>
                                                </div>
                                                {isSelected && <Check size={15} color="var(--accent, #0f9d58)" />}
                                            </button>
                                        );
                                    })}
                                </div>
                            )}

                            {/* Section: Individual Database Tables */}
                            {dbTables.length > 0 && (
                                <div style={{ borderTop: '1px solid var(--border-light)', marginTop: '6px', paddingTop: '6px' }}>
                                    <div style={{ padding: '6px 18px 4px', fontSize: '0.72rem', fontWeight: 700, textTransform: 'uppercase', color: 'var(--ink-tertiary)', letterSpacing: '0.04em' }}>
                                        Database Tables
                                    </div>
                                    {dbTables.map(tbl => {
                                        const isSelected = selectedFileIds.length === 1 && selectedFileIds[0] === tbl.file_id;
                                        return (
                                            <button
                                                key={tbl.file_id}
                                                type="button"
                                                onClick={() => {
                                                    setSelectedFileIds([tbl.file_id]);
                                                    setIsSourceMenuOpen(false);
                                                }}
                                                style={{
                                                    width: '100%',
                                                    textAlign: 'left',
                                                    padding: '8px 18px 8px 24px',
                                                    display: 'flex',
                                                    alignItems: 'center',
                                                    justifyContent: 'space-between',
                                                    border: 'none',
                                                    background: isSelected ? 'var(--accent-container)' : 'transparent',
                                                    color: isSelected ? 'var(--accent-text)' : 'var(--ink-primary)',
                                                    fontWeight: isSelected ? 700 : 400,
                                                    fontSize: '0.84rem',
                                                    cursor: 'pointer'
                                                }}
                                            >
                                                <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                                                    <Table2 size={14} color="var(--ink-secondary)" />
                                                    <span>{tbl.group_name ? `${tbl.group_name} — ` : ''}{tbl.table_name || tbl.filename}</span>
                                                </div>
                                                {isSelected && <Check size={14} color="var(--accent, #0f9d58)" />}
                                            </button>
                                        );
                                    })}
                                </div>
                            )}

                            {/* Section: Standalone Uploaded Files (Excel / CSV) */}
                            {standaloneFiles.length > 0 && (
                                <div style={{ borderTop: '1px solid var(--border-light)', marginTop: '6px', paddingTop: '6px' }}>
                                    <div style={{ padding: '6px 18px 4px', fontSize: '0.72rem', fontWeight: 700, textTransform: 'uppercase', color: 'var(--ink-tertiary)', letterSpacing: '0.04em' }}>
                                        Spreadsheets &amp; CSV Files
                                    </div>
                                    {standaloneFiles.map(fl => {
                                        const isSelected = selectedFileIds.length === 1 && selectedFileIds[0] === fl.file_id;
                                        return (
                                            <button
                                                key={fl.file_id}
                                                type="button"
                                                onClick={() => {
                                                    setSelectedFileIds([fl.file_id]);
                                                    setIsSourceMenuOpen(false);
                                                }}
                                                style={{
                                                    width: '100%',
                                                    textAlign: 'left',
                                                    padding: '9px 18px',
                                                    display: 'flex',
                                                    alignItems: 'center',
                                                    justifyContent: 'space-between',
                                                    border: 'none',
                                                    background: isSelected ? 'var(--accent-container)' : 'transparent',
                                                    color: isSelected ? 'var(--accent-text)' : 'var(--ink-primary)',
                                                    fontWeight: isSelected ? 700 : 500,
                                                    fontSize: '0.85rem',
                                                    cursor: 'pointer'
                                                }}
                                            >
                                                <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                                                    <FileSpreadsheet size={15} color="var(--google-green, #0f9d58)" />
                                                    <span>{fl.filename}</span>
                                                </div>
                                                {isSelected && <Check size={14} color="var(--accent, #0f9d58)" />}
                                            </button>
                                        );
                                    })}
                                </div>
                            )}
                        </div>
                    )}
                </div>

                {/* Right Top Bar Actions: Past Chats + New Question */}
                <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
                    <button
                        type="button"
                        onClick={() => {
                            void fetchSessions();
                            setIsPastChatsOpen(true);
                        }}
                        style={{
                            display: 'inline-flex',
                            alignItems: 'center',
                            gap: '6px',
                            padding: '6px 14px',
                            borderRadius: '9999px',
                            background: 'transparent',
                            color: 'var(--ink-primary)',
                            fontSize: '0.85rem',
                            fontWeight: 500,
                            border: 'none',
                            cursor: 'pointer'
                        }}
                        title="View conversation history"
                    >
                        <Clock size={15} color="var(--google-green, #0f9d58)" />
                        <span>Past chats</span>
                    </button>

                    <button
                        type="button"
                        onClick={() => handleNewChat()}
                        className="button primary"
                        style={{
                            display: 'inline-flex',
                            alignItems: 'center',
                            gap: '6px',
                            padding: '7px 16px',
                            borderRadius: '9999px',
                            background: 'var(--accent, #0f9d58)',
                            color: '#ffffff',
                            fontSize: '0.85rem',
                            fontWeight: 600,
                            border: 'none',
                            cursor: 'pointer'
                        }}
                    >
                        <Plus size={15} />
                        New question
                    </button>
                </div>
            </div>

            {/* Conversation Messages Container */}
            <div style={{ flex: '1 1 auto', display: 'flex', flexDirection: 'column', padding: '24px 0 32px 0' }}>
                {messages.length === 0 ? (
                    <div style={{ textAlign: 'center', margin: 'auto 0', display: 'flex', flexDirection: 'column', alignItems: 'center', gap: '16px', padding: '48px 20px' }}>
                        <div style={{ width: 52, height: 52, borderRadius: '50%', background: 'var(--accent-container)', color: 'var(--accent)', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
                            <Sparkles size={26} />
                        </div>
                        <h2 style={{ fontSize: '1.45rem', fontWeight: 700, margin: 0, color: 'var(--ink-primary)' }}>
                            How can I help with {user.organization || (isPharmacy ? 'Rehman Pharmacy' : 'Gul Store')} today?
                        </h2>
                        <p style={{ color: 'var(--ink-secondary)', maxWidth: 520, margin: 0, fontSize: '0.92rem' }}>
                            {isPharmacy
                                ? 'Ask anything about medicine expiry dates, daily sales totals, low stock items, or supplier payments in plain English or Roman Urdu.'
                                : 'Ask anything about orders, products, fulfillment, refunds, or customer metrics in plain English or Roman Urdu.'}
                        </p>

                        {/* Starter Prompt Cards */}
                        <div style={{ display: 'flex', flexDirection: 'column', gap: '8px', width: '100%', maxWidth: 480, marginTop: '12px' }}>
                            {starterPrompts.map((p, i) => (
                                <button
                                    key={i}
                                    type="button"
                                    onClick={() => handlePromptClick(p)}
                                    style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', padding: '12px 18px', borderRadius: '12px', border: '1px solid var(--border-light)', background: 'var(--surface)', fontSize: '0.88rem', fontWeight: 500, color: 'var(--ink-primary)', textAlign: 'left', cursor: 'pointer', transition: 'all 0.15s ease' }}
                                >
                                    <span>{p}</span>
                                    <ArrowRight size={15} color="var(--accent)" />
                                </button>
                            ))}
                        </div>
                    </div>
                ) : (
                    <div className="lite-messages-list" style={{ display: 'flex', flexDirection: 'column', gap: '16px', width: '100%' }}>
                        {messages.map((msg, idx) => (
                            <MessageBubble
                                key={msg.id || idx}
                                msg={msg}
                                isLatest={idx === messages.length - 1}
                            />
                        ))}

                        {showTyping && (
                            <div style={{ padding: '8px 0' }}>
                                <TypingIndicator />
                            </div>
                        )}
                    </div>
                )}
                <div ref={messagesEndRef} />
            </div>

            {/* Pinned Floating Composer at bottom of page — Absolutely NO green shadow */}
            <div
                className="lite-chat-composer"
                style={{
                    position: 'sticky',
                    bottom: 16,
                    width: '100%',
                    background: 'var(--surface)',
                    borderRadius: '9999px',
                    border: '1px solid var(--border-light)',
                    boxShadow: '0 4px 18px rgba(0, 0, 0, 0.05)',
                    padding: '6px 10px 6px 20px',
                    display: 'flex',
                    alignItems: 'center',
                    gap: '10px',
                    zIndex: 10
                }}
            >
                <input
                    ref={inputRef}
                    type="text"
                    value={input}
                    onChange={e => setInput(e.target.value)}
                    onKeyDown={e => {
                        if (e.key === 'Enter' && !e.shiftKey) {
                            e.preventDefault();
                            handleFormSubmit();
                        }
                    }}
                    placeholder={isPharmacy ? "Ask about medicine expiry, sales, stock, or bills (English or Roman Urdu)..." : "Ask about orders, products, refunds, or dispatch..."}
                    className="lite-chat-input"
                    style={{
                        flex: 1,
                        border: 'none',
                        outline: 'none',
                        boxShadow: 'none',
                        background: 'transparent',
                        fontSize: '0.94rem',
                        color: 'var(--ink-primary)'
                    }}
                    disabled={isLoading || isGenerating}
                />

                <button
                    type="button"
                    onClick={() => handleFormSubmit()}
                    disabled={!input.trim() || isLoading || isGenerating}
                    style={{
                        width: 40,
                        height: 40,
                        borderRadius: '50%',
                        background: input.trim() && !isGenerating ? 'var(--accent, #0f9d58)' : 'var(--surface-subtle)',
                        color: input.trim() && !isGenerating ? '#ffffff' : 'var(--ink-tertiary)',
                        border: 'none',
                        cursor: input.trim() && !isGenerating ? 'pointer' : 'default',
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'center',
                        transition: 'all 0.15s ease'
                    }}
                >
                    {isGenerating ? <RefreshCw size={17} className="animate-spin" /> : <Send size={17} />}
                </button>
            </div>

            {/* Past Chats Modal Popup */}
            {isPastChatsOpen && (
                <div
                    className="modal-backdrop"
                    onClick={() => setIsPastChatsOpen(false)}
                    style={{
                        position: 'fixed',
                        inset: 0,
                        background: 'rgba(0, 0, 0, 0.45)',
                        backdropFilter: 'blur(3px)',
                        zIndex: 100,
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'center',
                        padding: '20px'
                    }}
                >
                    <div
                        className="past-chats-modal card"
                        onClick={e => e.stopPropagation()}
                        style={{
                            background: 'var(--surface)',
                            borderRadius: '20px',
                            width: '100%',
                            maxWidth: '540px',
                            boxShadow: 'var(--shadow-lg)',
                            border: '1px solid var(--border-light)',
                            display: 'flex',
                            flexDirection: 'column',
                            overflow: 'hidden',
                            maxHeight: '85vh'
                        }}
                    >
                        {/* Header */}
                        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', padding: '20px 24px 16px', borderBottom: '1px solid var(--border-light)' }}>
                            <h3 style={{ fontSize: '1.25rem', fontWeight: 700, margin: 0, color: 'var(--ink-primary)' }}>
                                Past chats
                            </h3>
                            <button
                                type="button"
                                onClick={() => setIsPastChatsOpen(false)}
                                style={{ background: 'transparent', border: 'none', color: 'var(--ink-secondary)', cursor: 'pointer', padding: 4 }}
                            >
                                <X size={18} />
                            </button>
                        </div>

                        {/* Search Filter if many sessions */}
                        {sessions.length > 4 && (
                            <div style={{ padding: '12px 20px 4px' }}>
                                <input
                                    type="text"
                                    value={searchQuery}
                                    onChange={e => setSearchQuery(e.target.value)}
                                    placeholder="Filter questions..."
                                    style={{
                                        width: '100%',
                                        padding: '8px 12px',
                                        borderRadius: '8px',
                                        border: '1px solid var(--border-light)',
                                        background: 'var(--surface-subtle)',
                                        fontSize: '0.86rem',
                                        color: 'var(--ink-primary)'
                                    }}
                                />
                            </div>
                        )}

                        {/* List */}
                        <div style={{ flex: 1, overflowY: 'auto', padding: '12px 16px', display: 'flex', flexDirection: 'column', gap: '8px' }}>
                            {isLoadingSessions ? (
                                <div style={{ padding: '36px', textAlign: 'center', color: 'var(--ink-secondary)' }}>
                                    <RefreshCw size={20} className="animate-spin" style={{ margin: '0 auto 8px' }} />
                                    <span>Loading past chats...</span>
                                </div>
                            ) : sessions.length === 0 ? (
                                <div style={{ padding: '36px 20px', textAlign: 'center', color: 'var(--ink-secondary)' }}>
                                    <p style={{ margin: 0, fontWeight: 500 }}>No past chats saved yet.</p>
                                    <p style={{ margin: '4px 0 0', fontSize: '0.84rem', color: 'var(--ink-tertiary)' }}>Ask questions to save chats automatically.</p>
                                </div>
                            ) : (
                                sessions
                                    .filter(s => !searchQuery || s.title?.toLowerCase().includes(searchQuery.toLowerCase()) || s.last_message?.toLowerCase().includes(searchQuery.toLowerCase()))
                                    .map(s => (
                                        <div
                                            key={s.id}
                                            style={{
                                                display: 'flex',
                                                alignItems: 'center',
                                                justifyContent: 'space-between',
                                                padding: '14px 18px',
                                                borderRadius: '12px',
                                                border: '1px solid var(--border-light)',
                                                background: s.id === sessionId ? 'var(--accent-container)' : 'var(--surface)',
                                                transition: 'background 0.15s ease'
                                            }}
                                        >
                                            <div style={{ flex: 1, minWidth: 0, marginRight: '16px' }}>
                                                <strong style={{ display: 'block', fontSize: '0.94rem', color: 'var(--ink-primary)', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                                                    {s.title || 'Untitled question'}
                                                </strong>
                                                <small style={{ fontSize: '0.78rem', color: 'var(--ink-secondary)', display: 'block', marginTop: '2px' }}>
                                                    {s.last_message || s.created_at || 'Saved question'}
                                                </small>
                                            </div>

                                            <button
                                                type="button"
                                                onClick={() => {
                                                    void handleResumeSession(s.id);
                                                    setIsPastChatsOpen(false);
                                                }}
                                                style={{
                                                    display: 'inline-flex',
                                                    alignItems: 'center',
                                                    gap: '6px',
                                                    padding: '6px 14px',
                                                    borderRadius: '8px',
                                                    border: 'none',
                                                    background: 'var(--accent, #0f9d58)',
                                                    color: '#ffffff',
                                                    fontWeight: 600,
                                                    fontSize: '0.82rem',
                                                    cursor: 'pointer',
                                                    flexShrink: 0
                                                }}
                                            >
                                                <ArrowRight size={13} />
                                                Open
                                            </button>
                                        </div>
                                    ))
                            )}
                        </div>

                        {/* Footer */}
                        <div style={{ padding: '14px 24px', borderTop: '1px solid var(--border-light)', display: 'flex', justifyContent: 'flex-end', background: 'var(--surface-subtle)' }}>
                            <button
                                type="button"
                                onClick={() => setIsPastChatsOpen(false)}
                                style={{
                                    display: 'inline-flex',
                                    alignItems: 'center',
                                    gap: '6px',
                                    padding: '8px 18px',
                                    borderRadius: '10px',
                                    border: '1px solid var(--border-light)',
                                    background: 'var(--surface)',
                                    color: 'var(--ink-secondary)',
                                    fontWeight: 600,
                                    fontSize: '0.85rem',
                                    cursor: 'pointer'
                                }}
                            >
                                <X size={15} />
                                Close
                            </button>
                        </div>
                    </div>
                </div>
            )}
        </div>
    );
};

export default LiteChat;
