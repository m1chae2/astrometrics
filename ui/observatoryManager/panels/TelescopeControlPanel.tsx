/**
 * @file TelescopeControlPanel.tsx
 * @description The Telescope Control panel. It holds everything that starts
 * alignment, tracking, guiding or parking, together with the limits that can
 * stop them, on three tabs: "Mount" (the target picker with Slew to Target, then the alignment, tracking, guiding
 * and capture buttons), "Manual" (the direction pad, slew speed and a slew to coordinates) and "Limits" (four
 * short sections: Alignment and Guiding settings, then the Altitude and Hour
 * angle limits with one shared form and Apply button). One "Why unavailable?"
 * button in the header explains why the controls are greyed, and every tab
 * greys its live controls the same way. The tabs follow the WAI-ARIA tab
 * pattern. Park and Unpark are in the header, on every tab. The settings values live in the parent, so they survive a tab switch.
 */

import React, { useState } from 'react';
import { SectionPanel } from '../../common/components/SectionPanel';
import { TabPanel, Tabs, type TabDefinition } from '../../common/components/Tabs';
import { CommandGate, WhyUnavailableButton } from '../CommandGate';
import { TelescopeControl } from './TelescopeControl';
import { useOptionalAstrometrics } from '../../common/context/AstrometricsContext';
import { TargetSlewRow, type TargetSlewRowProps } from './TargetSlewRow';
import { CoordinateSlew } from './CoordinateSlew';
import { DirectionalControl, DEFAULT_SLEW_RATE } from './DirectionalControl';
import { ParkButtons } from './ParkButtons';
import { TrackingSettings } from './TrackingSettings';
import { LimitSettings, useSafetyLimitsForm } from './LimitSettings';

/** The three tabs of the panel, in order. */
const TELESCOPE_CONTROL_TABS: TabDefinition[] = [
    { id: 'controls', label: 'Mount' },
    { id: 'manual', label: 'Manual' },
    { id: 'limits', label: 'Limits' },
];

/** Prefix that keeps the tab element ids unique on the page. */
const TELESCOPE_CONTROL_TABS_ID_PREFIX = 'telescope-control';

/** The guider that the app itself runs. */
const APP_GUIDER = 'simulator';

/** Why Start Capture is greyed while the telescope points at no target. */
const NO_CAPTURE_TARGET_REASON = 'The telescope is not pointing at a target. Slew to a target first.';

/** Whether one capability may be commanded, and the reason when it may not. */
export interface CapabilityGate {
    /** True when the app may not command this capability. */
    disabled: boolean;
    /** Why it is off; shown by the info button. */
    reason: string;
}

/** The gate of each group of controls in the panel. A group left out follows the panel's own gate. */
export interface TelescopeCapabilityGates {
    /** Mount: tracking, park, direction pad and the limits. */
    mount?: CapabilityGate;
    /** Alignment: the start and stop buttons and the alignment settings. */
    alignment?: CapabilityGate;
    /** Guiding: the guiding settings. */
    guiding?: CapabilityGate;
    /** Capture: the Start Capture and Stop Capture buttons. */
    capture?: CapabilityGate;
}

export interface TelescopeControlPanelProps {
    isTracking: boolean;
    isParked: boolean;
    onSetTracking: (enabled: boolean) => Promise<unknown> | void;
    onPark: () => Promise<unknown> | void;
    onUnpark: () => Promise<unknown> | void;
    onStartAlignment?: () => Promise<unknown> | void;
    onStopAlignment?: () => Promise<unknown> | void;
    /** Why Start Alignment is greyed while no target is picked. Null or empty when it can run. */
    startAlignmentBlockedReason?: string | null;
    isAligningActive?: boolean;

    /** The target picker and Slew to Target at the top of the Mount tab, without their gate. */
    targetSlew?: Omit<TargetSlewRowProps, 'disabled' | 'disabledReason'>;

    // Guiding (Start Guiding and Stop Guiding on the Mount tab)
    onStartGuiding?: () => Promise<unknown> | void;
    onStopGuiding?: () => Promise<unknown> | void;
    /** True while the guider guides. */
    isGuiding?: boolean;

    // Capture (Start Capture and Stop Capture on the Mount tab)
    /** Starts the open-ended capture on the target the telescope points at. */
    onStartCapture?: () => Promise<boolean> | boolean | void;
    /** Stops the capture the app started. */
    onStopCapture?: () => Promise<boolean> | boolean | void;
    /** True while a capture job runs. */
    isCapturing?: boolean;
    /** The target the telescope points at, if any. Start Capture needs one. */
    captureTargetName?: string;

