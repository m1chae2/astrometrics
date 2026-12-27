/**
 * @file TrackingSettings.tsx
 * @description The Guiding section of the Limits tab of the Telescope Control panel: the guide camera's
 * exposure and gain. The values live in the parent, so they survive a tab switch.
 */

import React from 'react';
import { NumberInput } from '../../common/components/NumberInput';
import {
    ControlColumn,
    ParameterRow
} from '../../common/components/ControlLayoutComponents';

export interface TrackingSettingsProps {
    // Guide settings
    guidingExposure?: number;
    guidingGain?: number;
    onGuidingExposureChange?: (value: number) => void;
    onGuidingGainChange?: (value: number) => void;
    /** Starts guiding with the exposure (seconds) and gain entered in the Guiding tab. */
    onGuideStart?: (exposure: number, gain: number) => void;
    /** Stops guiding. */
    onGuideStop?: () => void;

    /** When true every input is unavailable (the app is not allowed to command the device). */
    disabled?: boolean;
    /** The id of the visible text that says why the inputs are unavailable. */
    disabledReasonId?: string;
}

/**
 * TrackingSettings Component
 *
 * Displays and allows editing of the guiding camera settings.
 */
export const TrackingSettings: React.FC<TrackingSettingsProps> = ({
    guidingExposure = 1.0,
    guidingGain = 100,
    onGuidingExposureChange,
    onGuidingGainChange,
    disabled = false,
    disabledReasonId,
}) => {
    const unavailable = {
        disabled,
        'aria-disabled': disabled || undefined,
        'aria-describedby': disabled ? disabledReasonId : undefined,
    };
    return (
        <div className="tracking-settings">
            <ControlColumn>
                <ParameterRow label="Exposure (s):">
                    <NumberInput
                        {...unavailable}
                        id="input-guiding-expose"
                        name="guidingExposure"
                        step="0.1"
                        min="0.1"
                        width="short"
                        size="small"
                        centered
                        value={guidingExposure}
                        onChange={(e) => !disabled && onGuidingExposureChange?.(parseFloat(e.target.value))}
                        aria-label="Guiding Exposure Seconds"
                    />
                </ParameterRow>
                <ParameterRow label="Gain:">
                    <NumberInput
                        {...unavailable}
                        id="input-guiding-gain"
                        name="guidingGain"
                        step="1"
                        min="0"
                        max="1000"
                        width="short"
                        size="small"
                        centered
                        value={guidingGain}
                        onChange={(e) => !disabled && onGuidingGainChange?.(parseInt(e.target.value, 10))}
                        aria-label="Guiding Gain"
                    />
                </ParameterRow>
            </ControlColumn>
        </div>
    );
};
