/**
 * Shared text helpers for voice input (caret-preserving draft insertion)
 * and read-aloud (plain-text cleaning + bounded segmentation).
 */

const URDU_SCRIPT_RE = /[\u0600-\u06FF\u0750-\u077F\uFB50-\uFDFF\uFE70-\uFEFF]/;
const STRONG_ROMAN_URDU = new Set([
    'hai', 'hain', 'hoon', 'hun', 'aap', 'mujhe', 'mera', 'meri', 'mere',
    'tumhein', 'tumhe', 'zyada', 'ziyada', 'sabse', 'batao', 'batayein', 'batain',
    'dawa', 'dawai', 'dawaiyan', 'bik', 'bikne', 'farokht', 'nahi', 'nahin', 'haan',
    'kya', 'kaun', 'kaunsi', 'kaunsa', 'kitni', 'kitna', 'kitne', 'samajh', 'raha',
    'rahi', 'rahe', 'mein', 'liye', 'wala', 'wali', 'sakta', 'sakti', 'hoga', 'hogi',
    'pehle', 'baad', 'aaj', 'kal', 'mahine', 'hafte', 'munafa', 'nuqsan', 'qeemat',
    'shukriya', 'salam', 'assalam', 'kaise', 'kaisa', 'kaisi', 'abhi', 'pichle',
    'agle', 'dinon', 'rupay', 'chahiye', 'karna', 'karein', 'karo', 'dikhao',
]);
const WEAK_ROMAN_URDU = new Set([
    'ka', 'ki', 'ke', 'ko', 'se', 'par', 'pe', 'aur', 'ya', 'lekin', 'jo', 'wo',
    'woh', 'ye', 'yeh', 'ek', 'sab', 'kam', 'kul', 'kar', 'ho', 'hi', 'bhi', 'tak',
]);

export function detectTextSpeechLang(text: string): 'ur' | 'en' {
    if (URDU_SCRIPT_RE.test(text || '')) return 'ur';
    const words = (text || '').toLowerCase().match(/[a-z]+/g) || [];
    let strong = 0;
    let weak = 0;
    for (const w of words) {
        if (STRONG_ROMAN_URDU.has(w)) strong++;
        else if (WEAK_ROMAN_URDU.has(w)) weak++;
    }
    if (strong >= 2 || (strong === 1 && (weak >= 1 || words.length <= 4))) {
        return 'ur';
    }
    return 'en';
}

/**
 * Insert a voice transcript into an existing composer draft at the saved caret range,
 * or append if caret indices are unavailable. Preserves surrounding text and adds
 * clean single-space separation so words never glue together.
 */
export function insertTranscriptAtCaret(
    currentDraft: string,
    transcript: string,
    caretStart: number | null | undefined,
    caretEnd: number | null | undefined
): { nextDraft: string; nextCaret: number } {
    const cleanInsert = (transcript || '').trim();
    if (!cleanInsert) {
        const pos = typeof caretEnd === 'number' ? caretEnd : currentDraft.length;
        return { nextDraft: currentDraft, nextCaret: pos };
    }

    const hasValidCaret =
        typeof caretStart === 'number' &&
        typeof caretEnd === 'number' &&
        !Number.isNaN(caretStart) &&
        !Number.isNaN(caretEnd) &&
        caretStart >= 0 &&
        caretEnd >= caretStart &&
        caretEnd <= currentDraft.length;

    const start = hasValidCaret ? caretStart! : currentDraft.length;
    const end = hasValidCaret ? caretEnd! : currentDraft.length;

    const before = currentDraft.slice(0, start);
    const after = currentDraft.slice(end);

    const needsLeadingSpace = before.length > 0 && !/\s$/.test(before);
    const needsTrailingSpace = after.length > 0 && !/^\s/.test(after);

    const prefix = needsLeadingSpace ? `${before} ` : before;
    const inserted = `${prefix}${cleanInsert}`;
    const nextDraft = needsTrailingSpace ? `${inserted} ${after}` : `${inserted}${after}`;

    return {
        nextDraft,
        nextCaret: inserted.length,
    };
}

/**
 * Clean a displayed assistant message into plain speakable text:
 * - Removes markdown syntax and link destinations.
 * - Preserves figures, units, dates, SKU/batch identifiers, and meaningful caveats.
 */
