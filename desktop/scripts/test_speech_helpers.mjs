/**
 * Focused unit regression checks for frontend speech utilities:
 * - Caret-preserving draft insertion & append fallback
 * - Plain-text cleaning & bounded first-segment splitting for Read Aloud
 * - 16 kHz mono PCM WAV encoding & silence energy metrics
 */
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import ts from 'typescript';

const root = path.resolve(import.meta.dirname, '..');

function loadTsModule(relPath) {
    const abs = path.join(root, relPath);
    const src = fs.readFileSync(abs, 'utf8');
    const out = ts.transpileModule(src, {
        compilerOptions: {
            module: ts.ModuleKind.CommonJS,
            target: ts.ScriptTarget.ES2022,
        },
    });
    const mod = { exports: {} };
    const fn = new Function('exports', 'module', 'require', out.outputText);
    fn(mod.exports, mod, () => {
        throw new Error('Unexpected require');
    });
    return mod.exports;
}

const speechText = loadTsModule('src/utils/speechText.ts');
const audioCapture = loadTsModule('src/utils/audioCapture.ts');

// 1. Draft preservation & caret insertion
{
    // Empty draft
    const r0 = speechText.insertTranscriptAtCaret('', 'Which medicines expire in 30 days?', 0, 0);
    assert.equal(r0.nextDraft, 'Which medicines expire in 30 days?');
    assert.equal(r0.nextCaret, r0.nextDraft.length);

    // Caret in the middle of an existing draft
    const r1 = speechText.insertTranscriptAtCaret('Check stock for before 2026-12-31', 'Panadol 500mg batch B-204', 15, 15);
    assert.equal(r1.nextDraft, 'Check stock for Panadol 500mg batch B-204 before 2026-12-31');

    // Caret unavailable -> append cleanly preserving existing draft
    const r2 = speechText.insertTranscriptAtCaret('Show SKU-9910', 'quantity and expiry', null, null);
    assert.equal(r2.nextDraft, 'Show SKU-9910 quantity and expiry');

    // Preserves Urdu script, Latin text, and numerals verbatim
    const r3 = speechText.insertTranscriptAtCaret('Panadol 500mg ', 'کا اسٹاک کتنا ہے؟', 14, 14);
    assert.equal(r3.nextDraft, 'Panadol 500mg کا اسٹاک کتنا ہے؟');

    // Replacing a selected span
    const r4 = speechText.insertTranscriptAtCaret('Check Brufen stock', 'Augmentin 625mg', 6, 12);
    assert.equal(r4.nextDraft, 'Check Augmentin 625mg stock');
}

// 2. Read-aloud plain text cleaning & bounded segmentation
{
    const md = [
        '## Sales Summary',
        '- **Total Revenue**: `PKR 113,983.10` across **138** invoices.',
        '- See [Invoice Report](https://internal.local/report?id=99) or https://example.com/raw.',
        '- Date range: 2026-03-01 to before 2026-03-08 (Asia/Karachi).',
        '> Returns are not net-adjusted.',
    ].join('\n');

    const cleaned = speechText.cleanDisplayedAnswerForSpeech(md);
    assert.ok(!cleaned.includes('**'), 'bold syntax stripped');
    assert.ok(!cleaned.includes('`'), 'code ticks stripped');
    assert.ok(!cleaned.includes('https://'), 'link URLs stripped');
    assert.ok(cleaned.includes('PKR 113,983.10'), 'currency preserved');
    assert.ok(cleaned.includes('138'), 'count preserved');
    assert.ok(cleaned.includes('Invoice Report'), 'link text preserved');
    assert.ok(cleaned.includes('2026-03-01 to 2026-03-07'), 'inclusive displayed period preserved');
    assert.ok(cleaned.includes('Returns are not net-adjusted.'), 'caveat preserved');

    const longReply = Array.from({ length: 14 }, (_, i) => `Batch B-${200 + i} has ${10 + i} packs expiring 2026-12-31.`).join(' ');
    const segments = speechText.segmentTextForSpeech(longReply, 200, 450);
    assert.ok(segments.length >= 2, 'long reply split into multiple segments');
    assert.ok(segments[0].length <= 200, 'first segment bounded for fast first audio');
    assert.ok(segments.slice(1).every(s => s.length <= 450), 'subsequent segments bounded');
}

// 3. 16 kHz PCM WAV encoding & silence energy detection
{
    const sr = 48000;
    const tone48k = new Float32Array(sr); // 1 second
    for (let i = 0; i < sr; i++) {
        tone48k[i] = 0.25 * Math.sin((2 * Math.PI * 440 * i) / sr);
    }
    const resampled = audioCapture.resampleMonoFloat32(tone48k, 48000, 16000);
    assert.equal(resampled.length, 16000);

    const energy = audioCapture.computeAudioEnergy(resampled, 16000);
    assert.ok(energy.rms > 0.1 && energy.peak > 0.2, 'tone has non-zero energy');

    const silentEnergy = audioCapture.computeAudioEnergy(new Float32Array(16000), 16000);
    assert.equal(silentEnergy.rms, 0);
    assert.equal(silentEnergy.peak, 0);

    const wavBlob = audioCapture.encodePcm16Wav(resampled, 16000);
    const buf = Buffer.from(await wavBlob.arrayBuffer());
    assert.equal(buf.toString('ascii', 0, 4), 'RIFF');
    assert.equal(buf.toString('ascii', 8, 12), 'WAVE');
    assert.equal(buf.readUInt16LE(20), 1); // PCM
    assert.equal(buf.readUInt16LE(22), 1); // Mono
    assert.equal(buf.readUInt32LE(24), 16000); // 16 kHz
    assert.equal(buf.readUInt16LE(34), 16); // 16-bit
    assert.equal(buf.length, 44 + 16000 * 2);
}

console.log('ALL FRONTEND SPEECH HELPER TESTS PASSED');
