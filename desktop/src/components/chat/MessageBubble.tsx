import React, { useState } from 'react';
import { Bot, AlertCircle, FileText, ChevronDown, Volume2, Square, Loader2, RotateCcw } from 'lucide-react';
import { useSpeech } from '../../context/SpeechContext';
import { ForecastChart, type ForecastChartData } from './ForecastChart';

interface Message {
    id: string;
    role: 'user' | 'assistant' | 'error';
    content: string;
    route?: string;
    sources?: { source_file: string; source_row?: number | null; label: string }[];
    timing?: number;
}

export const MessageBubble = React.memo<{ msg: Message; isLatest: boolean; isStreaming?: boolean }>(({ msg, isLatest, isStreaming = false }) => {
    const [isSourcesOpen, setIsSourcesOpen] = useState(false);
    const { playback, readAloud, stopPlayback, retryPlayback } = useSpeech();
    const hasSources = Boolean(msg.sources && msg.sources.length > 0);
    const canReadAloud = msg.role === 'assistant' && !isStreaming && Boolean(msg.content && msg.content.trim().length > 0);
    const isThisMessage = playback.messageId === msg.id;
    const isLoadingAudio = isThisMessage && playback.status === 'loading';
    const isPlayingAudio = isThisMessage && playback.status === 'playing';
    const isPlaybackError = isThisMessage && playback.status === 'error';

    const renderInline = (text: string): React.ReactNode => {
        if (!text) return null;
        const parts = text.split(/(\*\*[^*]+\*\*|`[^`]+`)/g);
        return parts.map((part, i) => {
            if (part.startsWith('**') && part.endsWith('**') && part.length > 4) {
                return <strong key={i}>{part.slice(2, -2)}</strong>;
            }
            if (part.startsWith('`') && part.endsWith('`') && part.length > 2) {
                return <code key={i} className="inline-code">{part.slice(1, -1)}</code>;
            }
            return part;
        });
    };

    const cleanAndNormalizeContent = (raw: string): string => {
        let text = raw
            .replace(/_Local V11 adapter test\s*·\s*no fallback model\s*·\s*read-only_/gi, '')
            .replace(/\[Experimental top10 LoRA\]/gi, '')
            .replace(/\bCurrency is not independently verified from the source\./gi, '')
            .replace(/\bCurrency source se independently verify nahin hui\./gi, '')
            .replace(/\bDo not interpret this as a confirmed zero in business activity\./gi, '')
            .replace(/\bIsay activity ka confirmed zero na samjhein\./gi, '')
            .replace(/^\s*All recorded statuses are included; returns and cancellations are not net-adjusted\.\s*$/gim, '')
            .replace(/^\s*Tamam recorded statuses shamil hain; returns aur cancellations ki net adjustment nahin ki gayi\.\s*$/gim, '')
            .replace(/^\s*Main quantity and sub-items are separate; packs are not converted to tablets\.\s*$/gim, '')
            .replace(/^\s*Main quantity aur sub-items alag hain; packs ko tablets mein convert nahin kiya gaya\.\s*$/gim, '')
            .replace(/^\s*Records 0–0 of 0\.\s*$/gim, '');

        // Convert half-open Date range: YYYY-MM-DD to before YYYY-MM-DD (Asia/Karachi).
        text = text.replace(
            /Date range:\s*(\d{4}-\d{2}-\d{2})\s+(?:to before|se)\s+(\d{4}-\d{2}-\d{2})(?:\s+se pehle tak)?\s*\(Asia\/Karachi\)\.?/gi,
            (_, startStr: string, endExclusiveStr: string) => {
                const startDate = new Date(`${startStr}T00:00:00Z`);
                const endDate = new Date(`${endExclusiveStr}T00:00:00Z`);
                if (!isNaN(startDate.getTime()) && !isNaN(endDate.getTime())) {
                    endDate.setUTCDate(endDate.getUTCDate() - 1);
                    const endInclusive = endDate.toISOString().slice(0, 10);
                    if (startStr === endInclusive) {
                        return `Period: ${startStr}`;
                    }
                    return `Period: ${startStr} to ${endInclusive}`;
                }
                return `Period: ${startStr} to ${endExclusiveStr}`;
            }
        );

        // Fix integer counts formatted as floats e.g. "Invoice count: 138.0."
        text = text.replace(
            /^(\*{0,2}(?:Invoice count|Invoices ki tadaad|Unique customers|Distinct recorded customer IDs)\*{0,2}:\s*\*{0,2})(\d+)\.0\b\.?/gim,
            '$1$2'
        );

        // Clean trailing period after single-line metric values like "Recorded sales amount: 113,983.10."
        text = text.replace(
            /^((?:Recorded [a-z -]+|Invoice count|Invoices ki tadaad|Purchase orders [a-z ]+|Total [a-z ]+):\s*[\d,]+(?:\.\d+)?)\.$/gim,
            '$1'
        );

        // Break inline numbered options onto separate lines: "...? 1) First; 2) Second."
        text = text.replace(/([?:.])\s+(\d+\)\s+)/g, '$1\n$2');
        text = text.replace(/;\s+(\d+\)\s+)/g, '\n$1');

        // Normalize unseparated multi-table lists like "... Total amount For tbl_PurchaseHeader: - Date..."
        text = text
            .replace(/([^\n])\s+(For\s+[\w_]+:)/g, '$1\n\n$2')
            .split('\n')
            .map(line => line.includes('|') ? line : line.replace(/([^\n])\s+([•\-*]\s+)/g, '$1\n$2'))
            .join('\n');

        return text.replace(/\n{3,}/g, '\n\n').trim();
    };

    const isNumericCell = (val: string): boolean => {
        const cleaned = val.trim();
        return /^-?(?:(?:PKR|USD|EUR|GBP|AED|SAR|CAD|AUD|Rs\.?)\s*|[$€£]\s*)?[\d,]+(?:\.\d+)?%?$/i.test(cleaned);
    };

    const formatTableCell = (val: string, header: string): string => {
        const trimmed = val.trim();
        if (trimmed === 'None' || trimmed === 'null' || trimmed === '') return '—';
        if (/^-?\d+\.0$/.test(trimmed)) {
            const h = header.toLowerCase();
            if (h.includes('amount') || h.includes('raqam') || h.includes('price') || h.includes('total') || h.includes('balance') || h.includes('profit') || h.includes('value')) {
                const num = Number(trimmed);
                if (!isNaN(num)) return num.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
            }
            const intNum = parseInt(trimmed, 10);
            if (!isNaN(intNum)) return h.includes('id') ? String(intNum) : intNum.toLocaleString('en-US');
        }
        return trimmed;
    };

    const PRETTY_HEADERS: Record<string, string> = {
        product: 'Product',
        dawai: 'Dawai / Product',
        name: 'Product',
        product_id: 'Product ID',
        stock_record_id: 'Record ID',
        recorded_batch_number: 'Batch',
        batch: 'Batch',
        quantity_native: 'Quantity',
        recorded_quantity: 'Quantity',
        sub_items_native: 'Sub-Units',
        recorded_sub_quantity: 'Sub-Units',
        sub_quantity: 'Sub-Units',
        expiry_date: 'Expiry Date',
        expiry: 'Expiry Date',
        active_sales_days: 'Active Sales Days',
        recorded_stock: 'In Stock',
        native_unit: 'Unit',
        unit: 'Unit',
        sub_unit: 'Sub-Unit',
        purchase_id: 'Purchase ID',
        recorded_date: 'Date',
        recorded_amount: 'Amount',
        recorded_balance: 'Balance',
        shared_invoices: 'Shared Invoices',
        distinct_product_count: 'Unique Products',
    };

    const formatMessageText = (content: string) => {
        if (!content) return null;

        const normalized = cleanAndNormalizeContent(content);
        if (!normalized) return null;

        const blocks = normalized.split(/\n\n+/);

        return blocks.map((block, bIdx) => {
            const lines = block.split(/\n/).filter(l => l.trim().length > 0);
            if (lines.length === 0) return null;

            const trimmedBlock = block.trim();
            if (trimmedBlock.startsWith('```forecast-chart')) {
                const jsonBody = trimmedBlock
                    .replace(/^```forecast-chart\s*/i, '')
                    .replace(/\s*```$/, '')
                    .trim();
                try {
                    const parsed = JSON.parse(jsonBody) as ForecastChartData;
                    if (parsed && (Array.isArray(parsed.history) || Array.isArray(parsed.forecast))) {
                        return <ForecastChart key={bIdx} data={parsed} />;
                    }
                } catch {
                    return null;
                }
            }

            const isMarkdownTable = lines.length >= 2
                && lines[0].includes('|')
                && /^\s*\|?\s*:?-{3,}/.test(lines[1]);

            if (isMarkdownTable) {
                const cells = (line: string) => line.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map(cell => cell.trim());
                const rawHeaders = cells(lines[0]);
                const headers = rawHeaders.map(h => PRETTY_HEADERS[h.toLowerCase()] || h);
                const rows = lines.slice(2).filter(line => line.includes('|')).map(cells);
                const numericCols = headers.map((_, colIdx) =>
                    rows.length > 0 && rows.every(r => !r[colIdx] || r[colIdx] === '—' || isNumericCell(r[colIdx]))
                );

                return (
                    <div className="message-table-wrap" key={bIdx}>
                        <table className="message-table">
                            <thead>
                                <tr>
                                    {headers.map((header, index) => (
                                        <th key={index} className={numericCols[index] ? 'is-numeric' : ''}>
                                            {header}
                                        </th>
                                    ))}
                                </tr>
                            </thead>
                            <tbody>
                                {rows.map((row, rowIndex) => (
                                    <tr key={rowIndex}>
                                        {headers.map((hdr, cellIndex) => {
                                            const formatted = formatTableCell(row[cellIndex] ?? '', hdr);
                                            return (
                                                <td key={cellIndex} className={numericCols[cellIndex] ? 'is-numeric' : ''}>
                                                    {formatted}
                                                </td>
                                            );
                                        })}
                                    </tr>
                                ))}
                            </tbody>
                        </table>
                    </div>
                );
            }

            const isBulletList = lines.every(l => l.trim().startsWith('- ') || l.trim().startsWith('• ') || l.trim().startsWith('* '));

            if (isBulletList) {
                return (
                    <ul key={bIdx} className="message-bullet-list">
                        {lines.map((line, lIdx) => (
                            <li key={lIdx}>
                                {renderInline(line.replace(/^[•\-*]\s*/, '').trim())}
                            </li>
                        ))}
                    </ul>
                );
            }

            return (
                <div key={bIdx} className="message-block" style={{ marginBottom: bIdx < blocks.length - 1 ? '0.65rem' : 0 }}>
                    {lines.map((line, lIdx) => {
                        const trimmed = line.trim();

                        // Meta / Period / Pagination lines
                        if (/^(?:Period|Date range|Observed dates|Muddat|Tareekh|Available data range|Available invoice\/order dates in source|Source mein available invoice\/order dates|Showing (?:records|first)|Records \d+|Sirf pehli 100 rows|Kul \d+)/i.test(trimmed)) {
                            return (
                                <div key={lIdx} className="message-meta-line">
                                    {renderInline(trimmed)}
                                </div>
                            );
                        }

                        // Numbered option lines: "1) ..." or "1. ..."
                        const optionMatch = trimmed.match(/^(\d+)[).]\s+(.+)$/);
                        if (optionMatch) {
                            return (
                                <div key={lIdx} className="message-option-item">
                                    <span className="message-option-badge">{optionMatch[1]}</span>
                                    <span className="message-option-text">{renderInline(optionMatch[2])}</span>
                                </div>
                            );
                        }

                        // Option prompt helper line
                        if (/^(?:Please (?:choose|reply with) an option|Reply with \d|Option ka number|Jawab mein \d)/i.test(trimmed)) {
                            return (
                                <div key={lIdx} className="message-option-hint">
                                    {renderInline(trimmed)}
                                </div>
                            );
                        }

                        // Single KPI / Metric line e.g. "**Invoice Count:** 138" or "Invoice count: 138"
                        const kpiMatch = trimmed.match(/^(?:\*\*([^*:]+):\*\*|\*\*([^*:]+)\*\*:|([A-Za-z][A-Za-z0-9 /()-]{2,42}):)\s*(.+)$/);
                        if (kpiMatch && lines.length <= 2) {
                            const kpiLabel = (kpiMatch[1] || kpiMatch[2] || kpiMatch[3] || '').trim();
                            const kpiValue = kpiMatch[4].trim().replace(/\.$/, '');
                            if (
                                /^-?[\d,]+(?:\.\d+)?%?$/.test(kpiValue) ||
                                /^-?(?:(?:PKR|USD|EUR|GBP|AED|SAR|CAD|AUD|Rs\.?)\s*|[$€£]\s*)[\d,]+(?:\.\d+)?$/i.test(kpiValue) ||
                                /^(?:Yes|No|Haan|Nahin)$/i.test(kpiValue)
                            ) {
                                return (
                                    <div key={lIdx} className="message-kpi-card">
                                        <span className="message-kpi-label">{kpiLabel}</span>
                                        <span className="message-kpi-value">{kpiValue}</span>
                                    </div>
                                );
                            }
                        }

                        if (trimmed.startsWith('- ') || trimmed.startsWith('• ') || trimmed.startsWith('* ')) {
                            return (
                                <div key={lIdx} style={{ paddingLeft: '1.1rem', margin: '0.2rem 0' }}>
                                    • {renderInline(trimmed.replace(/^[•\-*]\s*/, ''))}
                                </div>
                            );
                        }

                        if (/^For\s+[\w_]+:/i.test(trimmed) || /^[\w_]+:$/i.test(trimmed) || /^\*\*[^*]+\*\*$/.test(trimmed)) {
                            return (
                                <div key={lIdx} className="message-section-title">
                                    {trimmed.replace(/\*\*/g, '')}
                                </div>
                            );
                        }

                        return (
                            <div key={lIdx} className="message-line">
                                {renderInline(trimmed)}
                            </div>
                        );
                    })}
                </div>
            );
        });
    };

    return (
        <div className={`message-wrapper ${msg.role} ${isLatest ? 'latest' : ''}`}>
            <div className="message-content">
                {msg.role !== 'user' && (
                    <div className={`avatar ${msg.role === 'error' ? 'error' : 'bot'}`}>
                        {msg.role === 'error' ? <AlertCircle size={16} /> : <Bot size={16} />}
                    </div>
                )}
                <div style={{ display: 'flex', flexDirection: 'column', alignItems: msg.role === 'user' ? 'flex-end' : 'flex-start', maxWidth: '100%', width: '100%' }}>
                    <div className="bubble">
                        {msg.role === 'user' ? msg.content : formatMessageText(msg.content)}
                    </div>
                    {(msg.route || hasSources || msg.timing !== undefined || canReadAloud) && (
                        <div className="reply-meta" style={{ display: 'flex', flexDirection: 'column', alignItems: 'flex-start', alignSelf: 'flex-start', marginTop: '8px', width: '100%' }}>
                            <div className="reply-meta-chips" style={{ display: 'flex', alignItems: 'center', justifyContent: 'flex-start', alignSelf: 'flex-start', gap: '8px', flexWrap: 'wrap' }}>
                                {msg.route && <span className="monospaced route-chip">{msg.route}</span>}
                                {msg.timing !== undefined && (
                                    <span className="monospaced timing-chip">{msg.timing}s</span>
                                )}
                                {canReadAloud && (
                                    isLoadingAudio || isPlayingAudio ? (
                                        <button
                                            type="button"
                                            className="read-aloud-btn is-active"
                                            onClick={stopPlayback}
                                            title="Stop reading aloud"
                                            aria-label="Stop reading aloud"
                                        >
                                            {isLoadingAudio ? (
                                                <Loader2 size={12} className="animate-spin" />
                                            ) : (
                                                <Square size={11} fill="currentColor" />
                                            )}
                                            <span>Stop reading</span>
                                        </button>
                                    ) : (
                                        <button
                                            type="button"
                                            className="read-aloud-btn"
                                            onClick={() => void readAloud(msg.id, msg.content.replace(/```forecast-chart[\s\S]*?```/gi, '').trim())}
                                            title="Read this response aloud offline"
                                            aria-label="Read aloud"
                                        >
                                            <Volume2 size={13} />
                                            <span>Read aloud</span>
                                        </button>
                                    )
                                )}
                                {hasSources && (
                                    <button 
                                        className={`sources-toggle-btn ${isSourcesOpen ? 'open' : ''}`}
                                        onClick={() => setIsSourcesOpen(!isSourcesOpen)}
                                        title={isSourcesOpen ? "Collapse source references" : "Show referenced source records"}
                                    >
                                        <FileText size={12} className="sources-btn-icon" />
                                        <span>
                                            {msg.sources!.length} {msg.sources!.length === 1 ? 'Reference' : 'References'}
                                        </span>
                                        <ChevronDown size={13} className={`chevron-icon ${isSourcesOpen ? 'rotated' : ''}`} />
                                    </button>
                                )}
                            </div>

                            {isPlaybackError && playback.error && (
                                <div className="read-aloud-error" role="alert">
                                    <AlertCircle size={13} />
                                    <span>{playback.error}</span>
                                    {playback.canRetry && (
                                        <button
                                            type="button"
                                            className="read-aloud-retry-btn"
                                            onClick={() => void retryPlayback()}
                                        >
                                            <RotateCcw size={11} />
                                            <span>Retry</span>
                                        </button>
                                    )}
                                </div>
                            )}

                            {hasSources && isSourcesOpen && (
                                <div className="sources-dropdown-list">
                                    {msg.sources!.map((s, idx) => {
                                        const hasSourceFile = s.source_file && s.source_file !== 'unknown' && !s.label?.includes(s.source_file);
                                        const displayText = hasSourceFile ? `${s.source_file} · ${s.label}` : (s.label || s.source_file || 'Record');
                                        return (
                                            <div 
                                                key={idx} 
                                                className="source-card" 
                                                title={`Dataset: ${s.source_file || 'N/A'}${s.source_row !== undefined && s.source_row !== null ? `, Row: #${s.source_row}` : ''}`}
                                            >
                                                <FileText size={12} className="icon" />
                                                <span className="monospaced">
                                                    {displayText}
                                                    {s.source_row !== undefined && s.source_row !== null && !displayText.includes(`row #${s.source_row}`) ? ` · row #${s.source_row}` : ''}
                                                </span>
                                            </div>
                                        );
                                    })}
                                </div>
                            )}
                        </div>
                    )}
                </div>
            </div>
        </div>
    );
});