export function cleanDisplayedAnswerForSpeech(raw: string): string {
    if (!raw) return '';

    let text = raw
        .replace(/\r\n/g, '\n')
        .replace(/\r/g, '\n')
        .replace(/_Local V11 adapter test\s*·\s*no fallback model\s*·\s*read-only_/gi, '')
        .replace(/\[Experimental top10 LoRA\]/gi, '')
        .replace(/\*\(Generation stopped\)\*/gi, '')
        .replace(/```[a-zA-Z0-9_-]*\n?([\s\S]*?)```/g, (_, inner: string) => ` ${inner.trim()} `)
        .replace(/\[([^\]]+)\]\((?:https?:\/\/|file:\/\/|mailto:|\/)[^)]+\)/g, '$1')
        .replace(/(?:https?:\/\/|file:\/\/|www\.)\S+/gi, '');

    // Mirror MessageBubble's half-open date range normalization so spoken period matches displayed text
    text = text.replace(
        /Date range:\s*(\d{4}-\d{2}-\d{2})\s+(?:to before|se)\s+(\d{4}-\d{2}-\d{2})(?:\s+se pehle tak)?\s*\(Asia\/Karachi\)\.?/gi,
        (_, startStr: string, endExclusiveStr: string) => {
            const startDate = new Date(`${startStr}T00:00:00Z`);
            const endDate = new Date(`${endExclusiveStr}T00:00:00Z`);
            if (!Number.isNaN(startDate.getTime()) && !Number.isNaN(endDate.getTime())) {
                endDate.setUTCDate(endDate.getUTCDate() - 1);
                const endInclusive = endDate.toISOString().slice(0, 10);
                return startStr === endInclusive ? `Period: ${startStr}.` : `Period: ${startStr} to ${endInclusive}.`;
            }
            return `Period: ${startStr} to ${endExclusiveStr}.`;
        }
    );

    const lines = text.split('\n');
    const out: string[] = [];

    for (let i = 0; i < lines.length; i++) {
        let line = lines[i].trim();
        if (!line) continue;

        // Compact markdown tables into spoken header: value rows
        if (i + 1 < lines.length && line.includes('|') && /^\s*\|?\s*:?-{3,}[\s|:-]*$/.test(lines[i + 1].trim())) {
            const headers = line.replace(/^\|/, '').replace(/\|$/, '').split('|').map(h => h.trim());
            i += 2;
            while (i < lines.length && lines[i].includes('|')) {
                const cells = lines[i].trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map(c => c.trim());
                const pairs: string[] = [];
                cells.forEach((cell, idx) => {
                    if (!cell || cell === '—' || cell === '-' || cell === 'None' || cell === 'null') return;
                    const hdr = headers[idx] || '';
                    pairs.push(hdr ? `${hdr}: ${cell}` : cell);
                });
                if (pairs.length > 0) {
                    out.push(`${pairs.join(', ')}.`);
                }
                i++;
            }
            i--;
            continue;
        }

        line = line
            .replace(/^#{1,6}\s+/, '')
            .replace(/^>\s*/, '')
            .replace(/^[•\-*]\s+/, '')
            .replace(/\*\*([^*]+)\*\*/g, '$1')
            .replace(/__([^_]+)__/g, '$1')
            .replace(/(^|[^\w])\*([^*\n]+)\*(?=[^\w]|$)/g, '$1$2')
            .replace(/(^|[^\w])_([^_\n]+)_(?=[^\w]|$)/g, '$1$2')
            .replace(/`([^`]+)`/g, '$1')
            .replace(/\s·\s/g, ', ')
            .replace(/\s—\s/g, ', ')
            .replace(/\s\|\s/g, ', ')
            .replace(/\s+/g, ' ')
            .trim();

        if (line) {
            out.push(line);
        }
    }

    return out
        .join(' ')
        .replace(/\s+([.,!?;:])/g, '$1')
        .replace(/\.{2,}/g, '.')
        .replace(/\s+/g, ' ')
        .trim();
}

/**
 * Split cleaned answer text into bounded segments:
 * short first segment (~200 chars) for fast time-to-first-audio,
 * subsequent segments (~450 chars) synthesized on demand.
 */
export function segmentTextForSpeech(
    raw: string,
    firstMaxChars: number = 200,
    nextMaxChars: number = 450
): string[] {
    const cleaned = cleanDisplayedAnswerForSpeech(raw);
    if (!cleaned) return [];
    if (cleaned.length <= firstMaxChars) return [cleaned];

    const sentences = cleaned
        .split(/(?<=[.!?۔؟])\s+/)
        .map(s => s.trim())
        .filter(Boolean);

    const segments: string[] = [];
    let current = '';

    const getLimit = () => (segments.length === 0 ? firstMaxChars : nextMaxChars);

    for (const sentence of sentences) {
        const limit = getLimit();
        if (sentence.length > limit) {
            if (current) {
                segments.push(current);
                current = '';
            }
            const words = sentence.split(/\s+/);
            let piece = '';
            for (const w of words) {
                const pieceLimit = getLimit();
                if (piece && piece.length + 1 + w.length > pieceLimit) {
                    segments.push(piece);
                    piece = w;
                } else {
                    piece = piece ? `${piece} ${w}` : w;
                }
            }
            if (piece) current = piece;
            continue;
        }

        if (current && current.length + 1 + sentence.length > limit) {
            segments.push(current);
            current = sentence;
        } else {
            current = current ? `${current} ${sentence}` : sentence;
        }
    }

    if (current) {
        segments.push(current);
    }
    return segments;
}

/**
 * Prepare a concise spoken summary for hands-free Voice Mode:
 * - Preserves lead summary paragraphs and exact KPI figures.
 * - Avoids reading out large markdown tables (keeps at most 3 rows if there is no lead summary,
 *   and appends a brief cue that full details are visible on screen).
 */
export function extractSpokenSummaryForVoiceMode(raw: string): string {
    if (!raw) return '';
    const lang = detectTextSpeechLang(raw);
    const lines = raw.replace(/\r\n/g, '\n').replace(/\r/g, '\n').split('\n');

    const beforeTable: string[] = [];
    const tableBlocks: { headers: string[]; rows: string[][] }[] = [];
    const afterTable: string[] = [];
    let seenTable = false;

    for (let i = 0; i < lines.length; i++) {
        const line = lines[i].trim();
        if (i + 1 < lines.length && line.includes('|') && /^\s*\|?\s*:?-{3,}[\s|:-]*$/.test(lines[i + 1].trim())) {
            seenTable = true;
            const headers = line.replace(/^\|/, '').replace(/\|$/, '').split('|').map(h => h.trim());
            const rows: string[][] = [];
            i += 2;
            while (i < lines.length && lines[i].includes('|')) {
                const cells = lines[i].trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map(c => c.trim());
                if (cells.some(Boolean)) {
                    rows.push(cells);
                }
                i++;
            }
            i--;
            tableBlocks.push({ headers, rows });
            continue;
        }
        if (seenTable) {
            afterTable.push(lines[i]);
        } else {
            beforeTable.push(lines[i]);
        }
    }

    if (tableBlocks.length === 0) {
        return cleanDisplayedAnswerForSpeech(raw);
    }

    const totalTableRows = tableBlocks.reduce((sum, tb) => sum + tb.rows.length, 0);
    if (totalTableRows <= 3) {
        return cleanDisplayedAnswerForSpeech(raw);
    }

    const leadText = cleanDisplayedAnswerForSpeech(beforeTable.join('\n'));
    const tailText = cleanDisplayedAnswerForSpeech(afterTable.join('\n'));
    const screenCue =
        lang === 'ur'
            ? 'Baqi tafseel screen par table mein dikha di gayi hai.'
            : 'The full table is shown on screen.';

    if (leadText.length >= 25) {
        return [leadText, screenCue].join(' ').trim();
    }

    // No substantial lead summary: speak the top 3 rows cleanly, then point to screen
    const firstTable = tableBlocks[0];
    const spokenRows = firstTable.rows.slice(0, 3).map(row => {
        const pairs: string[] = [];
        row.forEach((cell, idx) => {
            if (!cell || cell === '—' || cell === '-' || cell === 'None' || cell === 'null') return;
            const hdr = firstTable.headers[idx] || '';
            pairs.push(hdr ? `${hdr}: ${cell}` : cell);
        });
        return pairs.length > 0 ? `${pairs.join(', ')}.` : '';
    }).filter(Boolean);

    return [leadText, ...spokenRows, tailText, screenCue].filter(Boolean).join(' ').trim();
}

/**
 * Pull complete speakable sentences from an incremental streaming text buffer.
 * Returns { ready, remainder } so TTS can begin before the LLM finishes streaming.
 */
export function extractReadySpeechSentences(
    buffer: string,
    flushAll: boolean = false,
    minChunkChars: number = 40,
    maxChunkChars: number = 220
): { ready: string[]; remainder: string } {
    if (!buffer) return { ready: [], remainder: '' };

    // If a markdown table is actively streaming, wait until flushAll so we can summarize it concisely
    if (!flushAll && /\|[^\n]+\|\n\s*\|?\s*:?-{3,}/.test(buffer)) {
        return { ready: [], remainder: buffer };
    }

    if (flushAll) {
        const summary = extractSpokenSummaryForVoiceMode(buffer);
        if (!summary) return { ready: [], remainder: '' };
        return { ready: segmentTextForSpeech(summary, 200, 450), remainder: '' };
    }

    const ready: string[] = [];
    let working = buffer;

    while (working.length >= minChunkChars) {
        // Look for sentence boundary (. ! ? ۔ ؟ followed by whitespace, or paragraph break)
        const boundaryMatch = working.match(/^(.*?[.!?۔؟])(?:\s+|\n|$)|^(.*?\n\n)/s);
        if (boundaryMatch) {
            const rawPiece = boundaryMatch[0];
            if (rawPiece.trim().length >= minChunkChars) {
                const cleaned = cleanDisplayedAnswerForSpeech(rawPiece);
                if (cleaned) ready.push(cleaned);
                working = working.slice(rawPiece.length);
                continue;
            }
        }
        // Fallback if a long sentence exceeds maxChunkChars without punctuation
        if (working.length >= maxChunkChars) {
            const slice = working.slice(0, maxChunkChars);
            const lastSpace = slice.lastIndexOf(' ');
            const cutIdx = lastSpace >= minChunkChars ? lastSpace : maxChunkChars;
            const rawPiece = working.slice(0, cutIdx);
            const cleaned = cleanDisplayedAnswerForSpeech(rawPiece);
            if (cleaned) ready.push(cleaned);
            working = working.slice(cutIdx).trimStart();
            continue;
        }
        break;
    }

    return { ready, remainder: working };
}
