import React from 'react';
import { TelescopeControlPanel, type CapabilityGate, type TelescopeCapabilityGates } from './panels/TelescopeControlPanel';
import { CameraPanel } from './panels/CameraPanel';
import { GuidingTrendsPlot } from './panels/GuidingStatusPanel';
import { AlignmentGuidingTabs } from './panels/AlignmentGuidingTabs';
import { GuidingSample, AlignmentAttempt } from '../common/types/backendTypes';
import { CalibrationLibraryPanel } from './calibration/CalibrationLibraryPanel';
import type { TargetSlewRowProps } from './panels/TargetSlewRow';
import type { CameraProfile } from '../common/hooks/useEquipmentConfiguration';
import '../common/styles/scrollbars.css';
import '../common/styles/panels.css';

export interface ControlPanelProps {
    // Pass-through props
    isTracking: boolean;
    isParked: boolean;

    onStartMove: (direction: string) => void;
    onStopMove: (direction: string) => void;
    onSetSlewRate: (rate: number) => void;
    onStop: () => unknown;
    onSetTracking: (enabled: boolean) => Promise<unknown> | void;
    onPark: () => Promise<unknown> | void;
    onUnpark: () => Promise<unknown> | void;
    /** Starts the open-ended capture on the target the telescope points at. */
    onStartCapture?: () => Promise<boolean> | boolean | void;
    /** Stops the capture the app started. */
    onStopCapture?: () => Promise<boolean> | boolean | void;
    /** True while a capture job runs. */
    isCapturing?: boolean;
    /** The target the telescope points at, if any. */
    captureTargetName?: string;
    guidingHistory: GuidingSample[];
    alignmentAttempts?: AlignmentAttempt[];

    // Alignment settings
    accuracy?: number;
    settleTime?: number;
    onAccuracyChange?: (value: number) => void;
    onSettleTimeChange?: (value: number) => void;

    /** The target picker and Slew to Target of the Telescope Control panel. */
    targetSlew?: Omit<TargetSlewRowProps, 'disabled' | 'disabledReason'>;

    // Guiding and slewing
    onStartGuiding?: () => Promise<unknown> | void;
    onStopGuiding?: () => Promise<unknown> | void;
    /** True while the guider guides. */
    isGuiding?: boolean;
    /** Slews to a place on the sky, in hours and degrees. */
    onSlewToCoordinates?: (raHours: number, decDeg: number) => Promise<unknown> | void;

    // Guide settings
    guidingExposure?: number;
    guidingGain?: number;
    onGuidingExposureChange?: (value: number) => void;
    onGuidingGainChange?: (value: number) => void;

    // Alignment control
    onStartAlignment?: () => Promise<unknown> | void;
    onStopAlignment?: () => Promise<unknown> | void;
    /** Why Start Alignment is greyed while no target is picked. Null or empty when it can run. */
    startAlignmentBlockedReason?: string | null;
    isAligningActive?: boolean;

    /** True when the app may not command the equipment. The command controls are then greyed out. */
    commandsDisabled?: boolean;
    /** Why commands are off; shown when the user hovers a greyed control. */
    commandsDisabledReason?: string;
    /** Whether Park and Stop are off. They follow the mount's gate when left out. */
    safetyDisabled?: boolean;
    /** Per-capability gates for the Telescope Control panel. */
    capabilityGates?: TelescopeCapabilityGates;
    /** Whether the focuser may be moved. */
    focuserGate: CapabilityGate;
    /** Whether Refocus may be pressed. A running session does not turn it off. */
    refocusGate?: CapabilityGate;
    /** Whether the camera's cooler may be set. */
    coolingGate: CapabilityGate;

    /** The camera profiles, whose noise the Calibration Library shows. */
    cameras: CameraProfile[];
    /** Whether the camera profiles are still loading. */
    camerasLoading: boolean;
    /** The error text of a failed camera read, or null. */
    camerasError: string | null;
    /** Reads the camera profiles again. */
    onRetryCameras: () => void;
}

