import React, { createContext, useContext, useState, useEffect } from 'react';

export type DomainType = 'pharmacy' | 'ecommerce' | 'finance';

export interface DomainMeta {
    id: DomainType;
    name: string;
    icon: string;
    description: string;
    color: string;
    exampleFiles: string[];
    suggestedQueries: string[];
}

export const DOMAIN_METAS: Record<DomainType, DomainMeta> = {
    pharmacy: {
        id: 'pharmacy',
        name: 'Pharmacy & Health',
        icon: '',
        description: 'Medicine stocks, batches, expiries, suppliers & prescriptions.',
        color: '#10b981',
        exampleFiles: ['test_pharmacy_small.csv', 'inventory_batches.xlsx'],
        suggestedQueries: [
            'Which medicines are expiring in the next 30 days?',
            'What is our total revenue from prescriptions this month?',
            'Show items with zero or critically low stock.'
        ]
    },
    ecommerce: {
        id: 'ecommerce',
        name: 'E-Commerce & Retail',
        icon: '',
        description: 'Orders, product SKUs, customers, fulfillment & discounts.',
        color: '#10b981',
        exampleFiles: ['orders_2024.csv', 'products_catalog.xlsx'],
        suggestedQueries: [
            'What is our top selling product category by revenue?',
            'What is the average order value and return rate?',
            'Show recent orders with pending fulfillment status.'
        ]
    },
    finance: {
        id: 'finance',
        name: 'Finance & Accounting',
        icon: '',
        description: 'Tally ledgers, SME invoices, expenses, payroll, tax & P&L audits.',
        color: '#10b981',
        exampleFiles: ['sample_finance_ledger.csv', 'tally_daybook.xml'],
        suggestedQueries: [
            'What is our total revenue, operating expenses, and EBITDA?',
            'Are there any duplicate invoices or unusual expense spikes?',
            'Break down expenses by ledger category and payment mode.'
        ]
    }
};

export interface UserProfile {
    accountName: string;
    organization: string;
    email: string;
    role: string;
    domain: DomainType;
    isSetupComplete: boolean;
}

export type ThemeMode = 'light' | 'dark';
export type AppMode = 'lite' | 'pro';

interface UserContextType {
    user: UserProfile;
    setDomain: (domain: DomainType) => void;
    updateProfile: (profile: Partial<UserProfile>) => void;
    completeOnboarding: (data: { accountName: string; organization: string; email: string; domain: DomainType }) => void;
    resetProfile: () => void;
    isSettingsOpen: boolean;
    openSettings: () => void;
    closeSettings: () => void;
    activeDomainMeta: DomainMeta;
    theme: ThemeMode;
    toggleTheme: () => void;
    setTheme: (theme: ThemeMode) => void;
    appMode: AppMode;
    setAppMode: (mode: AppMode) => void;
    toggleAppMode: () => void;
}

const STORAGE_KEY = 'llm_konnect_user_profile';
const THEME_STORAGE_KEY = 'llm_konnect_theme';
const THEME_USER_SELECTED_KEY = 'llm_konnect_theme_user_selected';
const APP_MODE_STORAGE_KEY = 'llm_konnect_app_mode';

const DEFAULT_PROFILE: UserProfile = {
    accountName: '',
    organization: '',
    email: '',
    role: 'Admin',
    domain: 'pharmacy',
    isSetupComplete: false
};

const UserContext = createContext<UserContextType | null>(null);

