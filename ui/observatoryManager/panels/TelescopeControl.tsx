import React from 'react';
import { Button } from '../../common/components/Button';
import { GUIDING_START_TIMEOUT_MS } from '../../common/constants/guiding';
// Styles handled by panels.css

export interface TelescopeControlProps {
    isTracking: boolean;
    /** Turns tracking on or off. Resolve to false (or reject) when it did not happen, so the button stops showing "pending". */
    onSetTracking: (enabled: boolean) => Promise<unknown> | void;

    // Alignment control
    /** Starts alignment on the selected target. Resolve to false (or reject) when it did not start. */
    onStartAlignment?: () => Promise<unknown> | void;
    /** Stops alignment. Resolve to false (or reject) when nothing was stopped. */
    onStopAlignment?: () => Promise<unknown> | void;
    isAligningActive?: boolean;
    /** Why Start Alignment cannot run even though commands are on (no target picked). Null or empty when it can. */
    startAlignmentBlockedReason?: string | null;

    // Guiding control
    /** Starts guiding. Resolve to false (or reject) when it did not start. */
    onStartGuiding?: () => Promise<unknown> | void;
    /** Stops guiding. Resolve to false (or reject) when nothing was stopped. */
    onStopGuiding?: () => Promise<unknown> | void;
    /** True while the guider guides. */
    isGuiding?: boolean;
    /** True when the app may not command guiding. Leave out to follow {@link disabled}. */
    guidingDisabled?: boolean;
    /** Why Start Guiding cannot run even though commands are on. Null or empty when it can. */
    startGuidingBlockedReason?: string | null;

    // Capture control
    /** Starts the open-ended capture. Return false when it did not start, so the button stops showing "pending". */
    onStartCapture?: () => Promise<boolean> | boolean | void;
    /** Stops the capture. Return false when nothing was stopped. */
    onStopCapture?: () => Promise<boolean> | boolean | void;
    /** True while a capture job runs. */
    isCapturing?: boolean;
    /** Why Start Capture cannot run even though commands are on (no target to capture). Null or empty when it can. */
    startCaptureBlockedReason?: string | null;
    /** True when the app may not command the camera. Leave out to follow {@link disabled}. */
    captureDisabled?: boolean;

    /** True when the app may not command the mount. Every button is then disabled. */
    disabled?: boolean;
    /** True when the app may not command alignment. Leave out to follow {@link disabled}. */
    alignmentDisabled?: boolean;
}

/**
 * TelescopeControl Component
 *
 * Provides an interface for tracking, guiding, capture and alignment control.
 * Each button stays white until the telescope state follows (see `Button`).
 */
export const TelescopeControl: React.FC<TelescopeControlProps> = ({
    isTracking,
    onSetTracking,
    onStartAlignment,
    onStopAlignment,
    isAligningActive = false,
    startAlignmentBlockedReason = null,
    disabled = false,
    alignmentDisabled = disabled,
    onStartGuiding,
    onStopGuiding,
    isGuiding = false,
    guidingDisabled = disabled,
    startGuidingBlockedReason = null,
    onStartCapture,
    onStopCapture,
    isCapturing = false,
    startCaptureBlockedReason = null,
    captureDisabled = disabled,
}) => {
    const startCaptureUnavailable = captureDisabled || isCapturing || Boolean(startCaptureBlockedReason);

    const startGuidingUnavailable = guidingDisabled || isGuiding || Boolean(startGuidingBlockedReason);

    const startAlignmentUnavailable = alignmentDisabled || isAligningActive || Boolean(startAlignmentBlockedReason);

    return (
        <div id="telescope-status-controls" className="telescope-control">
            {/* Alignment Control Row */}
            <div className="telescope-control__row">
                <Button
                    id="btn-start-alignment"
                    control
                    variant="primary"
                    pressed={isAligningActive}
                    onClick={() => onStartAlignment?.()}
                    disabled={startAlignmentUnavailable}
                    aria-disabled={startAlignmentUnavailable}
                >
                    Start Alignment
                </Button>
                <Button
                    id="btn-stop-alignment"
                    control
                    variant="danger"
                    repeatable
                    pressed={!isAligningActive}
                    onClick={() => onStopAlignment?.()}
                    disabled={alignmentDisabled || !isAligningActive}
                    aria-disabled={alignmentDisabled || !isAligningActive}
                >
                    Stop Alignment
                </Button>
            </div>

            {/* Tracking Control Row */}
            <div className="telescope-control__row">
                <Button
                    id="btn-tracking-on"
                    disabled={disabled}
                    aria-disabled={disabled}
                    control
                    variant="primary"
                    pressed={isTracking}
                    onClick={() => onSetTracking(true)}
                >
                    Tracking ON
                </Button>
                <Button
                    id="btn-tracking-off"
                    disabled={disabled}
                    aria-disabled={disabled}
                    control
                    variant="primary"
                    pressed={!isTracking}
                    onClick={() => onSetTracking(false)}
                >
                    Tracking OFF
                </Button>
            </div>

            {/* Guiding Control Row */}
            <div className="telescope-control__row">
                <Button
                    id="btn-start-guiding"
                    pendingLimitMs={GUIDING_START_TIMEOUT_MS}
                    control
                    variant="primary"
                    pressed={isGuiding}
                    onClick={() => onStartGuiding?.()}
                    disabled={startGuidingUnavailable}
                    aria-disabled={startGuidingUnavailable}
                >
                    Start Guiding
                </Button>
                <Button
                    id="btn-stop-guiding"
                    control
                    variant="danger"
                    repeatable
                    pressed={!isGuiding}
                    onClick={() => onStopGuiding?.()}
                    disabled={guidingDisabled || !isGuiding}
                    aria-disabled={guidingDisabled || !isGuiding}
                >
                    Stop Guiding
                </Button>
            </div>

            {/* Capture Control Row */}
            <div className="telescope-control__row">
                <Button
                    id="btn-start-capture"
                    control
                    variant="primary"
                    pressed={isCapturing}
                    onClick={() => onStartCapture?.()}
                    disabled={startCaptureUnavailable}
                    aria-disabled={startCaptureUnavailable}
                >
                    Start Capture
                </Button>
                <Button
                    id="btn-stop-capture"
                    control
                    variant="danger"
                    repeatable
                    pressed={!isCapturing}
                    onClick={() => onStopCapture?.()}
                    disabled={captureDisabled || !isCapturing}
                    aria-disabled={captureDisabled || !isCapturing}
                >
                    Stop Capture
                </Button>
            </div>
        </div>
    );
};
