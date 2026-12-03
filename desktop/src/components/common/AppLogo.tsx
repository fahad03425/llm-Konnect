import React from 'react';

export interface AppLogoProps {
    size?: number;
    wrapSize?: number;
    showWrap?: boolean;
    className?: string;
    style?: React.CSSProperties;
}

/**
 * Primary Unified App Logo for LLM-Konnect
 * Derived from the custom window titlebar geometric AI prism logo.
 */
export const AppLogo: React.FC<AppLogoProps> = ({
    size = 18,
    wrapSize,
    showWrap = true,
    className = '',
    style
}) => {
    const svg = (
        <svg
            className="app-primary-logo-svg"
            viewBox="0 0 64 64"
            width={size}
            height={size}
            fill="none"
            style={{ display: 'block', flexShrink: 0 }}
        >
            <polygon points="34,8 17,32 29,32 31,21" fill="#06b6d4" />
            <polygon points="29,32 23,54 47,27 34,27" fill="#10b981" />
            <polygon points="34,8 31,21 47,27 43,8" fill="#8b5cf6" />
        </svg>
    );

    if (!showWrap) return svg;

    const sizeStyles = wrapSize
        ? { width: wrapSize, height: wrapSize, borderRadius: Math.round(wrapSize * 0.28) }
        : {};

    return (
        <div
            className={`app-primary-logo-wrap ${className}`}
            style={{
                display: 'inline-flex',
                alignItems: 'center',
                justifyContent: 'center',
                flexShrink: 0,
                ...sizeStyles,
                ...style
            }}
        >
            {svg}
        </div>
    );
};

export default AppLogo;
