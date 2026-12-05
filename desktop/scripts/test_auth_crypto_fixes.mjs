import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import ts from 'typescript';
import { webcrypto } from 'node:crypto';

// Polyfill browser globals for Node verification
const store = new Map();
globalThis.window = { crypto: webcrypto };
globalThis.localStorage = {
    getItem: (k) => (store.has(k) ? store.get(k) : null),
    setItem: (k, v) => store.set(k, String(v)),
    removeItem: (k) => store.delete(k),
    clear: () => store.clear(),
};

const cryptoSrc = fs.readFileSync(path.resolve('src/utils/crypto.ts'), 'utf8');
const transpiled = ts.transpileModule(cryptoSrc, {
    compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
}).outputText;

const dataUrl = `data:text/javascript;base64,${Buffer.from(transpiled, 'utf8').toString('base64')}`;
const mod = await import(dataUrl);

// 1. Minimum password length = 8
assert.equal(mod.validatePasswordInput('1234567', '1234567').hasMinLength, false);
assert.equal(mod.validatePasswordInput('1234567', '1234567').isValid, false);
assert.equal(mod.validatePasswordInput('Abc!2345', 'Abc!2345').hasMinLength, true);
assert.equal(mod.validatePasswordInput('Abc!2345', 'Abc!2345').isValid, true);
assert.equal(mod.validatePasswordInput('password', 'password').isNotCommon, false);
assert.equal(mod.validatePasswordInput('password', 'password').isValid, false);

// 2. Recovery keys never have deterministic QQQQQ suffix & are valid 32-char Crockford Base32
const keys = [];
for (let i = 0; i < 200; i++) {
    const k = mod.generateRecoveryKey();
    assert.match(k, /^[0-9A-HJKMNP-TV-Z]{4}(-[0-9A-HJKMNP-TV-Z]{4}){7}$/);
    assert.equal(mod.validateRecoveryKeyFormat(k), true);
    assert.equal(k.replace(/-/g, '').endsWith('QQQQQ'), false, `Unexpected QQQQQ suffix in ${k}`);
    keys.push(k);
}
assert.equal(new Set(keys).size, 200);

// 3. End-to-end vault setup, password auth, recovery key auth, and rotation with 8-char password
const recKey = keys[0];
const init = await mod.initializeVault('MyPass#8', recKey);
assert.ok(init.dek);
const unlockedWithPwd = await mod.authenticateWithPassword('MyPass#8');
assert.ok(unlockedWithPwd);
const unlockedWithRec = await mod.authenticateWithRecoveryKey(recKey);
assert.ok(unlockedWithRec);

// 4. Atomic dual-slot rotation (password + recovery key) preserves DEK and invalidates old credentials
const originalDekHex = await mod.exportDekToHex(init.dek);
const newRecKey = keys[1];
await mod.rotatePasswordAndRecoveryKeyWithDek(unlockedWithRec, 'NewPass!99', newRecKey);

await assert.rejects(() => mod.authenticateWithPassword('MyPass#8'), /INVALID_CREDENTIALS/);
await assert.rejects(() => mod.authenticateWithRecoveryKey(recKey), /INVALID_RECOVERY_KEY/);

const unlockedNewPwd = await mod.authenticateWithPassword('NewPass!99');
assert.equal(await mod.exportDekToHex(unlockedNewPwd), originalDekHex);

const unlockedNewRec = await mod.authenticateWithRecoveryKey(newRecKey);
assert.equal(await mod.exportDekToHex(unlockedNewRec), originalDekHex);

// 5. CSPRNG session tokens
const tok1 = mod.generateSessionToken();
const tok2 = mod.generateSessionToken();
assert.match(tok1, /^sess_[0-9a-f]{48}$/);
assert.notEqual(tok1, tok2);

console.log('ALL_AUTH_CRYPTO_CHECKS_PASSED');
