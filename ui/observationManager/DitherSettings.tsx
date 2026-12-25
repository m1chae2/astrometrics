/**
 * @file DitherSettings.tsx
 * @description The dither of the picked observation, on the Image Planner's first line: one choice of
 * Off or how many frames stand between dithers, and, while dither is on, its size in pixels.
 */
import React from 'react';
import { NumberInput } from '../common/components/NumberInput';
import { ParameterRow } from '../common/components/ControlLayoutComponents';
import { PopoverSelect } from '../common/components/PopoverSelect';
import '../common/styles/panels.css';

/** The numbers of frames offered. A plan with another number shows it too. */
const EVERY_FRAMES = [1, 2, 3, 4, 5, 10];

/** Writes one choice, such as "Every 3 frames". */
const everyLabel = (frames: number) => (frames === 1 ? 'Every frame' : `Every ${frames} frames`);

interface DitherSettingsProps {
    enabled: boolean;
    everyN: number;
    scale: number;
    onChange: (enabled: boolean, everyN: number, scale: number) => void;
}

/**
 * Shows the dither choice.
 * @param props See {@link DitherSettingsProps}.
 * @return The fields.
 */
export const DitherSettings: React.FC<DitherSettingsProps> = ({ enabled, everyN, scale, onChange }) => {
    const choices = EVERY_FRAMES.includes(everyN) ? EVERY_FRAMES : [...EVERY_FRAMES, everyN].sort((a, b) => a - b);
    return (
        <div className="dither-line">
            <ParameterRow label="Dither">
                <PopoverSelect
                    label="Dither"
                    options={[
                        { id: 'off', label: 'Off' },
                        ...choices.map((frames) => ({ id: String(frames), label: everyLabel(frames) })),
                    ]}
                    selectedId={enabled ? String(everyN) : 'off'}
                    onSelect={(id) => (id === null || id === 'off'
                        ? onChange(false, everyN, scale)
                        : onChange(true, Number(id), scale))}
                />
            </ParameterRow>
            {enabled && (
                <ParameterRow label="Scale (px)">
                    <NumberInput
                        width="short"
                        min="0.1"
                        step="0.1"
                        value={scale}
                        aria-label="Dither scale in pixels"
                        onChange={(event) => onChange(enabled, everyN, parseFloat(event.target.value) || 0)}
                    />
                </ParameterRow>
            )}
        </div>
    );
};
