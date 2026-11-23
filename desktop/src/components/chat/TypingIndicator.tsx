import { Bot, Square } from 'lucide-react';

interface TypingIndicatorProps {
    onStop?: () => void;
}

export const TypingIndicator = ({ onStop }: TypingIndicatorProps) => (
    <div className="message-wrapper assistant">
        <div className="message-content typing-message">
            <div className="avatar bot">
                <Bot size={16} />
            </div>
            <div className="typing-bubble">
                <span className="typing-status" role="status">
                    <span className="typing-dot" aria-hidden="true" />
                    Generating answer…
                </span>
                {onStop && (
                    <button
                        type="button"
                        className="btn-typing-stop"
                        onClick={onStop}
                        aria-label="Stop generation"
                    >
                        <Square size={9} fill="currentColor" aria-hidden="true" />
                        <span>Stop</span>
                    </button>
                )}
            </div>
        </div>
    </div>
);
