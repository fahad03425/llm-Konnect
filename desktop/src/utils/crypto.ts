/**
 * LLM Konnect — Offline Cryptographic Primitives & Vault Engine
 * 
 * Standards compliant:
 * - PBKDF2-HMAC-SHA256 (600,000 iterations) / Web Crypto API
 * - AES-256-GCM envelope encryption with 96-bit unique nonces
 * - 128-bit cryptographically secure Crockford Base32 recovery keys
 * - Offline breached password blocklist (bundled, zero network)
 * - Unicode NFKC normalization
 * - Monotonic rate-limiting and anti-tampering state
 */

export interface VaultMetadata {
    vault_version: number;
    vault_id: string;
    account_id: string;
    created_at_utc: string;
    kdf_params: {
        algorithm: 'PBKDF2-HMAC-SHA256';
        iterations: number;
        hash: 'SHA-256';
    };
    pwd_slot: {
        salt_hex: string;
        nonce_hex: string;
        wrapped_dek_hex: string;
    };
    rec_slot: {
        salt_hex: string;
        nonce_hex: string;
        wrapped_dek_hex: string;
    };
}

export interface RateLimitState {
    failure_count: number;
    last_failure_timestamp: number;
    lockout_until_timestamp: number;
    monotonic_counter: number;
}

const VAULT_STORAGE_KEY = 'llm_konnect_vault_meta';
const VAULT_ARCHIVE_PREFIX = 'llm_konnect_archived_vault_';
const RATE_LIMIT_STORAGE_KEY = 'llm_konnect_rate_limit_state';

// -----------------------------------------------------------------------------
// Offline Breached / Common Password Blocklist (Top common passwords)
// Zero external requests; bundled locally.
// -----------------------------------------------------------------------------
const COMMON_PASSWORDS_BLOCKLIST = new Set([
    'password', 'password123', 'password1234', '123456789012345', 'qwertyuiopasdfg',
    'adminadminadmin', 'administrator123', 'welcome12345678', 'letmein12345678',
    'iloveyou1234567', 'monkey123456789', 'dragon123456789', 'master123456789',
    'sunshine1234567', 'princess1234567', 'football1234567', 'baseball1234567',
    'superman1234567', 'batman123456789', 'trustno11234567', 'shadow123456789',
    'killer123456789', 'chelsea12345678', 'arsenal12345678', 'computer1234567',
    'keyboard1234567', 'internet1234567', 'starwars1234567', 'supersecret1234',
    'changeit1234567', 'correcthorsebatterystaple', 'login12345678901'
]);

// -----------------------------------------------------------------------------
// Unicode Normalization & Hex Helpers
// -----------------------------------------------------------------------------
export function normalizePassword(password: string): string {
    return password.normalize('NFKC');
}

export function arrayBufferToHex(buffer: ArrayBuffer | Uint8Array): string {
    const bytes = buffer instanceof Uint8Array ? buffer : new Uint8Array(buffer);
    return Array.from(bytes)
        .map(b => b.toString(16).padStart(2, '0'))
        .join('');
}

export function hexToArrayBuffer(hex: string): Uint8Array {
    const bytes = new Uint8Array(hex.length / 2);
    for (let i = 0; i < hex.length; i += 2) {
        bytes[i / 2] = parseInt(hex.substring(i, i + 2), 16);
    }
    return bytes;
}

// -----------------------------------------------------------------------------
// Crockford Base32 128-bit Recovery Key Generator & Validator
// -----------------------------------------------------------------------------
// Crockford Base32 alphabet: 32 symbols (avoids I, L, O, U to prevent transcription errors)
const CROCKFORD_ALPHABET = '0123456789ABCDEFGHJKMNPQRSTVWXYZ';