    // Manual slew (the direction pad on the Manual tab)
    onStartMove: (direction: string) => void;
    onStopMove: (direction: string) => void;
    onSetSlewRate: (rate: number) => void;
    onStop: () => unknown;
    /** Slews to a place on the sky, in hours and degrees. */
    onSlewToCoordinates?: (raHours: number, decDeg: number) => Promise<unknown> | void;

    // Alignment settings
    accuracy?: number;
    settleTime?: number;
    onAccuracyChange?: (value: number) => void;
    onSettleTimeChange?: (value: number) => void;

    // Guiding settings
    guidingExposure?: number;
    guidingGain?: number;
    onGuidingExposureChange?: (value: number) => void;
    onGuidingGainChange?: (value: number) => void;

    /** True when the app may not command the equipment. The live controls are then greyed out. */
    commandsDisabled?: boolean;
    /** Why commands are off; shown by the header button. */
    commandsDisabledReason?: string;
    /** Whether Park and Stop are off. They follow the mount's gate when left out. */
    safetyDisabled?: boolean;
    /** Per-capability gates. A group left out uses `commandsDisabled`. */
    capabilityGates?: TelescopeCapabilityGates;
}

/**
 * The Telescope Control panel with its three tabs.
 * @param props See {@link TelescopeControlPanelProps}.
 * @return The panel.
 */
