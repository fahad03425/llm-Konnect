import assert from 'node:assert/strict';
import test from 'node:test';
import { readFileSync } from 'node:fs';
import { API_BASE, apiFetch, localBackendOrigin } from '../src/utils/api.ts';

test('accepts a configured loopback origin', () => {
    assert.equal(localBackendOrigin('http://127.0.0.1:8766/'), 'http://127.0.0.1:8766');
    assert.equal(localBackendOrigin('http://[::1]:8766'), 'http://[::1]:8766');
});

test('rejects remote, authenticated, and path-bearing origins', () => {
    for (const value of ['https://example.invalid', 'http://user@localhost:8766', 'http://localhost:8766/api']) {
        assert.throws(() => localBackendOrigin(value));
    }
});

test('backend failure reports the selected endpoint and a retry can recover', async (t) => {
    const fetch = t.mock.method(globalThis, 'fetch', async () => { throw new TypeError('unavailable'); });
    await assert.rejects(apiFetch('/api/health'), error => error.message.includes(API_BASE));
    fetch.mock.mockImplementation(async () => new Response('{}', { status: 200 }));
    assert.equal((await apiFetch('/api/health')).status, 200);
    assert.deepEqual(fetch.mock.calls.map(call => call.arguments[0]), [API_BASE + '/api/health', API_BASE + '/api/health']);
});

test('entry point and styles load no remote font or CDN assets', () => {
    for (const name of ['../index.html', '../src/index.css', '../src/components/lite/Lite.css']) {
        const contents = readFileSync(new URL(name, import.meta.url), 'utf8');
        assert.doesNotMatch(contents, /(?:src|href)=["']https?:|@import\s+(?:url\()?["']https?:/i);
    }
});