export function generateRecoveryKey(): string {
    // 20 bytes = 160 bits of cryptographically secure randomness.
    // 160 bits divides evenly into 32 5-bit Crockford Base32 characters (8 groups of 4),
    // avoiding bit truncation and deterministic padding loops.
    const randomBytes = new Uint8Array(20);
    window.crypto.getRandomValues(randomBytes);

    let binaryString = '';
    for (let i = 0; i < randomBytes.length; i++) {
        binaryString += randomBytes[i].toString(2).padStart(8, '0');
    }

    let encoded = '';
    for (let i = 0; i < binaryString.length; i += 5) {
        const chunk = binaryString.substring(i, i + 5);
        const val = parseInt(chunk, 2);
        encoded += CROCKFORD_ALPHABET[val];
    }

    // Format as 8 groups of 4 characters: XXXX-XXXX-XXXX-XXXX-XXXX-XXXX-XXXX-XXXX
    const groups: string[] = [];
    for (let i = 0; i < 32; i += 4) {
        groups.push(encoded.substring(i, i + 4));
    }
    return groups.join('-');
}

export function normalizeRecoveryKey(input: string): string {
    // Convert to uppercase, map common confusing chars: 'O'->'0', 'I'->'1', 'L'->'1'
    return input
        .toUpperCase()
        .replace(/\s+/g, '')
        .replace(/-/g, '')
        .replace(/O/g, '0')
        .replace(/[IL]/g, '1');
}

export function validateRecoveryKeyFormat(input: string): boolean {
    const normalized = normalizeRecoveryKey(input);
    if (normalized.length !== 32) return false;
    for (const char of normalized) {
        if (!CROCKFORD_ALPHABET.includes(char)) return false;
    }
    return true;
}

// -----------------------------------------------------------------------------
// Password Validation & Entropy Strength Assessment
// -----------------------------------------------------------------------------
export interface PasswordValidationResult {
    isValid: boolean;
    hasMinLength: boolean;
    hasUppercase: boolean;
    hasLowercase: boolean;
    hasNumber: boolean;
    hasSpecialChar: boolean;
    isNotCommon: boolean;
    passwordsMatch: boolean;
    entropyBits: number;
    strengthLabel: 'Too Weak' | 'Weak' | 'Fair' | 'Strong' | 'Very Strong';
}

export function validatePasswordInput(password: string, confirmPassword?: string): PasswordValidationResult {
    const norm = normalizePassword(password);
    const hasMinLength = norm.length >= 8;
    const hasUppercase = /[A-Z]/.test(norm);
    const hasLowercase = /[a-z]/.test(norm);
    const hasNumber = /[0-9]/.test(norm);
    const hasSpecialChar = /[^A-Za-z0-9\s]/.test(norm);
    const isNotCommon = !COMMON_PASSWORDS_BLOCKLIST.has(norm.toLowerCase());
    const passwordsMatch = confirmPassword !== undefined ? norm === normalizePassword(confirmPassword) : true;

    // Estimate entropy (penalize single-character repetition like "........" or "########")
    const uniqueChars = new Set(norm).size;
    let poolSize = 0;
    if (hasLowercase) poolSize += 26;
    if (hasUppercase) poolSize += 26;
    if (hasNumber) poolSize += 10;
    if (hasSpecialChar) poolSize += 33;
    if (poolSize === 0) poolSize = 10;

    const effectiveLen = uniqueChars <= 2 ? Math.min(norm.length, uniqueChars) : norm.length;
    const entropyBits = Math.floor(effectiveLen * Math.log2(poolSize));

    const meetsComplexity = hasMinLength && hasUppercase && hasLowercase && hasNumber && hasSpecialChar && isNotCommon;

    let strengthLabel: 'Too Weak' | 'Weak' | 'Fair' | 'Strong' | 'Very Strong' = 'Too Weak';
    if (!meetsComplexity) {
        strengthLabel = norm.length >= 6 && uniqueChars >= 4 ? 'Weak' : 'Too Weak';
    } else if (entropyBits >= 80) {
        strengthLabel = 'Very Strong';
    } else if (entropyBits >= 60) {
        strengthLabel = 'Strong';
    } else {
        strengthLabel = 'Fair';
    }

    const isValid = meetsComplexity && passwordsMatch;

    return {
        isValid,
        hasMinLength,
        hasUppercase,
        hasLowercase,
        hasNumber,
        hasSpecialChar,
        isNotCommon,
        passwordsMatch,
        entropyBits,
        strengthLabel
    };
}

