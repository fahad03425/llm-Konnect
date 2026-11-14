import React, { createContext, useContext, useState, useEffect, useRef, useCallback } from 'react';
import {
    hasExistingVault,
    getVaultMetadata,
    initializeVault,
    authenticateWithPassword,
    authenticateWithRecoveryKey,
    rotatePasswordWithDek,
    rotateRecoveryKeyWithDek,
    archiveAndResetVault,
    getRemainingLockoutSeconds,
    exportDekToHex,
    importDekFromHex,
    type VaultMetadata
} from '../utils/crypto';

export type AuthState = 'uninitialized' | 'signed_out' | 'locked' | 'signed_in' | 'recovering';

export interface AuthContextType {
    authState: AuthState;
    sessionToken: string | null;
    vaultMeta: VaultMetadata | null;
    isPreLockWarningVisible: boolean;
    preLockSecondsRemaining: number;
    idleTimeoutMinutes: number;
    rateLimitCountdown: number;
    setIdleTimeoutMinutes: (mins: number) => void;
    dismissPreLockWarning: () => void;
    setupAccount: (password: string, recoveryKey: string) => Promise<void>;
    signIn: (password: string) => Promise<void>;
    lockApp: () => void;
    unlockApp: (password: string) => Promise<void>;
    signOut: (force?: boolean) => void;
    openRecovery: () => void;
    closeRecovery: () => void;
    resetWithRecoveryKey: (recoveryKey: string, newPassword: string, newRecoveryKey: string) => Promise<void>;
    changeMasterPassword: (currentPassword: string, newPassword: string) => Promise<void>;
    replaceRecoveryKey: (currentPassword: string, newRecoveryKey: string) => Promise<void>;
    performCleanStart: () => void;
}

const IDLE_STORAGE_KEY = 'llm_konnect_idle_timeout_mins';
const DEFAULT_IDLE_MINS = 10;

const SESSION_DEK_KEY = 'llm_konnect_session_dek';
const SESSION_TOKEN_KEY = 'llm_konnect_session_token';
const SESSION_ACTIVITY_KEY = 'llm_konnect_session_last_activity';
const SESSION_LOCKED_KEY = 'llm_konnect_session_is_locked';

const AuthContext = createContext<AuthContextType | null>(null);

