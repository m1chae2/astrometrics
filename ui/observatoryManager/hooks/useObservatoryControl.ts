import { useRef, useState } from 'react';
import { parkTelescope, unparkTelescope, slewToTarget, abortTelescopeMotion, slewTelescope, setTelescopeTracking, moveTelescope, setTelescopeSlewRate } from '../../common/services/telescope/motionService';
import { captureGuideFrame, startGuiding, stopGuiding } from '../../common/services/telescope/guidingService';
import { startAlignment, stopAlignment } from '../../common/services/alignmentApi';
import { createTarget, fetchTargetObject } from '../../common/services/targetService';
import { startOpenEndedCapture, stopCapture } from '../../common/services/imaging/captureService';
import { emitToast } from '../../common/utils/emitToast';

export const useObservatoryControl = (forceReload: () => void) => {
    const [isAddModalOpen, setIsAddModalOpen] = useState(false);

    // State for Guiding
    const [guidingExposure, setGuidingExposure] = useState<number>(1.0);
    const [guidingGain, setGuidingGain] = useState<number>(100);

    const handleAddTargetSubmit = async (name: string, rightAscension: string, declination: string) => {
        await createTarget(name, rightAscension, declination);
        forceReload();
    };

    /**
     * Slews the mount to a library target. The backend looks up the target's coordinates.
     * @param targetId The id of the selected target.
     * @return True if the mount accepted the slew.
     */
    const handleSlewToTarget = async (targetId: string): Promise<boolean> => slewToTarget(targetId);

    // The hand move whose button is held now, or null.
    const heldDirection = useRef<string | null>(null);

    const handleStop = async () => {
        heldDirection.current = null;
        await abortTelescopeMotion();
    };

    /**
     * Starts a hand move. The press and the release are two requests, and the release can arrive
     * first. So when the button is no longer held once the press is answered, the release is sent
     * again. The mount then never goes on turning after a quick tap.
     * @param direction The direction to move in.
     */
    const handleStartMove = async (direction: string) => {
        heldDirection.current = direction;
        await moveTelescope(direction, true);
        if (heldDirection.current !== direction) await moveTelescope(direction, false);
    };

    const handleStopMove = async (direction: string) => {
        heldDirection.current = null;
        await moveTelescope(direction, false);
    };

    const handleSetSlewRate = async (rate: number) => {
        await setTelescopeSlewRate(rate);
    };

    /**
     * Turns sidereal tracking on or off.
     * @param enabled True to track.
     * @return True if the mount accepted the command.
     */
    const handleSetTracking = async (enabled: boolean): Promise<boolean> => setTelescopeTracking(enabled);

    /**
     * Parks the mount.
     * @return True if the mount accepted the command.
     */
    const handlePark = async (): Promise<boolean> => parkTelescope();

    /**
     * Unparks the mount.
     * @return True if the mount accepted the command.
     */
    const handleUnpark = async (): Promise<boolean> => unparkTelescope();

    const handleAddTarget = () => {
        setIsAddModalOpen(true);
    };

    const handleGuideCapture = async () => {
        const captured = await captureGuideFrame(guidingExposure, guidingGain);
        if (!captured) emitToast('Guide frame capture failed', 'error');
    };

    /**
     * Starts guiding with the exposure and gain of the Limits tab.
     * @return True if guiding started.
     */
    const handleStartGuiding = async (): Promise<boolean> => startGuiding(guidingExposure, guidingGain);

    /**
     * Stops guiding.
     * @return True if guiding was stopped.
     */
    const handleStopGuiding = async (): Promise<boolean> => stopGuiding();

    /**
     * Slews the mount to a place on the sky.
     * @param raHours Right ascension in hours.
     * @param decDeg Declination in degrees.
     * @return True if the mount accepted the slew.
     */
    const handleSlewToCoordinates = async (raHours: number, decDeg: number): Promise<boolean> => slewTelescope(raHours, decDeg);

    /**
     * Starts alignment on a library target, using the target's own coordinates.
     * @param targetId The id of the selected target.
     * @return True if alignment started.
     */
    const handleStartAlignment = async (targetId: string): Promise<boolean> => {
        const target = await fetchTargetObject(targetId);
        if (!target?.ra || !target?.dec) {
            emitToast(`${targetId} has no coordinates in the library, so alignment cannot start.`, 'error');
            return false;
        }
        return startAlignment(target.ra, target.dec);
    };

    /**
     * Stops alignment.
     * @return True if alignment was stopped.
     */
    const handleStopAlignment = async (): Promise<boolean> => stopAlignment();

    /**
     * Starts the open-ended capture on the target the telescope points at.
     * @param targetName The target the telescope points at, or undefined when it points at none.
     * @return True if the capture started.
     */
    const handleStartCapture = async (targetName: string | undefined): Promise<boolean> => {
        if (!targetName) {
            emitToast('The telescope is not pointing at a target', 'error');
            return false;
        }
        return (await startOpenEndedCapture(targetName)) !== null;
    };

    /**
     * Stops the capture the app started.
     * @return True if a capture was stopped.
     */
    const handleStopCapture = async (): Promise<boolean> => stopCapture();

    return {
        isAddModalOpen,
        setIsAddModalOpen,
        guidingExposure,
        setGuidingExposure,
        guidingGain,
        setGuidingGain,
        handlers: {
            onAddTargetSubmit: handleAddTargetSubmit,
            onSlewToTarget: handleSlewToTarget,
            onStop: handleStop,
            onStartMove: handleStartMove,
            onStopMove: handleStopMove,
            onSetSlewRate: handleSetSlewRate,
            onSetTracking: handleSetTracking,
            onPark: handlePark,
            onUnpark: handleUnpark,
            onAddTarget: handleAddTarget,
            onGuideCapture: handleGuideCapture,
            onStartGuiding: handleStartGuiding,
            onStopGuiding: handleStopGuiding,
            onSlewToCoordinates: handleSlewToCoordinates,
            onStartAlignment: handleStartAlignment,
            onStopAlignment: handleStopAlignment,
            onStartCapture: handleStartCapture,
            onStopCapture: handleStopCapture
        }
    };
};
