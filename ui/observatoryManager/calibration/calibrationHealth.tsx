/**
 * @file calibrationHealth.tsx
 * @description How the calibration library shows the health of a set of
 * darks, biases or flats. The health is part of each set that
 * `calibration:query` lists. A set is "OK" when every check that ran passed,
 * "Warning" when one failed, and "Not checked" when it is not measured yet.
 * "Not checked" is a different answer from "OK": the reason is shown beside
 * it. The word and a shape say it, not color alone.
 */

import React from 'react';
import { StatusChip, type StatusChipStatus } from '../../common/components/StatusChip';
import type { CalibrationSet, GateResult } from '../../common/types/backendTypes';

/** The words a check name is shown as. */
const CHECK_LABELS: Record<string, string> = {
    calibration_frame_count: 'Number of frames',
    dark_zero_pixel_fraction: 'Cut off at zero',
    bias_zero_pixel_fraction: 'Cut off at zero',
    dark_light_leak: 'Light on the sensor',
    dark_ceiling_share: 'Saturated pixels',
    dark_level: 'Brightness level',
    bias_level: 'Brightness level',
    dark_noise: 'Noise',
    bias_noise: 'Noise',
    flat_level: 'Flat brightness',
    flat_noise: 'Flat noise',
};

/** The most files of concern one detail view lists. */
const MAXIMUM_CONCERNS_SHOWN = 5;

/**
 * Gives the word and chip shape for a set's status.
 * @param status The status of a set: good, warning or not_checked.
 * @return The chip status and the word to show.
 */
export function healthWord(status: string | null | undefined): { chip: StatusChipStatus; word: string } {
    if (status === 'good') return { chip: 'ok', word: 'OK' };
    if (status === 'warning') return { chip: 'warning', word: 'Warning' };
    return { chip: 'neutral', word: 'Not checked' };
}

/**
 * Shows a set's health as a chip with the word.
 * @param props.health The set.
 * @return The chip.
 */
export const HealthChip: React.FC<{ health: CalibrationSet }> = ({ health }) => {
    const { chip, word } = healthWord(String(health.status));
    return <StatusChip status={chip} label={word} />;
};

/**
 * Words a check's result in one short phrase.
 * @param check One check of a set.
 * @return For example "Passed", "Failed: ..." or "Not checked: ...".
 */
function checkPhrase(check: GateResult): string {
    const detail = check.detail ? `: ${check.detail}` : '';
    if (String(check.status) === 'passed') return 'Passed';
    if (String(check.status) === 'failed') return `Failed${detail}`;
    return `Not checked${detail}`;
}

/**
 * Shows the plain sentences behind a set's health: the reason, each check and the files of concern.
 * @param props.health The set.
 * @return The detail block.
 */
export const HealthDetail: React.FC<{ health: CalibrationSet }> = ({ health }) => {
    const concerns = health.frames_of_concern ?? [];
    return (
        <div className="calibration-health-detail" data-testid="calibration-health-detail">
            <p className="calibration-health-summary">{health.reason}</p>
            <ul className="calibration-health-checks">
                {(health.checks ?? []).map((check) => (
                    <li key={check.name}>
                        <strong>{CHECK_LABELS[check.name] ?? check.name}</strong> — {checkPhrase(check)}
                    </li>
                ))}
            </ul>
            {concerns.length > 0 && (
                <div className="calibration-health-files">
                    <span>Files to look at:</span>
                    <ul>
                        {concerns.slice(0, MAXIMUM_CONCERNS_SHOWN).map((concern) => (
                            <li key={concern.path}>
                                {concern.path.split('/').pop()} — {concern.reason}
                            </li>
                        ))}
                    </ul>
                    {concerns.length > MAXIMUM_CONCERNS_SHOWN && (
                        <span>and {concerns.length - MAXIMUM_CONCERNS_SHOWN} more</span>
                    )}
                </div>
            )}
        </div>
    );
};
