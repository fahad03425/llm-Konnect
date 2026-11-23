import React from 'react'
import ReactDOM from 'react-dom/client'
import { BrowserRouter, Routes, Route } from 'react-router-dom'
import Shell from './Shell'
import Dashboard from './pages/Dashboard'
import ConnectSource from './pages/ConnectSource'
import Chatbot from './pages/Chatbot'
import WeeklyReport from './pages/WeeklyReport'
import UploadedFiles from './pages/UploadedFiles'
import Anomalies from './pages/Anomalies'
import { FileProvider } from './context/FileContext'
import { UserProvider, useUser } from './context/UserContext'
import { ReportProvider } from './context/ReportContext'
import { ChatProvider } from './context/ChatContext'
import { SpeechProvider } from './context/SpeechContext'
import { AuthProvider, useAuth } from './context/AuthContext'
import { FirstRunSetup } from './components/auth/FirstRunSetup'
import { SignInScreen } from './components/auth/SignInScreen'
import { LockOverlay } from './components/auth/LockOverlay'
import { ForgotPasswordModal } from './components/auth/ForgotPasswordModal'
import { CleanStartModal } from './components/auth/CleanStartModal'
import './index.css'

class GlobalErrorBoundary extends React.Component<{ children: React.ReactNode }, { hasError: boolean; error: Error | null }> {
  constructor(props: { children: React.ReactNode }) {
    super(props);
    this.state = { hasError: false, error: null };
  }
  static getDerivedStateFromError(error: Error) {
    return { hasError: true, error };
  }
  render() {
    if (this.state.hasError) {
      return (
        <div style={{
          minHeight: '100vh',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          background: '#0F172A',
          color: '#F8FAFC',
          fontFamily: 'Inter, system-ui, -apple-system, sans-serif',
          padding: '2rem'
        }}>
          <div style={{
            maxWidth: '540px',
            width: '100%',
            background: '#1E293B',
            borderRadius: '16px',
            border: '1px solid #334155',
            padding: '2.5rem',
            boxShadow: '0 20px 25px -5px rgba(0, 0, 0, 0.5)'
          }}>
            <div style={{ fontSize: '2rem', marginBottom: '1rem' }}>⚠️</div>
            <h2 style={{ fontSize: '1.4rem', fontWeight: 700, margin: '0 0 0.5rem 0', color: '#F1F5F9' }}>
              LLM-Konnect Application Notice
            </h2>
            <p style={{ color: '#94A3B8', fontSize: 'var(--text-size-body)', lineHeight: '1.5', margin: '0 0 1.25rem 0' }}>
              The application encountered an unexpected interface error. Your data and knowledge base remain safe.
            </p>
            <div style={{
              background: '#0F172A',
              padding: '0.85rem 1rem',
              borderRadius: '8px',
              border: '1px solid #334155',
              fontFamily: 'monospace',
              fontSize: 'var(--text-size-label)',
              color: '#F87171',
              wordBreak: 'break-word',
              marginBottom: '1.75rem'
            }}>
              {this.state.error?.message || 'Unknown runtime error'}
            </div>
            <div style={{ display: 'flex', gap: '0.75rem', flexWrap: 'wrap' }}>
              <button
                onClick={() => {
                  try {
                    sessionStorage.clear();
                  } catch {}
                  window.location.href = '/';
                }}
                style={{
                  background: '#0D7377',
                  color: '#FFFFFF',
                  border: 'none',
                  borderRadius: '8px',
                  padding: '0.65rem 1.25rem',
                  fontSize: 'var(--text-size-control)',
                  fontWeight: 600,
                  cursor: 'pointer'
                }}
              >
                Clear Wizard Cache &amp; Home
              </button>
              <button
                onClick={() => window.location.reload()}
                style={{
                  background: 'transparent',
                  color: '#94A3B8',
                  border: '1px solid #475569',
                  borderRadius: '8px',
                  padding: '0.65rem 1.25rem',
                  fontSize: 'var(--text-size-control)',
                  fontWeight: 500,
                  cursor: 'pointer'
                }}
              >
                Reload Window
              </button>
            </div>
          </div>
        </div>
      );
    }
    return this.props.children;
  }
}

function DomainWorkspace() {
  const { user } = useUser();
  return (
    <FileProvider key={user.domain}>
      <ChatProvider>
        <SpeechProvider>
          <ReportProvider>
            <BrowserRouter>
              <Routes>
                <Route path="/" element={<Shell />}>
                  <Route index element={<Dashboard />} />
                  <Route path="connect" element={<ConnectSource />} />
                  <Route path="files" element={<UploadedFiles />} />
                  <Route path="chat" element={<Chatbot />} />
                  <Route path="weekly-report" element={<WeeklyReport />} />
                  <Route path="anomalies" element={<Anomalies />} />
                </Route>
              </Routes>
            </BrowserRouter>
          </ReportProvider>
        </SpeechProvider>
      </ChatProvider>
    </FileProvider>
  );
}

function AuthGate() {
  const { authState } = useAuth();
  const [isCleanStartOpen, setIsCleanStartOpen] = React.useState(false);

  if (authState === 'uninitialized') {
    return <FirstRunSetup />;
  }

  if (authState === 'signed_out') {
    return (
      <>
        <SignInScreen onOpenCleanStart={() => setIsCleanStartOpen(true)} />
        <CleanStartModal isOpen={isCleanStartOpen} onClose={() => setIsCleanStartOpen(false)} />
      </>
    );
  }

  if (authState === 'recovering') {
    return <ForgotPasswordModal />;
  }

  return (
    <>
      <DomainWorkspace />
      <LockOverlay />
    </>
  );
}

ReactDOM.createRoot(document.getElementById('root') as HTMLElement).render(
  <React.StrictMode>
    <GlobalErrorBoundary>
      <AuthProvider>
        <UserProvider>
          <AuthGate />
        </UserProvider>
      </AuthProvider>
    </GlobalErrorBoundary>
  </React.StrictMode>,
)
