import React, { useRef, useEffect } from 'react';
import { GeneralForm } from './components/GeneralForm';
import { ObservatoryForm } from './components/ObservatoryForm';
import { EquipmentForm } from './components/EquipmentForm';
import { ProcessingForm } from './components/ProcessingForm';
import { AdvancedForm } from './components/AdvancedForm';
import { PhoneAccessControl } from './components/PhoneAccessControl';
import { useSettingsLogic } from './hooks/useSettingsLogic';
import { Button } from '../../common/components/Button';

import { Skeleton } from '../../common/components/Skeleton';
type LogicResult = ReturnType<typeof useSettingsLogic>;

const SETTINGS_TABS = ['General', 'Observatory', 'Equipment', 'Processing', 'Phone', 'Advanced'] as const;

interface SettingsLayoutProps extends LogicResult {
    open: boolean; // needed for focus effect dependency if re-opening? Main wrapper handles mount.
    closing: boolean;
    onClose: () => void;
}

export const SettingsLayout: React.FC<SettingsLayoutProps> = ({
    activeConfigTab, setActiveConfigTab,
    secondaryWindowEnabled, handleToggleSecondaryWindow,
    controllerModeEnabled, isChangingControlMode, handleSetControlMode,
    configData, loadingConfig,
    handleConfigChange,
    hasUnsavedChanges,
    configPatch,
    handleSaveBackend,
    handleRevertBackend,
    isReindexing, reindexingStatus, reindexingProgress, handleReindex,
    closing,
    onClose
}) => {
    const closeBtnRef = useRef<HTMLButtonElement>(null);
    const contentRef = useRef<HTMLDivElement>(null);

    // Focus close button on mount
    useEffect(() => {
        const t = setTimeout(() => closeBtnRef.current?.focus(), 50);
        return () => clearTimeout(t);
    }, []);

    // Scroll reset on tab change
    useEffect(() => {
        if (contentRef.current) {
            requestAnimationFrame(() => {
                if (contentRef.current) contentRef.current.scrollTop = 0;
            });
        }
    }, [activeConfigTab]);

    return (
        <div
            className="overlay"
            role="dialog"
            aria-modal="true"
            onClick={onClose}
        >
            <div className="overlay__backdrop" aria-hidden="true" />
            <div
                className={`settings ${closing ? 'closing' : 'opening'}`}
                onClick={(e) => e.stopPropagation()}
            >
                <div className="settings__header">
                    <h2 className="settings__title">System Configuration</h2>
                    <Button
                        ref={closeBtnRef}
                        variant="ghost"
                        size="square"
                        onClick={onClose}
                        aria-label="Close settings"
                    >
                        <svg viewBox="0 0 24 24" width="20" height="20">
                            <path fill="currentColor" d="M19 6.41L17.59 5 12 10.59 6.41 5 5 6.41 10.59 12 5 17.59 6.41 19 12 13.41 17.59 19 19 17.59 13.41 12z" />
                        </svg>
                    </Button>
                </div>

                <div className="settings__body">
                    <div className="settings__sidebar">
                        {SETTINGS_TABS.map((tab) => (
                            <Button
                                key={tab}
                                variant="ghost"
                                className={`settings__tab-button ${activeConfigTab === tab ? 'settings__tab-button--active' : ''}`}
                                onClick={() => setActiveConfigTab(tab)}
                            >
                                {tab}
                            </Button>
                        ))}
                    </div>

                    <div
                        ref={contentRef}
                        className="settings__content"
                    >
                    {loadingConfig ? (
                        <Skeleton variant="keyValue" count={8} label="Loading the configuration" />
                    ) : (
                        <>
                            {activeConfigTab === 'General' && (
                                <GeneralForm
                                    secondaryWindowEnabled={secondaryWindowEnabled}
                                    handleToggleSecondaryWindow={handleToggleSecondaryWindow}
                                    configData={configData}
                                    handleConfigChange={handleConfigChange}
                                    loadingConfig={loadingConfig}
                                    isReindexing={isReindexing}
                                    reindexingStatus={reindexingStatus}
                                    reindexingProgress={reindexingProgress}
                                    onReindex={handleReindex}
                                />
                            )}
                            {activeConfigTab === 'Observatory' && (
                                <ObservatoryForm
                                    configData={configData}
                                    handleConfigChange={handleConfigChange}
                                    loadingConfig={loadingConfig}
                                    controllerModeEnabled={controllerModeEnabled}
                                    isChangingControlMode={isChangingControlMode}
                                    onSetControlMode={handleSetControlMode}
                                    hasUnsavedChanges={hasUnsavedChanges}
                                    configPatch={configPatch}
                                />
                            )}
                            {activeConfigTab === 'Equipment' && (
                                <EquipmentForm
                                    configData={configData}
                                    handleConfigChange={handleConfigChange}
                                    loadingConfig={loadingConfig}
                                />
                            )}
                            {activeConfigTab === 'Processing' && (
                                <ProcessingForm
                                    configData={configData}
                                    handleConfigChange={handleConfigChange}
                                    loadingConfig={loadingConfig}
                                />
                            )}
                            {activeConfigTab === 'Phone' && <PhoneAccessControl />}
                            {activeConfigTab === 'Advanced' && (
                                <AdvancedForm
                                    configData={configData}
                                    handleConfigChange={handleConfigChange}
                                    loadingConfig={loadingConfig}
                                />
                            )}
                        </>
                    )}

                        {/* A phone key takes effect at once, so there is nothing to save there. */}
                        {activeConfigTab !== 'Phone' && (
                            <div className="settings__footer">
                                <Button
                                    fit
                                    onClick={handleRevertBackend}
                                >
                                    Revert
                                </Button>
                                <Button
                                    variant="primary"
                                    fit
                                    onClick={handleSaveBackend}
                                >
                                    Save
                                </Button>
                            </div>
                        )}
                    </div>
                </div>
            </div>
        </div>
    );
};
