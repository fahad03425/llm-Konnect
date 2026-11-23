import React, { useState } from 'react';
import { ChevronDown, ChevronRight } from 'lucide-react';

interface AdvancedSectionProps {
    label?: string;
    badge?: string;
    defaultOpen?: boolean;
    children: React.ReactNode;
}

export const AdvancedSection: React.FC<AdvancedSectionProps> = ({
    label = 'Advanced settings',
    badge = 'For power users',
    defaultOpen = false,
    children,
}) => {
    const [open, setOpen] = useState(defaultOpen);

    return (
        <div className={`settings-advanced ${open ? 'is-open' : ''}`}>
            <button
                type="button"
                className="settings-advanced-toggle"
                onClick={() => setOpen(prev => !prev)}
                aria-expanded={open}
            >
                <span className="settings-advanced-toggle-left">
                    {open ? <ChevronDown size={15} /> : <ChevronRight size={15} />}
                    <span>{label}</span>
                </span>
                {badge && <span className="settings-advanced-badge">{badge}</span>}
            </button>
            {open && <div className="settings-advanced-content">{children}</div>}
        </div>
    );
};

export default AdvancedSection;