export function UserProvider({ children }: { children: React.ReactNode }) {
    const [user, setUser] = useState<UserProfile>(() => {
        try {
            const saved = localStorage.getItem(STORAGE_KEY);
            if (saved) {
                const parsed = JSON.parse(saved);
                const validDomain: DomainType =
                    parsed.domain === 'ecommerce'
                        ? 'ecommerce'
                        : parsed.domain === 'finance'
                            ? 'finance'
                            : 'pharmacy';
                return { ...DEFAULT_PROFILE, ...parsed, domain: validDomain };
            }
        } catch (e) {
            console.error('Error loading user profile from storage', e);
        }
        return DEFAULT_PROFILE;
    });

    const [theme, setThemeState] = useState<ThemeMode>(() => {
        try {
            const saved = localStorage.getItem(THEME_STORAGE_KEY);
            const wasExplicitlySelected = localStorage.getItem(THEME_USER_SELECTED_KEY) === 'true';
            if (saved === 'light') return 'light';
            if (saved === 'dark' && wasExplicitlySelected) return 'dark';
        } catch {}
        return 'light';
    });

    const [appMode, setAppModeState] = useState<AppMode>(() => {
        try {
            const saved = localStorage.getItem(APP_MODE_STORAGE_KEY);
            if (saved === 'lite' || saved === 'pro') return saved;
        } catch {}
        return 'lite'; // Default to Lite mode
    });

    const [isSettingsOpen, setIsSettingsOpen] = useState(false);

    useEffect(() => {
        try {
            document.documentElement.setAttribute('data-theme', theme);
            localStorage.setItem(THEME_STORAGE_KEY, theme);
        } catch (e) {
            console.error('Error persisting theme', e);
        }
    }, [theme]);

    useEffect(() => {
        try {
            document.documentElement.setAttribute('data-app-mode', appMode);
            localStorage.setItem(APP_MODE_STORAGE_KEY, appMode);
        } catch (e) {
            console.error('Error persisting app mode', e);
        }
    }, [appMode]);

    useEffect(() => {
        try {
            localStorage.setItem(STORAGE_KEY, JSON.stringify(user));
        } catch (e) {
            console.error('Error persisting user profile', e);
        }
    }, [user]);

    const rememberThemeChoice = () => {
        try {
            localStorage.setItem(THEME_USER_SELECTED_KEY, 'true');
        } catch {}
    };

    const toggleTheme = () => {
        rememberThemeChoice();
        setThemeState(prev => (prev === 'dark' ? 'light' : 'dark'));
    };

    const setTheme = (newTheme: ThemeMode) => {
        rememberThemeChoice();
        setThemeState(newTheme);
    };

    const toggleAppMode = () => {
        setAppModeState(prev => (prev === 'lite' ? 'pro' : 'lite'));
    };

    const setAppMode = (mode: AppMode) => {
        setAppModeState(mode);
    };

    const setDomain = (domain: DomainType) => {
        setUser(prev => ({ ...prev, domain }));
    };

    const updateProfile = (fields: Partial<UserProfile>) => {
        setUser(prev => ({ ...prev, ...fields }));
    };

    const completeOnboarding = (data: { accountName: string; organization: string; email: string; domain: DomainType }) => {
        setUser({
            accountName: data.accountName || 'Admin User',
            organization: data.organization || 'My Workspace',
            email: data.email || 'admin@konnect.ai',
            role: 'Administrator',
            domain: data.domain,
            isSetupComplete: true
        });
    };

    const resetProfile = () => {
        setUser(DEFAULT_PROFILE);
    };

    const activeDomainMeta = DOMAIN_METAS[user.domain] || DOMAIN_METAS.pharmacy;

    return (
        <UserContext.Provider
            value={{
                user,
                setDomain,
                updateProfile,
                completeOnboarding,
                resetProfile,
                isSettingsOpen,
                openSettings: () => setIsSettingsOpen(true),
                closeSettings: () => setIsSettingsOpen(false),
                activeDomainMeta,
                theme,
                toggleTheme,
                setTheme,
                appMode,
                setAppMode,
                toggleAppMode
            }}
        >
            {children}
        </UserContext.Provider>
    );
}

export function useUser() {
    const ctx = useContext(UserContext);
    if (!ctx) {
        throw new Error('useUser must be used within a UserProvider');
    }
    return ctx;
}