// -----------------------------------------------------------------------------
// Web Crypto Envelope Encryption Engine
// -----------------------------------------------------------------------------
const PBKDF2_ITERATIONS = 600_000; // Aligned with OWASP 2024+ recommendations

/**
 * Derives a 256-bit Key Encryption Key (KEK) using PBKDF2-HMAC-SHA256
 */
async function deriveKek(secretMaterial: string, salt: Uint8Array): Promise<CryptoKey> {
    const encoder = new TextEncoder();
    const keyMaterial = await window.crypto.subtle.importKey(
        'raw',
        encoder.encode(secretMaterial),
        { name: 'PBKDF2' },
        false,
        ['deriveKey']
    );

    return window.crypto.subtle.deriveKey(
        {
            name: 'PBKDF2',
            salt: salt as unknown as BufferSource,
            iterations: PBKDF2_ITERATIONS,
            hash: 'SHA-256'
        },
        keyMaterial,
        { name: 'AES-GCM', length: 256 },
        false,
        ['encrypt', 'decrypt', 'wrapKey', 'unwrapKey']
    );
}

/**
 * Generates a random 256-bit Data Encryption Key (DEK)
 */
async function generateDek(): Promise<CryptoKey> {
    return window.crypto.subtle.generateKey(
        { name: 'AES-GCM', length: 256 },
        true, // exportable so we can wrap it
        ['encrypt', 'decrypt']
    );
}

/**
 * Wraps the DEK using the derived KEK with AES-256-GCM
 */
async function wrapDek(dek: CryptoKey, kek: CryptoKey, nonce: Uint8Array, aad: Uint8Array): Promise<string> {
    const rawDek = await window.crypto.subtle.exportKey('raw', dek);
    const encrypted = await window.crypto.subtle.encrypt(
        {
            name: 'AES-GCM',
            iv: nonce as unknown as BufferSource,
            additionalData: aad as unknown as BufferSource
        },
        kek,
        rawDek
    );
    return arrayBufferToHex(encrypted);
}

/**
 * Unwraps the DEK using the derived KEK with AES-256-GCM
 */
async function unwrapDek(
    wrappedDekHex: string,
    kek: CryptoKey,
    nonce: Uint8Array,
    aad: Uint8Array
): Promise<CryptoKey> {
    const ciphertext = hexToArrayBuffer(wrappedDekHex);
    const rawDek = await window.crypto.subtle.decrypt(
        {
            name: 'AES-GCM',
            iv: nonce as unknown as BufferSource,
            additionalData: aad as unknown as BufferSource
        },
        kek,
        ciphertext as unknown as BufferSource
    );

    return window.crypto.subtle.importKey(
        'raw',
        rawDek,
        { name: 'AES-GCM', length: 256 },
        true,
        ['encrypt', 'decrypt']
    );
}

export async function exportDekToHex(dek: CryptoKey): Promise<string> {
    const raw = await window.crypto.subtle.exportKey('raw', dek);
    return arrayBufferToHex(raw);
}

export async function importDekFromHex(hex: string): Promise<CryptoKey> {
    const raw = hexToArrayBuffer(hex);
    return window.crypto.subtle.importKey(
        'raw',
        raw as unknown as BufferSource,
        { name: 'AES-GCM', length: 256 },
        true,
        ['encrypt', 'decrypt']
    );
}

function computeAad(vaultId: string, accountId: string): Uint8Array {
    return new TextEncoder().encode(`LLM-KONNECT-VAULT-V2|${vaultId}|${accountId}`);
}

// -----------------------------------------------------------------------------
// Vault Storage & Lifecycle API
// -----------------------------------------------------------------------------
export function hasExistingVault(): boolean {
    return localStorage.getItem(VAULT_STORAGE_KEY) !== null;
}

