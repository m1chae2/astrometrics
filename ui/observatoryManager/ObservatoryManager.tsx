import React from 'react';
import { useTargetListLogic } from '../common/hooks/useTargetListLogic';
import { ControlPanel } from './ControlPanel';
import { targetOptions } from './panels/TargetSlewRow';
import { useSlewableTargets } from './hooks/useSlewableTargets';
import { usePickedStar } from './hooks/usePickedStar';
import type { CapabilityGate, TelescopeCapabilityGates } from './panels/TelescopeControlPanel';
import { ObservatoryCapability } from '../common/types/backendTypes';
import { IndiStatusPanel } from './IndiStatusPanel';
import { useIsGuiding } from './hooks/useIsGuiding';
import { useTargetContext } from '../common/context/TargetContext';
import { useTelescopeStatus } from '../common/hooks/useTelescopeStatus';
import { useFreshGuidingHistory } from '../common/hooks/useFreshGuidingHistory';
import { guidingStateWord } from '../common/utils/guidingState';
import { GenericDisplayLayout } from '../common/components/GenericDisplayLayout';
import { useObservatoryControl } from './hooks/useObservatoryControl';
import { useRemoteStatusContext } from '../common/context/RemoteStatusContext';
import { useAstrometrics } from '../common/context/AstrometricsContext';
import { useReportModeReady } from '../common/utils/appBootReadiness';
import { useCommandAvailability } from '../common/hooks/useCommandAvailability';
import { useEquipmentConfiguration } from '../common/hooks/useEquipmentConfiguration';
import { ObservatoryNightContext } from './ObservatoryNightContext';
import { useObservatoryNightPicker } from './hooks/useObservatoryNightPicker';

import './observatoryManager.css';

/** Why the controls are off while a session runs or is paused. */
const SESSION_REASON = 'A session is running or paused.';

/** Why Start Alignment is greyed while no target is picked. */
const NO_TARGET_REASON = 'Pick a target first.';

/**
 * ObservatoryManager component.
 *
 * The main container for the Observatory/Telescope management interface.
 * Orchestrates target selection, telescope control, and status monitoring.
 * The view has two columns: the controls and plots, and on the right how the equipment is doing.
 * The night picker in the Performance panel chooses what the whole view shows: "Live" or one past
 * observing night. For a past night, a banner says so, the controls that command equipment or
 * change the library are greyed with the reason, and the panels show that night's data.
 */