export const TelescopeControlPanel: React.FC<TelescopeControlPanelProps> = ({
    isTracking,
    isParked,
    onSetTracking,
    onPark,
    onUnpark,
    onStartAlignment,
    onStopAlignment,
    startAlignmentBlockedReason,
    targetSlew,
    isAligningActive = false,
    onStartGuiding,
    onStopGuiding,
    isGuiding = false,
    onStartCapture,
    onStopCapture,
    isCapturing = false,
    captureTargetName,
    onStartMove,
    onStopMove,
    onSetSlewRate,
    onStop,
    onSlewToCoordinates,
    accuracy,
    settleTime,
    onAccuracyChange,
    onSettleTimeChange,
    guidingExposure,
    guidingGain,
    onGuidingExposureChange,
    onGuidingGainChange,
    commandsDisabled = false,
    commandsDisabledReason = '',
    safetyDisabled,
    capabilityGates = {},
}) => {
    // Each group of controls follows its own capability; a missing one follows the panel's gate.
    const panelGate: CapabilityGate = { disabled: commandsDisabled, reason: commandsDisabledReason };
    const mountGate = capabilityGates.mount ?? panelGate;
    const alignmentGate = capabilityGates.alignment ?? panelGate;
    const guidingGate = capabilityGates.guiding ?? panelGate;
    const captureGate = capabilityGates.capture ?? panelGate;
    // The header button explains the global reason whenever any group is greyed.
    const anyGroupDisabled = [mountGate, alignmentGate, guidingGate, captureGate].some((gate) => gate.disabled);
    const [selectedTab, setSelectedTab] = useState('controls');
    // The slew rate lives here, so the slider keeps it when the Manual tab is closed and opened.
    const [slewRate, setSlewRate] = useState<number>(DEFAULT_SLEW_RATE);
    /** Remembers the chosen rate and passes it on to the mount. */
    const handleSlewRateChange = (rate: number): void => {
        setSlewRate(rate);
        onSetSlewRate(rate);
    };
    // One form for both limit sections, so an unsaved edit survives a tab switch.
    const limitsForm = useSafetyLimitsForm(mountGate.disabled);
    // Why the backend says guiding cannot be started now: text, or null when it can. A backend that was not
    // restarted yet sends nothing, and then only its own guider for trying things out runs in the app.
    const status = useOptionalAstrometrics()?.telescope as { guidingStartRefusal?: string | null } | undefined;
    const refusal = status?.guidingStartRefusal;
    const isOldBackend = refusal === undefined;
    const lacksGuider = isOldBackend && limitsForm.telescope?.guiding_protocol !== APP_GUIDER;

    /**
     * Draws the settings of one group inside a command gate.
     * @param section Which settings to show.
     * @return The gated settings.
     */
    const renderSettings = (section: 'alignment' | 'guiding') => {
        const gate = section === 'alignment' ? alignmentGate : guidingGate;
        return (
        <CommandGate
            disabled={gate.disabled}
            reason={gate.reason}
            renderChildren={(reasonId) => (
                <TrackingSettings
                    section={section}
                    disabled={gate.disabled}
                    disabledReasonId={reasonId}
                    accuracy={accuracy}
                    settleTime={settleTime}
                    onAccuracyChange={onAccuracyChange}
                    onSettleTimeChange={onSettleTimeChange}
                    guidingExposure={guidingExposure}
                    guidingGain={guidingGain}
                    onGuidingExposureChange={onGuidingExposureChange}
                    onGuidingGainChange={onGuidingGainChange}
                />
            )}
        />
        );
    };

    return (
        <SectionPanel
            title="Telescope Control"
            className="observatory-top-row__fit telescope-control-panel"
            headerContent={(
                <div className="telescope-control-panel__header">
                    <ParkButtons isParked={isParked} onPark={onPark} onUnpark={onUnpark} disabled={mountGate.disabled}
                        parkDisabled={safetyDisabled} />
                    <WhyUnavailableButton disabled={commandsDisabled || anyGroupDisabled} reason={commandsDisabledReason} />
                </div>
            )}
        >
            <Tabs
                tabs={TELESCOPE_CONTROL_TABS}
                selectedId={selectedTab}
                onChange={setSelectedTab}
                ariaLabel="Telescope control groups"
                idPrefix={TELESCOPE_CONTROL_TABS_ID_PREFIX}
                className="telescope-control-tabs"
            />
            <TabPanel idPrefix={TELESCOPE_CONTROL_TABS_ID_PREFIX} tabId="controls" selected={selectedTab === 'controls'}>
                <div className="mount-tab">
                    {targetSlew && <TargetSlewRow {...targetSlew} disabled={mountGate.disabled} disabledReason={mountGate.reason} />}
                    <CommandGate
                        disabled={mountGate.disabled || alignmentGate.disabled || guidingGate.disabled || captureGate.disabled}
                        reason={[mountGate, alignmentGate, guidingGate, captureGate].find((gate) => gate.disabled)?.reason ?? ''}
                    >
                        <TelescopeControl
                            disabled={mountGate.disabled}
                            alignmentDisabled={alignmentGate.disabled}
                            isTracking={isTracking}
                            onSetTracking={onSetTracking}
                            onStartAlignment={onStartAlignment}
                            onStopAlignment={onStopAlignment}
                            startAlignmentBlockedReason={startAlignmentBlockedReason}
                            isAligningActive={isAligningActive}
                            guidingDisabled={guidingGate.disabled || lacksGuider}
                            startGuidingBlockedReason={refusal}
                            isGuiding={isGuiding}
                            onStartGuiding={onStartGuiding}
                            onStopGuiding={onStopGuiding}
                            captureDisabled={captureGate.disabled}
                            isCapturing={isCapturing}
                            onStartCapture={onStartCapture}
                            onStopCapture={onStopCapture}
                            startCaptureBlockedReason={captureTargetName ? null : NO_CAPTURE_TARGET_REASON}
                        />
                    </CommandGate>
                </div>
            </TabPanel>
            <TabPanel idPrefix={TELESCOPE_CONTROL_TABS_ID_PREFIX} tabId="manual" selected={selectedTab === 'manual'}>
                <div className="manual-tab">
                    <CommandGate disabled={mountGate.disabled} reason={mountGate.reason}>
                        <DirectionalControl
                            disabled={mountGate.disabled}
                            onStartMove={onStartMove}
                            onStopMove={onStopMove}
                            slewRate={slewRate}
                            onSetSlewRate={handleSlewRateChange}
                            onStop={onStop}
                            stopDisabled={safetyDisabled}
                        />
                        <CoordinateSlew disabled={mountGate.disabled} onSlew={onSlewToCoordinates} />
                    </CommandGate>
                </div>
            </TabPanel>
            <TabPanel idPrefix={TELESCOPE_CONTROL_TABS_ID_PREFIX} tabId="limits" selected={selectedTab === 'limits'}>
                <div className="limits-tab">
                    <section className="limits-tab__section" aria-labelledby="limits-alignment-heading">
                        <h4 id="limits-alignment-heading" className="limits-tab__heading">Alignment</h4>
                        {renderSettings('alignment')}
                    </section>
                    <section className="limits-tab__section" aria-labelledby="limits-guiding-heading">
                        <h4 id="limits-guiding-heading" className="limits-tab__heading">Guiding</h4>
                        {renderSettings('guiding')}
                    </section>
                    <section className="limits-tab__section limits-tab__section--wide">
                        <LimitSettings form={limitsForm} group="all" disabled={mountGate.disabled} reason={mountGate.reason} />
                    </section>
                </div>
            </TabPanel>
        </SectionPanel>
    );
};
