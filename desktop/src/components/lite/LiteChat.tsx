import React, { useRef, useEffect, useState, useMemo } from 'react';
import { useLocation, useSearchParams } from 'react-router-dom';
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
    FileSpreadsheet,
    Files,
    Square,
    Trash2
} from 'lucide-react';
import { useUser } from '../../context/UserContext';
import { useChat, findMatchingFileIds } from '../../context/ChatContext';
import { useFilePath } from '../../context/FileContext';
import { apiFetch } from '../../utils/api';
import { MessageBubble } from '../chat/MessageBubble';
import { TypingIndicator } from '../chat/TypingIndicator';
import { getCustomDbGroups, type CustomDbGroup } from '../../utils/dbGroups';
import { useSpeech } from '../../context/SpeechContext';
import { insertTranscriptAtCaret } from '../../utils/speechText';
import { VoiceRecordControls, VoiceStatusBanner } from '../chat/VoiceControls';
import { VoiceModeDock } from '../chat/VoiceModeDock';

export const LiteChat: React.FC = () => {
    const { user, openSettings, setDomain } = useUser();
    const { activePath } = useFilePath();
    const isPharmacy = user.domain === 'pharmacy';
    const isEcommerce = user.domain === 'ecommerce';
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
        inferenceMode,
        onlineProviderLabel,
        onlineModel,
        fetchSources,
        fetchSessions,
        handleResumeSession,
        handleDeleteSession,
        handleClearAllSessions,
        handleSend,
        handleStopGeneration,
        handleNewChat
    } = useChat();

    const location = useLocation();
    const [searchParams] = useSearchParams();
    const lastAppliedNavKey = useRef<string | null>(null);

    const [isSourceMenuOpen, setIsSourceMenuOpen] = useState(false);
    const [isPastChatsOpen, setIsPastChatsOpen] = useState(false);
    const [searchQuery, setSearchQuery] = useState('');
    const [confirmDeleteChatId, setConfirmDeleteChatId] = useState<string | null>(null);

    const { startRecording, recordingStatus, cancelRecording, voiceModeState } = useSpeech();

    const messagesEndRef = useRef<HTMLDivElement>(null);
    const inputRef = useRef<HTMLInputElement>(null);
    const sourceMenuRef = useRef<HTMLDivElement>(null);
    const inputValueRef = useRef<string>(input);
    const savedCaretRef = useRef<{ start: number | null; end: number | null }>({ start: null, end: null });

    useEffect(() => {
        inputValueRef.current = input;
    }, [input]);

    const captureCaret = () => {
        const el = inputRef.current;
        if (el && typeof el.selectionStart === 'number' && typeof el.selectionEnd === 'number') {
            savedCaretRef.current = { start: el.selectionStart, end: el.selectionEnd };
        }
    };

    const handleStartVoice = () => {
        captureCaret();
        void startRecording(transcript => {
            const currentDraft = inputValueRef.current;
            const { nextDraft, nextCaret } = insertTranscriptAtCaret(
                currentDraft,
                transcript,
                savedCaretRef.current.start,
                savedCaretRef.current.end
            );
            inputValueRef.current = nextDraft;
            setInput(nextDraft);
            savedCaretRef.current = { start: nextCaret, end: nextCaret };
            requestAnimationFrame(() => {
                const el = inputRef.current;
                if (el) {
                    el.focus();
                    try {
                        el.setSelectionRange(nextCaret, nextCaret);
                    } catch {}
                }
            });
        });
    };

    // Auto-scroll to bottom as new messages stream in
    useEffect(() => {
        messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' });
    }, [messages, isGenerating, isLoading]);

    // Focus input on load and refresh sources
    useEffect(() => {
        inputRef.current?.focus();
        void fetchSources();
    }, [user.domain]);

    // Handle deep-link navigation from Upload/Connect/Dashboard matching Pro Chatbot
    useEffect(() => {
        const state = (location.state as any) || {};
        const navTarget = {
            fileId: state.fileId || searchParams.get('fileId') || searchParams.get('file_id'),
            filePath: state.filePath || searchParams.get('filePath') || searchParams.get('file_path'),
            fileName: state.fileName || searchParams.get('fileName') || searchParams.get('file_name'),
            tableName: state.tableName || searchParams.get('table') || searchParams.get('table_name'),
            groupName: state.groupName,
            dbName: state.dbName || searchParams.get('db') || searchParams.get('database'),
            domain: state.domain || searchParams.get('domain'),
        };
        const hasTarget = Boolean(
            navTarget.fileId || navTarget.filePath || navTarget.fileName || navTarget.tableName || navTarget.dbName
        );
        if (!hasTarget) return;
        if (navTarget.domain && navTarget.domain !== user.domain) {
            setDomain(navTarget.domain as any);
        }
        if (lastAppliedNavKey.current === location.key) return;
        if (availableFiles.length > 0) {
            const matched = findMatchingFileIds(availableFiles, navTarget);
            if (matched.length > 0) {
                lastAppliedNavKey.current = location.key;
                handleNewChat(matched);
                setTimeout(() => inputRef.current?.focus(), 100);
            }
        }
    }, [location.key, location.state, searchParams, availableFiles, user.domain, setDomain, handleNewChat]);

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
    const { wholeDbGroups, standaloneFiles } = useMemo(() => {
        const wholeDbGroups: Record<string, typeof availableFiles> = {};
        const standaloneFiles: typeof availableFiles = [];

        availableFiles.forEach(f => {
            if (f.source_type === 'database' || f.group_name) {
                const grp = f.group_name || 'Database';
                if (!wholeDbGroups[grp]) wholeDbGroups[grp] = [];
                wholeDbGroups[grp].push(f);
            } else {
                standaloneFiles.push(f);
            }
        });

        return { wholeDbGroups, standaloneFiles };
    }, [availableFiles]);

    // Compute friendly label for current source selection
    const activeSourceName = useMemo(() => {
        if (selectedFileIds.length === 0) {
            return user.domain === 'ecommerce' ? 'Select an e-commerce source' : 'All Knowledge Base';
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

    const [commerceStarterPrompts, setCommerceStarterPrompts] = useState<string[]>([]);

    useEffect(() => {
        if (user.domain !== 'ecommerce' || selectedFileIds.length === 0) {
            setCommerceStarterPrompts([]);
            return;
        }
        let cancelled = false;
        const params = new URLSearchParams({ domain: 'ecommerce' });
        selectedFileIds.forEach(id => params.append('file_ids', id));
        apiFetch(`/api/chat/suggestions?${params.toString()}`)
            .then(res => (res.ok ? res.json() : null))
            .then(data => {
                if (!cancelled && data && Array.isArray(data.suggestions)) {
                    setCommerceStarterPrompts(data.suggestions);
                }
            })
            .catch(() => {
                if (!cancelled) setCommerceStarterPrompts([]);
            });
        return () => {
            cancelled = true;
        };
    }, [user.domain, selectedFileIds]);

    const starterPrompts = isPharmacy
        ? [
            'Which medicines expire in the next 30 days?',
            'How much did we sell last week?',
            'Kaunsi dawa ka stock kam hai?'
        ]
        : user.domain === 'finance'
            ? [
                'What is our total revenue, expenses, and EBITDA?',
                'Are there any duplicate invoices in the ledger?',
                'Break down operating expenses by category.'
            ]
            : commerceStarterPrompts;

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
        <div className="lite-chat-layout" style={{ display: 'flex', flexDirection: 'column', width: '100%', height: '100%', minHeight: 0, flex: 1, boxSizing: 'border-box' }}>
            <div style={{ width: '100%', maxWidth: 960, margin: '0 auto', padding: '18px 32px 0', boxSizing: 'border-box', flexShrink: 0 }}>
            {!chatModelReady && inferenceMode !== 'online' && (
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
                        fontSize: 'var(--text-size-control)',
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
                            fontSize: 'var(--text-size-label)',
                            cursor: 'pointer',
                        }}
                    >
                        Set Up Model
                    </button>
                </div>
            )}
            {inferenceMode === 'online' && (
                <div
                    style={{
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'space-between',
                        gap: '10px',
                        padding: '8px 14px',
                        marginBottom: '10px',
                        borderRadius: '10px',
                        border: '1px solid rgba(16, 185, 129, 0.3)',
                        background: 'rgba(16, 185, 129, 0.08)',
                        fontSize: 'var(--text-size-label)',
                        color: 'var(--ink-primary)',
                    }}
                >
                    <span>
                        <strong>Online Cloud AI Active:</strong> {onlineProviderLabel}
                        {onlineModel ? ` (${onlineModel})` : ''}
                    </span>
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
                            fontSize: 'var(--text-size-control)',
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
                            {/* Option 1: Entire Knowledge Base (hidden in e-commerce where explicit scope is required) */}
                            {!isEcommerce && (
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
                                        fontSize: 'var(--text-size-control)',
                                        cursor: 'pointer'
                                    }}
                                >
                                    <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                                        <Files size={16} color="var(--accent, #0f9d58)" />
                                        <div>
                                            <div>All Knowledge Base</div>
                                            <small style={{ color: 'var(--ink-secondary)', fontSize: 'var(--text-size-meta)' }}>Query all connected sources</small>
                                        </div>
                                    </div>
                                    {selectedFileIds.length === 0 && <Check size={15} color="var(--accent, #0f9d58)" />}
                                </button>
                            )}

                            {/* Section: Custom Database Groups */}
                            {customDbGroups.length > 0 && (
                                <div style={{ borderTop: '1px solid var(--border-light)', marginTop: '6px', paddingTop: '6px' }}>
                                    <div style={{ padding: '6px 18px 4px', fontSize: 'var(--text-size-meta)', fontWeight: 700, textTransform: 'uppercase', color: 'var(--ink-tertiary)', letterSpacing: '0.04em' }}>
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
                                                    fontSize: 'var(--text-size-control)',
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
                                    <div style={{ padding: '6px 18px 4px', fontSize: 'var(--text-size-meta)', fontWeight: 700, textTransform: 'uppercase', color: 'var(--ink-tertiary)', letterSpacing: '0.04em' }}>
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
                                                    fontSize: 'var(--text-size-control)',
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

                            {/* Section: Standalone Uploaded Files (Excel / CSV) */}
                            {standaloneFiles.length > 0 && (
                                <div style={{ borderTop: '1px solid var(--border-light)', marginTop: '6px', paddingTop: '6px' }}>
                                    <div style={{ padding: '6px 18px 4px', fontSize: 'var(--text-size-meta)', fontWeight: 700, textTransform: 'uppercase', color: 'var(--ink-tertiary)', letterSpacing: '0.04em' }}>
                                        {isEcommerce ? 'Store Exports (Select One or More)' : 'Spreadsheets & CSV Files'}
                                    </div>
                                    {standaloneFiles.map(fl => {
                                        const isSelected = isEcommerce
                                            ? selectedFileIds.includes(fl.file_id)
                                            : selectedFileIds.length === 1 && selectedFileIds[0] === fl.file_id;
                                        return (
                                            <button
                                                key={fl.file_id}
                                                type="button"
                                                onClick={() => {
                                                    if (isEcommerce) {
                                                        setSelectedFileIds(prev =>
                                                            prev.includes(fl.file_id)
                                                                ? prev.filter(id => id !== fl.file_id)
                                                                : [...prev, fl.file_id]
                                                        );
                                                    } else {
                                                        setSelectedFileIds([fl.file_id]);
                                                        setIsSourceMenuOpen(false);
                                                    }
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
                                                    fontSize: 'var(--text-size-control)',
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
                            fontSize: 'var(--text-size-control)',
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
                            fontSize: 'var(--text-size-control)',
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
            </div>

            {/* Conversation Messages Container (full-width scrollport so scrollbar sits at the right edge) */}
            <div className="lite-chat-messages">
                <div style={{ maxWidth: 960, margin: '0 auto', width: '100%', minHeight: '100%', display: 'flex', flexDirection: 'column', padding: '20px 32px', boxSizing: 'border-box' }}>
                {messages.length === 0 ? (
                    <div style={{ textAlign: 'center', margin: 'auto 0', display: 'flex', flexDirection: 'column', alignItems: 'center', gap: '16px', padding: '48px 20px' }}>
                        <div style={{ width: 52, height: 52, borderRadius: '50%', background: 'var(--accent-container)', color: 'var(--accent)', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
                            <Sparkles size={26} />
                        </div>
                        <h2 style={{ fontSize: '1.45rem', fontWeight: 700, margin: 0, color: 'var(--ink-primary)' }}>
                            How can I help with {user.organization || (isPharmacy ? 'Rehman Pharmacy' : 'Gul Store')} today?
                        </h2>
                        <p style={{ color: 'var(--ink-secondary)', maxWidth: 520, margin: 0, fontSize: 'var(--text-size-body)' }}>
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
                                    style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', padding: '12px 18px', borderRadius: '12px', border: '1px solid var(--border-light)', background: 'var(--surface)', fontSize: 'var(--text-size-control)', fontWeight: 500, color: 'var(--ink-primary)', textAlign: 'left', cursor: 'pointer', transition: 'all 0.15s ease' }}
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
                                isStreaming={idx === messages.length - 1 && (isLoading || isGenerating)}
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
            </div>

            {/* Pinned Composer at bottom outside the scroll region */}
            <div
                style={{
                    flexShrink: 0,
                    width: '100%',
                    padding: '10px 32px 16px',
                    boxSizing: 'border-box',
                    background: 'var(--primary-bg)',
                }}
            >
                <div style={{ maxWidth: 960, margin: '0 auto', width: '100%' }}>
                {voiceModeState !== 'off' ? (
                    <VoiceModeDock variant="lite" />
                ) : (
                <>
                <VoiceStatusBanner variant="lite" />
                <div
                    className="lite-chat-composer"
                    style={{
                        width: '100%',
                        background: 'var(--surface)',
                        borderRadius: '9999px',
                        border: '1px solid var(--border-light)',
                        boxShadow: '0 4px 18px rgba(0, 0, 0, 0.05)',
                        padding: '6px 10px 6px 20px',
                        display: 'flex',
                        alignItems: 'center',
                        gap: '10px',
                    }}
                >
                    <input
                        ref={inputRef}
                        type="text"
                        value={input}
                        onChange={e => {
                            inputValueRef.current = e.target.value;
                            setInput(e.target.value);
                            captureCaret();
                        }}
                        onSelect={captureCaret}
                        onClick={captureCaret}
                        onKeyUp={captureCaret}
                        onBlur={captureCaret}
                        onKeyDown={e => {
                            if (e.key === 'Escape' && recordingStatus !== 'idle') {
                                e.preventDefault();
                                cancelRecording();
                                return;
                            }
                            if (e.key === 'Enter' && !e.shiftKey) {
                                e.preventDefault();
                                handleFormSubmit();
                            }
                        }}
                        placeholder={
                            isPharmacy
                                ? "Ask about medicine expiry, sales, stock, or bills (English or Roman Urdu)..."
                                : user.domain === 'finance'
                                    ? "Ask about Tally ledgers, invoices, expenses, EBITDA, or duplicate bills..."
                                    : "Ask about orders, products, refunds, or dispatch..."
                        }
                        className="lite-chat-input"
                        style={{
                            flex: 1,
                            minWidth: 0,
                            border: 'none',
                            outline: 'none',
                            boxShadow: 'none',
                            background: 'transparent',
                            fontSize: 'var(--text-size-conversation)',
                            color: 'var(--ink-primary)'
                        }}
                        disabled={isLoading || isGenerating}
                    />

                    <VoiceRecordControls
                        onStartRequest={handleStartVoice}
                        disabled={isLoading || isGenerating}
                        variant="lite"
                    />

                    {isGenerating || isLoading ? (
                        <button
                            type="button"
                            onClick={() => handleStopGeneration()}
                            title="Stop answering"
                            aria-label="Stop answering"
                            style={{
                                height: 40,
                                padding: '0 14px',
                                borderRadius: '9999px',
                                background: 'var(--google-red-bg, rgba(217, 48, 37, 0.1))',
                                color: 'var(--google-red, #d93025)',
                                border: '1px solid var(--google-red-border, rgba(217, 48, 37, 0.35))',
                                cursor: 'pointer',
                                display: 'inline-flex',
                                alignItems: 'center',
                                gap: '6px',
                                fontWeight: 600,
                                fontSize: 'var(--text-size-control)',
                                transition: 'all 0.15s ease'
                            }}
                        >
                            <Square size={13} fill="currentColor" />
                            <span>Stop</span>
                        </button>
                    ) : (
                        <button
                            type="button"
                            onClick={() => handleFormSubmit()}
                            disabled={!input.trim()}
                            title="Send question"
                            aria-label="Send question"
                            style={{
                                width: 40,
                                height: 40,
                                borderRadius: '50%',
                                background: input.trim() ? 'var(--accent, #0f9d58)' : 'var(--surface-subtle)',
                                color: input.trim() ? '#ffffff' : 'var(--ink-tertiary)',
                                border: 'none',
                                cursor: input.trim() ? 'pointer' : 'default',
                                display: 'flex',
                                alignItems: 'center',
                                justifyContent: 'center',
                                transition: 'all 0.15s ease'
                            }}
                        >
                            <Send size={17} />
                        </button>
                    )}
                </div>
                </>
                )}
                </div>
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
                                        fontSize: 'var(--text-size-control)',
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
                                    <p style={{ margin: '4px 0 0', fontSize: 'var(--text-size-control)', color: 'var(--ink-tertiary)' }}>Ask questions to save chats automatically.</p>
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
                                                <strong style={{ display: 'block', fontSize: 'var(--text-size-body)', color: 'var(--ink-primary)', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                                                    {s.title || 'Untitled question'}
                                                </strong>
                                                <small style={{ fontSize: 'var(--text-size-label)', color: 'var(--ink-secondary)', display: 'block', marginTop: '2px' }}>
                                                    {s.last_message || s.created_at || 'Saved question'}
                                                </small>
                                            </div>

                                            <div style={{ display: 'inline-flex', alignItems: 'center', gap: '8px', flexShrink: 0 }}>
                                                {confirmDeleteChatId === s.id ? (
                                                    <>
                                                        <button
                                                            type="button"
                                                            onClick={() => {
                                                                void handleDeleteSession(s.id);
                                                                setConfirmDeleteChatId(null);
                                                            }}
                                                            style={{
                                                                padding: '6px 10px',
                                                                borderRadius: '8px',
                                                                border: 'none',
                                                                background: 'var(--google-red, #d93025)',
                                                                color: '#ffffff',
                                                                fontWeight: 600,
                                                                fontSize: 'var(--text-size-label)',
                                                                cursor: 'pointer'
                                                            }}
                                                        >
                                                            Yes, delete
                                                        </button>
                                                        <button
                                                            type="button"
                                                            onClick={() => setConfirmDeleteChatId(null)}
                                                            style={{
                                                                padding: '6px 10px',
                                                                borderRadius: '8px',
                                                                border: '1px solid var(--border-light)',
                                                                background: 'var(--surface)',
                                                                color: 'var(--ink-secondary)',
                                                                fontWeight: 600,
                                                                fontSize: 'var(--text-size-label)',
                                                                cursor: 'pointer'
                                                            }}
                                                        >
                                                            Cancel
                                                        </button>
                                                    </>
                                                ) : (
                                                    <>
                                                        <button
                                                            type="button"
                                                            onClick={() => setConfirmDeleteChatId(s.id)}
                                                            title="Delete this chat"
                                                            aria-label="Delete this chat"
                                                            style={{
                                                                padding: '6px 8px',
                                                                borderRadius: '8px',
                                                                border: '1px solid var(--border-light)',
                                                                background: 'var(--surface)',
                                                                color: 'var(--google-red, #d93025)',
                                                                cursor: 'pointer',
                                                                display: 'inline-flex',
                                                                alignItems: 'center'
                                                            }}
                                                        >
                                                            <Trash2 size={14} />
                                                        </button>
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
                                                                fontSize: 'var(--text-size-label)',
                                                                cursor: 'pointer'
                                                            }}
                                                        >
                                                            <ArrowRight size={13} />
                                                            Open
                                                        </button>
                                                    </>
                                                )}
                                            </div>
                                        </div>
                                    ))
                            )}
                        </div>

                        {/* Footer */}
                        <div style={{ padding: '14px 24px', borderTop: '1px solid var(--border-light)', display: 'flex', justifyContent: 'space-between', alignItems: 'center', background: 'var(--surface-subtle)' }}>
                            {sessions.length > 0 ? (
                                <button
                                    type="button"
                                    onClick={() => {
                                        if (window.confirm('Delete all saved past chats? This cannot be undone.')) {
                                            void handleClearAllSessions();
                                        }
                                    }}
                                    style={{
                                        display: 'inline-flex',
                                        alignItems: 'center',
                                        gap: '6px',
                                        padding: '7px 14px',
                                        borderRadius: '10px',
                                        border: '1px solid var(--border-light)',
                                        background: 'var(--surface)',
                                        color: 'var(--google-red, #d93025)',
                                        fontWeight: 600,
                                        fontSize: 'var(--text-size-label)',
                                        cursor: 'pointer'
                                    }}
                                >
                                    <Trash2 size={14} />
                                    Clear all chats
                                </button>
                            ) : <span />}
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
                                    fontSize: 'var(--text-size-control)',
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
