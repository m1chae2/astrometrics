/**
 * @file calibrationHealth.tsx
 * @description How the calibration library shows the health of a set of
 * darks, biases or flats. The health is part of each set that
 * `calibration:query` lists. A set is "OK" when every check that ran passed,
 * "Warning" when one failed, and "Not checked" when it is not measured yet.
 * The word and a shape say it, not color alone.
 */

import React from 'react';
import { StatusChip, type StatusChipStatus } from '../../common/components/StatusChip';
import type { CalibrationSet } from '../../common/types/backendTypes';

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