export const AuthProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
    // Idle Lock Configuration (Minutes)
    const [idleTimeoutMinutes, setIdleTimeoutState] = useState<number>(() => {
        try {
            const saved = localStorage.getItem(IDLE_STORAGE_KEY);
            if (saved !== null) return parseInt(saved, 10);
        } catch { }
        return DEFAULT_IDLE_MINS;
    });

    // 1. Initial State Resolution (Persists across window refresh/reloads)
    const [authState, setAuthState] = useState<AuthState>(() => {
        if (!hasExistingVault()) return 'uninitialized';
        try {
            const savedToken = sessionStorage.getItem(SESSION_TOKEN_KEY);
            const savedDekHex = sessionStorage.getItem(SESSION_DEK_KEY);
            if (savedToken && savedDekHex) {
                const isExplicitlyLocked = sessionStorage.getItem(SESSION_LOCKED_KEY) === 'true';
                if (isExplicitlyLocked) return 'locked';

                const savedIdle = localStorage.getItem(IDLE_STORAGE_KEY);
                const idleMins = savedIdle !== null ? parseInt(savedIdle, 10) : DEFAULT_IDLE_MINS;

                // If user selected "Never" (0 mins), keep signed in across refreshes
                if (idleMins === 0) {
                    return 'signed_in';
                }

                const lastActStr = sessionStorage.getItem(SESSION_ACTIVITY_KEY);
                const lastAct = lastActStr ? parseInt(lastActStr, 10) : 0;
                const elapsed = Date.now() - lastAct;
                if (elapsed < idleMins * 60 * 1000) {
                    return 'signed_in';
                } else {
                    return 'locked';
                }
            }
        } catch { }
        return 'signed_out';
    });

    const [vaultMeta, setVaultMeta] = useState<VaultMetadata | null>(() => getVaultMetadata());
    const [sessionToken, setSessionToken] = useState<string | null>(() => {
        try {
            return sessionStorage.getItem(SESSION_TOKEN_KEY);
        } catch {
            return null;
        }
    });
    const dekRef = useRef<CryptoKey | null>(null);

    // Rate Limiting Countdown
    const [rateLimitCountdown, setRateLimitCountdown] = useState<number>(() => getRemainingLockoutSeconds());

    // 60-Second Inactivity Pre-Lock Warning
    const [isPreLockWarningVisible, setIsPreLockWarningVisible] = useState<boolean>(false);
    const [preLockSecondsRemaining, setPreLockSecondsRemaining] = useState<number>(60);

    const lastActivityRef = useRef<number>(0);
    const idleCheckIntervalRef = useRef<ReturnType<typeof setInterval> | null>(null);
    const rateLimitIntervalRef = useRef<ReturnType<typeof setInterval> | null>(null);

    const saveActiveSession = async (token: string, dek: CryptoKey) => {
        try {
            const dekHex = await exportDekToHex(dek);
            sessionStorage.setItem(SESSION_TOKEN_KEY, token);
            sessionStorage.setItem(SESSION_DEK_KEY, dekHex);
            sessionStorage.setItem(SESSION_ACTIVITY_KEY, Date.now().toString());
            sessionStorage.removeItem(SESSION_LOCKED_KEY);
        } catch (e) {
            console.error('Failed to persist session to sessionStorage', e);
        }
    };

    // -------------------------------------------------------------------------
    // Sign Out
    // -------------------------------------------------------------------------
    const signOut = useCallback((_force = false) => {
        dekRef.current = null;
        setSessionToken(null);
        setIsPreLockWarningVisible(false);
        try {
            sessionStorage.removeItem(SESSION_TOKEN_KEY);
            sessionStorage.removeItem(SESSION_DEK_KEY);
            sessionStorage.removeItem(SESSION_ACTIVITY_KEY);
            sessionStorage.removeItem(SESSION_LOCKED_KEY);
        } catch { }
        setAuthState('signed_out');
    }, []);

    // -------------------------------------------------------------------------
    // Lock Application
    // -------------------------------------------------------------------------
    const lockApp = useCallback(() => {
        if (authState !== 'signed_in') return;
        setIsPreLockWarningVisible(false);
        try {
            sessionStorage.setItem(SESSION_LOCKED_KEY, 'true');
        } catch { }
        setAuthState('locked');
    }, [authState]);

    // -------------------------------------------------------------------------
    // Rate Limiting Live Countdown Timer
    // -------------------------------------------------------------------------
    useEffect(() => {
        const updateRateLimit = () => {
            const remaining = getRemainingLockoutSeconds();
            setRateLimitCountdown(remaining);
        };

        updateRateLimit();
        rateLimitIntervalRef.current = setInterval(updateRateLimit, 1000);
        return () => {
            if (rateLimitIntervalRef.current) clearInterval(rateLimitIntervalRef.current);
        };
    }, []);

    // -------------------------------------------------------------------------
    // Re-hydrate in-memory DEK across page refreshes
    // -------------------------------------------------------------------------
    useEffect(() => {
        lastActivityRef.current = Date.now();
        const savedToken = sessionStorage.getItem(SESSION_TOKEN_KEY);
        const savedDekHex = sessionStorage.getItem(SESSION_DEK_KEY);
        if (savedToken && savedDekHex && (authState === 'signed_in' || authState === 'locked')) {
            importDekFromHex(savedDekHex)
                .then(dek => {
                    dekRef.current = dek;
                })
                .catch(err => {
                    console.error('Error re-hydrating session DEK on reload', err);
                    signOut();
                });
        }
    }, [authState, signOut]);

    // -------------------------------------------------------------------------
    // Idle Activity Tracking (Mouse move, clicks, keyboard events)
    // Background model generation/output does NOT reset lastActivityRef!
    // -------------------------------------------------------------------------
    const handleUserInteraction = useCallback(() => {
        lastActivityRef.current = Date.now();
        try {
            sessionStorage.setItem(SESSION_ACTIVITY_KEY, Date.now().toString());
        } catch { }
        if (isPreLockWarningVisible) {
            setIsPreLockWarningVisible(false);
            setPreLockSecondsRemaining(60);
        }
    }, [isPreLockWarningVisible]);

    useEffect(() => {
        if (authState !== 'signed_in' || idleTimeoutMinutes <= 0) {
            return;
        }

        const events = ['pointerdown', 'keydown', 'wheel', 'touchstart'];
        events.forEach(ev => window.addEventListener(ev, handleUserInteraction, { passive: true }));

        const totalIdleMs = idleTimeoutMinutes * 60 * 1000;
        const warningThresholdMs = totalIdleMs - 60_000; // 1 minute before lock

        idleCheckIntervalRef.current = setInterval(() => {
            const elapsed = Date.now() - lastActivityRef.current;

            if (elapsed >= totalIdleMs) {
                lockApp();
            } else if (elapsed >= warningThresholdMs && idleTimeoutMinutes >= 2) {
                const remaining = Math.max(1, Math.ceil((totalIdleMs - elapsed) / 1000));
                setIsPreLockWarningVisible(true);
                setPreLockSecondsRemaining(remaining);
            } else {
                setIsPreLockWarningVisible(false);
            }
        }, 1000);

        return () => {
            events.forEach(ev => window.removeEventListener(ev, handleUserInteraction));
            if (idleCheckIntervalRef.current) clearInterval(idleCheckIntervalRef.current);
            setIsPreLockWarningVisible(false);
        };
    }, [authState, idleTimeoutMinutes, handleUserInteraction, lockApp]);

    // -------------------------------------------------------------------------
    // OS Suspend / Window Visibility Change / Lock Screen Listener
    // -------------------------------------------------------------------------
    useEffect(() => {
        const handleVisibilityChange = () => {
            if (document.hidden && authState === 'signed_in') {
                // If the user minimizes the app or OS locks, protect the workspace
                // Keep countdown active
            }
        };

        const handleBlur = () => {
            // When app loses focus
        };

        document.addEventListener('visibilitychange', handleVisibilityChange);
        window.addEventListener('blur', handleBlur);

        return () => {
            document.removeEventListener('visibilitychange', handleVisibilityChange);
            window.removeEventListener('blur', handleBlur);
        };
    }, [authState]);

    // Keyboard Shortcut: Ctrl+L or Cmd+L to instantly lock
    useEffect(() => {
        const handleKeyDown = (e: KeyboardEvent) => {
            if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'l') {
                e.preventDefault();
                if (authState === 'signed_in') {
                    lockApp();
                }
            }
        };

        window.addEventListener('keydown', handleKeyDown);
        return () => window.removeEventListener('keydown', handleKeyDown);
    }, [authState, lockApp]);

    // -------------------------------------------------------------------------
    // Public API Actions
    // -------------------------------------------------------------------------
    const setIdleTimeoutMinutes = (mins: number) => {
        const clamped = Math.max(0, Math.min(120, mins));
        setIdleTimeoutState(clamped);
        try {
            localStorage.setItem(IDLE_STORAGE_KEY, clamped.toString());
        } catch { }
    };

    const dismissPreLockWarning = () => {
        lastActivityRef.current = Date.now();
        setIsPreLockWarningVisible(false);
        setPreLockSecondsRemaining(60);
    };

    const setupAccount = async (password: string, recoveryKey: string) => {
        const result = await initializeVault(password, recoveryKey);
        dekRef.current = result.dek;
        setVaultMeta(result.meta);
        const token = `sess_${Date.now()}_${Math.random().toString(36).slice(2, 10)}`;
        setSessionToken(token);
        await saveActiveSession(token, result.dek);
        setAuthState('signed_in');
        lastActivityRef.current = Date.now();
    };

    const signIn = async (password: string) => {
        if (rateLimitCountdown > 0) {
            throw new Error(`THROTTLED:${rateLimitCountdown}`);
        }
        const dek = await authenticateWithPassword(password);
        dekRef.current = dek;
        setVaultMeta(getVaultMetadata());
        const token = `sess_${Date.now()}_${Math.random().toString(36).slice(2, 10)}`;
        setSessionToken(token);
        await saveActiveSession(token, dek);
        setAuthState('signed_in');
        lastActivityRef.current = Date.now();
    };

    const unlockApp = async (password: string) => {
        if (rateLimitCountdown > 0) {
            throw new Error(`THROTTLED:${rateLimitCountdown}`);
        }
        const dek = await authenticateWithPassword(password);
        dekRef.current = dek;
        const token = `sess_${Date.now()}_${Math.random().toString(36).slice(2, 10)}`;
        setSessionToken(token);
        await saveActiveSession(token, dek);
        setAuthState('signed_in');
        lastActivityRef.current = Date.now();
    };

    const openRecovery = () => {
        setAuthState('recovering');
    };

    const closeRecovery = () => {
        setAuthState(hasExistingVault() ? 'signed_out' : 'uninitialized');
    };

    const resetWithRecoveryKey = async (
        recoveryKey: string,
        newPassword: string,
        newRecoveryKey: string
    ) => {
        if (rateLimitCountdown > 0) {
            throw new Error(`THROTTLED:${rateLimitCountdown}`);
        }
        // 1. Authenticate with recovery key to obtain DEK
        const dek = await authenticateWithRecoveryKey(recoveryKey);
        // 2. Rotate password on DEK
        await rotatePasswordWithDek(dek, newPassword);
        // 3. Rotate recovery key on DEK
        const updatedMeta = await rotateRecoveryKeyWithDek(dek, newRecoveryKey);
        dekRef.current = null;
        setVaultMeta(updatedMeta);
        signOut();
    };

    const changeMasterPassword = async (currentPassword: string, newPassword: string) => {
        // Authenticate with current password to get fresh DEK
        const dek = await authenticateWithPassword(currentPassword);
        dekRef.current = dek;
        const updatedMeta = await rotatePasswordWithDek(dek, newPassword);
        setVaultMeta(updatedMeta);
        // Rotate session token
        const token = `sess_${Date.now()}_${Math.random().toString(36).slice(2, 10)}`;
        setSessionToken(token);
        await saveActiveSession(token, dek);
    };

    const replaceRecoveryKey = async (currentPassword: string, newRecoveryKey: string) => {
        const dek = await authenticateWithPassword(currentPassword);
        dekRef.current = dek;
        const updatedMeta = await rotateRecoveryKeyWithDek(dek, newRecoveryKey);
        setVaultMeta(updatedMeta);
        const token = `sess_${Date.now()}_${Math.random().toString(36).slice(2, 10)}`;
        await saveActiveSession(token, dek);
    };

    const performCleanStart = () => {
        archiveAndResetVault();
        dekRef.current = null;
        setVaultMeta(null);
        setSessionToken(null);
        try {
            sessionStorage.removeItem(SESSION_TOKEN_KEY);
            sessionStorage.removeItem(SESSION_DEK_KEY);
            sessionStorage.removeItem(SESSION_ACTIVITY_KEY);
            sessionStorage.removeItem(SESSION_LOCKED_KEY);
        } catch { }
        setAuthState('uninitialized');
    };

    return (
        <AuthContext.Provider
            value={{
                authState,
                sessionToken,
                vaultMeta,
                isPreLockWarningVisible,
                preLockSecondsRemaining,
                idleTimeoutMinutes,
                rateLimitCountdown,
                setIdleTimeoutMinutes,
                dismissPreLockWarning,
                setupAccount,
                signIn,
                lockApp,
                unlockApp,
                signOut,
                openRecovery,
                closeRecovery,
                resetWithRecoveryKey,
                changeMasterPassword,
                replaceRecoveryKey,
                performCleanStart
            }}
        >
            {children}
        </AuthContext.Provider>
    );
};

export const useAuth = () => {
    const context = useContext(AuthContext);
    if (!context) {
        throw new Error('useAuth must be used within an AuthProvider');
    }
    return context;
};
