import { Outlet, useMatch } from 'react-router-dom';
import WindowTitleBar from './components/WindowTitleBar';
import Sidebar from './components/Sidebar';
import TopBar from './components/TopBar';
import OnboardingModal from './components/auth/OnboardingModal';
import SettingsModal from './components/settings/SettingsModal';
import { useUser } from './context/UserContext';
import LiteRail from './components/lite/LiteRail';
import LiteTopBar from './components/lite/LiteTopBar';
import './components/lite/Lite.css';

const Shell = () => {
    const { appMode } = useUser();
    const isChatPage = useMatch('/chat') !== null;

    if (appMode === 'lite') {
        return (
            <div className="window-root lite-mode-root">
                <WindowTitleBar />

                <div className="lite-shell-container">
                    <LiteRail />

                    <div className="lite-main-wrapper">
                        <LiteTopBar />

                        <main className="lite-page-content">
                            <Outlet />
                        </main>
                    </div>
                </div>

                {/* First-time Account Setup Wizard (triggers if !isSetupComplete) */}
                <OnboardingModal />

                {/* Global Settings & Domain Switcher */}
                <SettingsModal />
            </div>
        );
    }

    return (
        <div className="window-root">
            <WindowTitleBar />

            <div className="app-container">
                <Sidebar />

                <div className="main-wrapper">
                    <TopBar />

                    <main className={isChatPage ? 'page-content page-content--chat' : 'page-content'}>
                        <Outlet />
                    </main>
                </div>
            </div>

            {/* First-time Account Setup Wizard (triggers if !isSetupComplete) */}
            <OnboardingModal />

            {/* Global Settings & Domain Switcher */}
            <SettingsModal />
        </div>
    );
};

export default Shell;