export const ObservatoryManager: React.FC = () => {
    const {
        selectedTarget,
        pendingTarget,
        setPendingTarget,
        reloadKey,
        setSelectedTarget,
    } = useTargetContext();

    const { remoteTargets } = useRemoteStatusContext();
    // The library's targets for the picker. This also gives the app a target when none is picked.
    const { targets } = useTargetListLogic(reloadKey, pendingTarget, selectedTarget, setPendingTarget, setSelectedTarget, remoteTargets);

    // The night picker of the Performance panel. Panels read the choice from the context below.
    const nightPicker = useObservatoryNightPicker();
    const { isLive, liveOnlyReason } = nightPicker.value;

    const { trackingStatus, telemetry, telescopeConnection } = useTelescopeStatus();
    const { telescope, session } = useAstrometrics();
    // The last samples stay in the status after guiding ends, so only fresh ones count as live.
    const liveGuidingHistory = useFreshGuidingHistory(
        telemetry.guidingHistory, telescopeConnection !== false, guidingStateWord(telescope?.guiding_state) !== null,
    );
    // Equipment commands stay off until the library says this app may send them.
    const availability = useCommandAvailability();
    const equipment = useEquipmentConfiguration();
    // No fetch-once "loading" concept here (this view is live telemetry, not a
    // one-shot data load, and AstrometricsContext seeds `telescope` with a
    // placeholder object rather than null/undefined, so there's no clean
    // "first real telemetry" signal to key off). `connected` reflects the
    // actual websocket handshake with the backend, so it's a genuine
    // "this view now has a real data source" signal rather than firing the
    // instant the component mounts.
    // A capture job in the shared job list means a capture is running. That list is the app's one
    // poll of job progress, so this adds no polling of its own.
    const { connected, activeJobs } = useAstrometrics();
    const isSessionRunning = !!session?.controls_locked;
    const isCapturing = activeJobs.some((job) => job.job_type === 'capture');
    useReportModeReady('Observatory Manager', connected);
    const isGuiding = useIsGuiding();

    // Custom hook for control logic
    const {
        guidingExposure,
        setGuidingExposure,
        guidingGain,
        setGuidingGain,
        handlers
    } = useObservatoryControl();

    /**
     * Selects the target picked on the Mount tab. Slew to Target and Start Alignment both use it,
     * so both the selected and the pending id change.
     * @param targetId The id of the picked target.
     */
    const handleTargetSelect = React.useCallback((targetId: string) => {
        setSelectedTarget(targetId);
        setPendingTarget(targetId);
    }, [setSelectedTarget, setPendingTarget]);
    // The pick may be a star, picked on another screen.
    const pickedStar = usePickedStar(selectedTarget || null, targets);
    const libraryOptions = React.useMemo(() => targetOptions(targets, selectedTarget || null)
        .map((option) => (option.id === pickedStar?.id ? { ...option, label: pickedStar.name } : option)),
    [targets, selectedTarget, pickedStar]);
    // Only what the mount would take now is offered.
    const pickerOptions = useSlewableTargets(libraryOptions, pickedStar);

    // Equipment commands also stay off while a past night is shown.
    // While a session runs or is paused, only Park and Stop command the equipment.
    const unavailableReason = !isLive ? liveOnlyReason : availability.reason;
    const commandsDisabled = !availability.canCommand || !isLive || isSessionRunning;
    const commandsDisabledReason = isSessionRunning ? SESSION_REASON : unavailableReason;
    // Park and Stop are always on during a session.
    const safetyDisabled = !isSessionRunning
        && (!availability.canCommandCapability(ObservatoryCapability.MOUNT_CONTROL) || !isLive);
    // A raw device property belongs to no capability. The library takes it unless the app has none at all.
    const canCommandAnything = Object.values(ObservatoryCapability).some(availability.canCommandCapability);
    // Each group of controls follows its own capability, so a delegated focuser does not grey the mount.
    const gateFor = (capability: ObservatoryCapability): CapabilityGate => ({
        disabled: !availability.canCommandCapability(capability) || !isLive || isSessionRunning,
        reason: isSessionRunning ? SESSION_REASON
            : !isLive ? liveOnlyReason : availability.reasonForCapability(capability),
    });
    const capabilityGates: TelescopeCapabilityGates = {
        mount: gateFor(ObservatoryCapability.MOUNT_CONTROL),
        alignment: gateFor(ObservatoryCapability.PLATE_SOLVE_ALIGNMENT),
        guiding: gateFor(ObservatoryCapability.AUTOGUIDING),
        capture: gateFor(ObservatoryCapability.CAPTURE_ORCHESTRATION),
    };

    const controlPanel = (
        <ControlPanel
            isTracking={trackingStatus === 'Tracking'}
            // Parked at the wrong place is neither parked nor unparked.
            isParked={trackingStatus === 'Parked elsewhere' ? null : trackingStatus === 'Parked'}
            onStartMove={handlers.onStartMove}
            onStopMove={handlers.onStopMove}
            onSetSlewRate={handlers.onSetSlewRate}
            onStop={handlers.onStop}
            onSetTracking={handlers.onSetTracking}
            onPark={handlers.onPark}
            onUnpark={handlers.onUnpark}
            onStartCapture={() => handlers.onStartCapture(telemetry.targetName)}
            onStopCapture={handlers.onStopCapture}
            onStartGuiding={handlers.onStartGuiding}
            onStopGuiding={handlers.onStopGuiding}
            isGuiding={isGuiding}
            onSlewToCoordinates={handlers.onSlewToCoordinates}
            targetSlew={{
                options: pickerOptions,
                selectedId: selectedTarget || null,
                onSelect: handleTargetSelect,
                // The library knows a star only by its position.
                onSlew: (id) => (pickedStar && id === pickedStar.id
                    ? handlers.onSlewToCoordinates(pickedStar.ra / 15, pickedStar.dec)
                    : handlers.onSlewToTarget(id)),
            }}
            isCapturing={isCapturing}
            captureTargetName={telemetry.targetName}
            guidingHistory={liveGuidingHistory}
            guidingExposure={guidingExposure}
            guidingGain={guidingGain}
            onGuidingExposureChange={setGuidingExposure}
            onGuidingGainChange={setGuidingGain}
            alignmentAttempts={telemetry.alignmentAttempts || []}
            onStartAlignment={() => selectedTarget ? handlers.onStartAlignment(selectedTarget) : undefined}
            startAlignmentBlockedReason={selectedTarget ? null : NO_TARGET_REASON}
            onStopAlignment={handlers.onStopAlignment}
            isAligningActive={telemetry.alignmentActive}
            commandsDisabled={commandsDisabled}
            commandsDisabledReason={commandsDisabledReason}
            safetyDisabled={safetyDisabled}
            capabilityGates={capabilityGates}
            focuserGate={gateFor(ObservatoryCapability.AUTOFOCUS)}
            // Refocus waits for the picture and the night goes on, so a session leaves it on.
            refocusGate={{
                disabled: !availability.canCommandCapability(ObservatoryCapability.AUTOFOCUS) || !isLive,
                reason: !isLive ? liveOnlyReason : availability.reasonForCapability(ObservatoryCapability.AUTOFOCUS),
            }}
            // The cooler is set as a raw device property.
            coolingGate={{
                disabled: !canCommandAnything || !isLive || isSessionRunning, reason: commandsDisabledReason,
            }}
            cameras={equipment.availableCameras}
            camerasLoading={equipment.loading}
            camerasError={equipment.error}
            onRetryCameras={equipment.reload}
        />
    );

    const statusPanel = (
        <IndiStatusPanel
            commandsDisabled={!canCommandAnything || !isLive || isSessionRunning}
            commandsDisabledReason={commandsDisabledReason}
            // A device that dropped out during a session can be connected again.
            connectAllowed={isSessionRunning && canCommandAnything && isLive}
            nightPicker={nightPicker}
        />
    );

    return (
        <ObservatoryNightContext.Provider value={nightPicker.value}>
            <GenericDisplayLayout
                className="observatory-display-container"
                centerPanel={controlPanel}
                rightPanel={statusPanel}
            />
        </ObservatoryNightContext.Provider>
    );
};