export function getVaultMetadata(): VaultMetadata | null {
    try {
        const raw = localStorage.getItem(VAULT_STORAGE_KEY);
        if (!raw) return null;
        return JSON.parse(raw) as VaultMetadata;
    } catch {
        return null;
    }
}

/**
 * Initializes a new vault with password and recovery key.
 * Uses atomic commit pattern.
 */
export async function initializeVault(password: string, recoveryKey: string): Promise<{ dek: CryptoKey; meta: VaultMetadata }> {
    const normPassword = normalizePassword(password);
    const normRecovery = normalizeRecoveryKey(recoveryKey);

    const vaultId = window.crypto.randomUUID ? window.crypto.randomUUID() : `vault_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
    const accountId = 'owner-default';
    const aad = computeAad(vaultId, accountId);

    // 1. Generate new DEK
    const dek = await generateDek();

    // 2. Derive KEK_pwd
    const pwdSalt = new Uint8Array(16);
    window.crypto.getRandomValues(pwdSalt);
    const pwdNonce = new Uint8Array(12);
    window.crypto.getRandomValues(pwdNonce);
    const kekPwd = await deriveKek(normPassword, pwdSalt);
    const wrappedDekPwdHex = await wrapDek(dek, kekPwd, pwdNonce, aad);

    // 3. Derive KEK_rec
    const recSalt = new Uint8Array(16);
    window.crypto.getRandomValues(recSalt);
    const recNonce = new Uint8Array(12);
    window.crypto.getRandomValues(recNonce);
    const kekRec = await deriveKek(normRecovery, recSalt);
    const wrappedDekRecHex = await wrapDek(dek, kekRec, recNonce, aad);

    // 4. Assemble Metadata
    const meta: VaultMetadata = {
        vault_version: 2,
        vault_id: vaultId,
        account_id: accountId,
        created_at_utc: new Date().toISOString(),
        kdf_params: {
            algorithm: 'PBKDF2-HMAC-SHA256',
            iterations: PBKDF2_ITERATIONS,
            hash: 'SHA-256'
        },
        pwd_slot: {
            salt_hex: arrayBufferToHex(pwdSalt),
            nonce_hex: arrayBufferToHex(pwdNonce),
            wrapped_dek_hex: wrappedDekPwdHex
        },
        rec_slot: {
            salt_hex: arrayBufferToHex(recSalt),
            nonce_hex: arrayBufferToHex(recNonce),
            wrapped_dek_hex: wrappedDekRecHex
        }
    };

    // 5. Atomic write
    const tempKey = `${VAULT_STORAGE_KEY}_tmp_${Date.now()}`;
    localStorage.setItem(tempKey, JSON.stringify(meta));
    localStorage.setItem(VAULT_STORAGE_KEY, JSON.stringify(meta));
    localStorage.removeItem(tempKey);

    // Reset rate limit counter on initial setup
    clearRateLimitState();

    return { dek, meta };
}

/**
 * Authenticates user with password and unwraps DEK.
 */
export async function authenticateWithPassword(password: string): Promise<CryptoKey> {
    const meta = getVaultMetadata();
    if (!meta) throw new Error('NO_VAULT_FOUND');

    const normPassword = normalizePassword(password);
    const aad = computeAad(meta.vault_id, meta.account_id);
    const salt = hexToArrayBuffer(meta.pwd_slot.salt_hex);
    const nonce = hexToArrayBuffer(meta.pwd_slot.nonce_hex);

    const kekPwd = await deriveKek(normPassword, salt);
    try {
        const dek = await unwrapDek(meta.pwd_slot.wrapped_dek_hex, kekPwd, nonce, aad);
        clearRateLimitState(); // Successful login clears penalty
        return dek;
    } catch {
        recordFailedAttempt();
        throw new Error('INVALID_CREDENTIALS');
    }
}

/**
 * Verifies recovery key and unwraps DEK.
 */
export async function authenticateWithRecoveryKey(recoveryKey: string): Promise<CryptoKey> {
    const meta = getVaultMetadata();
    if (!meta) throw new Error('NO_VAULT_FOUND');

    const normRecovery = normalizeRecoveryKey(recoveryKey);
    const aad = computeAad(meta.vault_id, meta.account_id);
    const salt = hexToArrayBuffer(meta.rec_slot.salt_hex);
    const nonce = hexToArrayBuffer(meta.rec_slot.nonce_hex);

    const kekRec = await deriveKek(normRecovery, salt);
    try {
        const dek = await unwrapDek(meta.rec_slot.wrapped_dek_hex, kekRec, nonce, aad);
        clearRateLimitState();
        return dek;
    } catch {
        recordFailedAttempt();
        throw new Error('INVALID_RECOVERY_KEY');
    }
}

/**
 * Re-wraps the DEK with a new password and commits atomically.
 */
export async function rotatePasswordWithDek(dek: CryptoKey, newPassword: string): Promise<VaultMetadata> {
    const meta = getVaultMetadata();
    if (!meta) throw new Error('NO_VAULT_FOUND');

    const normPassword = normalizePassword(newPassword);
    const aad = computeAad(meta.vault_id, meta.account_id);

    const newSalt = new Uint8Array(16);
    window.crypto.getRandomValues(newSalt);
    const newNonce = new Uint8Array(12);
    window.crypto.getRandomValues(newNonce);

    const kekPwd = await deriveKek(normPassword, newSalt);
    const newWrappedDekPwd = await wrapDek(dek, kekPwd, newNonce, aad);

    const updatedMeta: VaultMetadata = {
        ...meta,
        pwd_slot: {
            salt_hex: arrayBufferToHex(newSalt),
            nonce_hex: arrayBufferToHex(newNonce),
            wrapped_dek_hex: newWrappedDekPwd
        }
    };

    localStorage.setItem(VAULT_STORAGE_KEY, JSON.stringify(updatedMeta));
    return updatedMeta;
}

export function generateSessionToken(): string {
    const bytes = new Uint8Array(24);
    window.crypto.getRandomValues(bytes);
    return `sess_${arrayBufferToHex(bytes)}`;
}

/**
 * Atomically re-wraps the DEK with BOTH a new password and a new recovery key
 * in a single localStorage commit (prevents partial credential rotation).
 */
export async function rotatePasswordAndRecoveryKeyWithDek(
    dek: CryptoKey,
    newPassword: string,
    newRecoveryKey: string
): Promise<VaultMetadata> {
    const meta = getVaultMetadata();
    if (!meta) throw new Error('NO_VAULT_FOUND');

    const normPassword = normalizePassword(newPassword);
    const normRecovery = normalizeRecoveryKey(newRecoveryKey);
    const aad = computeAad(meta.vault_id, meta.account_id);

    const newPwdSalt = new Uint8Array(16);
    window.crypto.getRandomValues(newPwdSalt);
    const newPwdNonce = new Uint8Array(12);
    window.crypto.getRandomValues(newPwdNonce);
    const kekPwd = await deriveKek(normPassword, newPwdSalt);
    const newWrappedDekPwd = await wrapDek(dek, kekPwd, newPwdNonce, aad);

    const newRecSalt = new Uint8Array(16);
    window.crypto.getRandomValues(newRecSalt);
    const newRecNonce = new Uint8Array(12);
    window.crypto.getRandomValues(newRecNonce);
    const kekRec = await deriveKek(normRecovery, newRecSalt);
    const newWrappedDekRec = await wrapDek(dek, kekRec, newRecNonce, aad);

    const updatedMeta: VaultMetadata = {
        ...meta,
        pwd_slot: {
            salt_hex: arrayBufferToHex(newPwdSalt),
            nonce_hex: arrayBufferToHex(newPwdNonce),
            wrapped_dek_hex: newWrappedDekPwd
        },
        rec_slot: {
            salt_hex: arrayBufferToHex(newRecSalt),
            nonce_hex: arrayBufferToHex(newRecNonce),
            wrapped_dek_hex: newWrappedDekRec
        }
    };

    const tempKey = `${VAULT_STORAGE_KEY}_tmp_${Date.now()}`;
    localStorage.setItem(tempKey, JSON.stringify(updatedMeta));
    localStorage.setItem(VAULT_STORAGE_KEY, JSON.stringify(updatedMeta));
    localStorage.removeItem(tempKey);
    return updatedMeta;
}

/**
 * Rotates recovery key and commits atomically.
 */
export async function rotateRecoveryKeyWithDek(dek: CryptoKey, newRecoveryKey: string): Promise<VaultMetadata> {
    const meta = getVaultMetadata();
    if (!meta) throw new Error('NO_VAULT_FOUND');

    const normRecovery = normalizeRecoveryKey(newRecoveryKey);
    const aad = computeAad(meta.vault_id, meta.account_id);

    const newSalt = new Uint8Array(16);
    window.crypto.getRandomValues(newSalt);
    const newNonce = new Uint8Array(12);
    window.crypto.getRandomValues(newNonce);

    const kekRec = await deriveKek(normRecovery, newSalt);
    const newWrappedDekRec = await wrapDek(dek, kekRec, newNonce, aad);

    const updatedMeta: VaultMetadata = {
        ...meta,
        rec_slot: {
            salt_hex: arrayBufferToHex(newSalt),
            nonce_hex: arrayBufferToHex(newNonce),
            wrapped_dek_hex: newWrappedDekRec
        }
    };

    localStorage.setItem(VAULT_STORAGE_KEY, JSON.stringify(updatedMeta));
    return updatedMeta;
}

/**
 * Archives the existing vault metadata and resets storage for clean start.
 */
export function archiveAndResetVault(): void {
    const meta = getVaultMetadata();
    if (meta) {
        const archiveKey = `${VAULT_ARCHIVE_PREFIX}${Date.now()}`;
        localStorage.setItem(archiveKey, JSON.stringify(meta));
    }
    localStorage.removeItem(VAULT_STORAGE_KEY);
    clearRateLimitState();
}

// -----------------------------------------------------------------------------
// Progressive Rate-Limiting & Anti-Tampering Engine
// -----------------------------------------------------------------------------
export function getRateLimitState(): RateLimitState {
    try {
        const raw = localStorage.getItem(RATE_LIMIT_STORAGE_KEY);
        if (raw) return JSON.parse(raw);
    } catch { }
    return {
        failure_count: 0,
        last_failure_timestamp: 0,
        lockout_until_timestamp: 0,
        monotonic_counter: 0
    };
}

export function recordFailedAttempt(): RateLimitState {
    const state = getRateLimitState();
    const now = Date.now();

    state.failure_count += 1;
    state.monotonic_counter += 1;
    state.last_failure_timestamp = now;

    // Progressive delay ladder:
    // 1-3 fails: 0s
    // 4 fails: 5s
    // 5 fails: 15s
    // 6 fails: 30s
    // 7+ fails: 60s
    let penaltySeconds = 0;
    if (state.failure_count === 4) penaltySeconds = 5;
    else if (state.failure_count === 5) penaltySeconds = 15;
    else if (state.failure_count === 6) penaltySeconds = 30;
    else if (state.failure_count >= 7) penaltySeconds = 60;

    state.lockout_until_timestamp = now + (penaltySeconds * 1000);
    localStorage.setItem(RATE_LIMIT_STORAGE_KEY, JSON.stringify(state));
    return state;
}

export function clearRateLimitState(): void {
    localStorage.removeItem(RATE_LIMIT_STORAGE_KEY);
}

export function getRemainingLockoutSeconds(): number {
    const state = getRateLimitState();
    const now = Date.now();

    // Check for clock backward manipulation
    if (now < state.last_failure_timestamp) {
        // Enforce maximum 60s cooldown if clock rolled back
        return 60;
    }

    if (now < state.lockout_until_timestamp) {
        return Math.ceil((state.lockout_until_timestamp - now) / 1000);
    }
    return 0;
}
