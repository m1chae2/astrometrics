/**
 * @fileoverview ObservatorySourceChip: the status header chip that says the app is not on the real telescope
 * ("SIMULATOR"), so a simulated night is never mistaken for a real one. It shows nothing for the
 * real telescope.
 */

import React from 'react';
import { StatusChip } from '../common/components/StatusChip';
import { isNotLiveLaunch } from '../common/services/observatoryService';
import { useObservatorySource } from './hooks/useObservatorySource';

/**
 * Shows the chip while the backend runs a world that is not on live hardware. The text is the launch label
 * ("SIMULATOR"; "SIMULATOR STARTING" until it is ready), or an error chip when the backend reports the simulator failed. In narrow windows the chip shows a short word
 * ("SIM"); the full text stays in the accessible name.
 *
 * @return The chip, or nothing for the real telescope.
 */
export const ObservatorySourceChip: React.FC = () => {
    const { state } = useObservatorySource();
    const label = state?.launch?.label || 'SIMULATOR';
    // The simulator was chosen but could not start. The backend's `failed` flag says so; show it in red.
    if (state?.failed) {
        return (
            <span className="header__source-chip">
                <StatusChip status="error" label={state.label || 'Simulator did not start'} shortLabel="SIM FAILED" />
            </span>
        );
    }
    if (!state || !isNotLiveLaunch(state)) return null;
    // The simulator is still starting (copying the library, starting the telescope). That is a status, not an error.
    if (state.starting || state.ready === false) {
        return (
            <span className="header__source-chip">
                <StatusChip status="warning" label={`${label} STARTING`} shortLabel="SIM" />
            </span>
        );
    }
    return (
        <span className="header__source-chip">
            <StatusChip status="warning" label={label} shortLabel="SIM" />
        </span>
    );
};