/**
 * ControlPanel component.
 *
 * Aggregates all telescope and observatory control sub-panels into a single
 * layout component. Handles passing down props and callback functions to
 * individual control widgets.
 */
export const ControlPanel: React.FC<ControlPanelProps> = ({
    isTracking,
    isParked,
    onStartMove,
    onStopMove,
    onSetSlewRate,
    onStop,
    onSetTracking,
    onPark,
    onUnpark,
    onStartCapture,
    onStopCapture,
    onStartGuiding,
    onStopGuiding,
    onSlewToCoordinates,
    targetSlew,
    isGuiding = false,
    isCapturing = false,
    captureTargetName,
    guidingHistory,
    alignmentAttempts = [],
    accuracy,
    settleTime,
    onAccuracyChange,
    onSettleTimeChange,
    guidingExposure,
    guidingGain,
    onGuidingExposureChange,
    onGuidingGainChange,
    onStartAlignment,
    onStopAlignment,
    startAlignmentBlockedReason,
    isAligningActive = false,
    commandsDisabled = false,
    commandsDisabledReason = '',
    safetyDisabled,
    capabilityGates,
    focuserGate,
    refocusGate,
    coolingGate,
    cameras,
    camerasLoading,
    camerasError,
    onRetryCameras,
}) => {
    return (
        <div className="panel-group observatory-center">
            {/* Three rows, from what is controlled to what is looked up: Telescope Control and Camera; the guiding panels; the Calibration Library. */}
            <div className="observatory-top-block">
                <TelescopeControlPanel
                    isTracking={isTracking}
                    isParked={isParked}
                    onSetTracking={onSetTracking}
                    onPark={onPark}
                    onUnpark={onUnpark}
                    onStartAlignment={onStartAlignment}
                    onStopAlignment={onStopAlignment}
                    startAlignmentBlockedReason={startAlignmentBlockedReason}
                    isAligningActive={isAligningActive}
                    onStartCapture={onStartCapture}
                    onStopCapture={onStopCapture}
                    onStartGuiding={onStartGuiding}
                    onStopGuiding={onStopGuiding}
                    onSlewToCoordinates={onSlewToCoordinates}
                    targetSlew={targetSlew}
                    isGuiding={isGuiding}
                    isCapturing={isCapturing}
                    captureTargetName={captureTargetName}
                    onStartMove={onStartMove}
                    onStopMove={onStopMove}
                    onSetSlewRate={onSetSlewRate}
                    onStop={onStop}
                    accuracy={accuracy}
                    settleTime={settleTime}
                    onAccuracyChange={onAccuracyChange}
                    onSettleTimeChange={onSettleTimeChange}
                    guidingExposure={guidingExposure}
                    guidingGain={guidingGain}
                    onGuidingExposureChange={onGuidingExposureChange}
                    onGuidingGainChange={onGuidingGainChange}
                    commandsDisabled={commandsDisabled}
                    commandsDisabledReason={commandsDisabledReason}
                    safetyDisabled={safetyDisabled}
                    capabilityGates={capabilityGates}
                />

                <CameraPanel cooling={coolingGate} focuser={focuserGate} refocus={refocusGate} filter={capabilityGates?.capture ?? { disabled: commandsDisabled, reason: commandsDisabledReason }} />
            </div>

            {/* Guiding Row: Trends | Alignment and Guiding (two tabs) */}
            <div className="panel__row flex-fill observatory-guiding-row">
                <GuidingTrendsPlot history={guidingHistory} />
                <AlignmentGuidingTabs alignmentAttempts={alignmentAttempts} guidingHistory={guidingHistory} />
            </div>

            {/* The library's table scrolls inside it. */}
            <CalibrationLibraryPanel
                cameras={cameras}
                camerasLoading={camerasLoading}
                camerasError={camerasError}
                onReloadCameras={onRetryCameras}
            />
        </div>
    );
};
