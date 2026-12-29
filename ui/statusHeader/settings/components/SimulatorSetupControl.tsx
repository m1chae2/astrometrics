/**
 * @fileoverview SimulatorSetupControl: offers to set up the simulator where it is not set up yet (on Windows). The
 * simulator is an extra that most people never need, so nothing is installed until the user confirms.
 */

import React, { useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { Button } from '../../../common/components/Button';
import { ConfirmDialog } from '../../../common/components/ConfirmDialog';
import { OBSERVATORY_SOURCE_QUERY_KEY } from '../../../common/queries/useObservatorySourceQuery';
import { ObservatorySourceState, setUpSimulator } from '../../../common/services/observatoryService';
import { SettingsRow } from './SettingsRow';

/** What the user is asked before anything is installed. */
const QUESTION = 'The simulator is a practice observatory: a simulated telescope, camera and sky. Viewing and stacking '
    + 'your images do not need it. It runs in WSL, the part of Windows that runs Linux programs, and takes about 9 GB. '
    + 'Windows may ask for your permission and for a restart. You can go on using Astrometrics meanwhile.';

export interface SimulatorSetupControlProps {
    /** The backend's report on the observatory source. */
    state: ObservatorySourceState | null;
}

/**
 * Shows the setup of the simulator: the button, the step that runs, or what to do next.
 *
 * @param props See {@link SimulatorSetupControlProps}.
 * @return The row, or nothing where no setup is needed or possible.
 */
export const SimulatorSetupControl: React.FC<SimulatorSetupControlProps> = ({ state }) => {
    const queryClient = useQueryClient();
    const [asking, setAsking] = useState(false);
    const [error, setError] = useState<string | null>(null);
    const setup = state?.setup;
    if (!state || !setup || setup.state === 'unavailable') return null;
    const isNeeded = state.missing_programs.length > 0 || state.failed;
    if (setup.state === 'offered' && !isNeeded) return null;

    /** Starts the setup and asks the backend how far it is. */
    const start = async () => {
        setAsking(false);
        setError(null);
        try {
            await setUpSimulator();
        } catch (failure) {
            setError(failure instanceof Error ? failure.message : String(failure));
        }
        await queryClient.invalidateQueries({ queryKey: OBSERVATORY_SOURCE_QUERY_KEY });
    };

    if (setup.state === 'done') {
        return <div className="settings__help">The simulator is set up. Choose SIMULATED to start it.</div>;
    }
    const isRunning = setup.state === 'running';
    const problem = error ?? (setup.state === 'failed' ? setup.text : null);
    return (
        <>
            <SettingsRow label="Simulator" hint={isRunning ? `${setup.text}\u2026` : 'For practice without a telescope'}>
                <Button
                    fit
                    variant="secondary"
                    pending={isRunning}
                    disabled={isRunning}
                    onClick={() => {
                        setAsking(true);
                        return false;
                    }}
                >
                    {isRunning ? 'SETTING UP' : 'SET UP SIMULATOR'}
                </Button>
            </SettingsRow>
            {setup.state === 'restart' && (
                <div className="settings__help">Restart Windows, then press SET UP SIMULATOR again.</div>
            )}
            {problem && <div className="settings__help" role="alert">The setup did not finish. {problem}</div>}
            <ConfirmDialog
                open={asking}
                title="Set up the simulator?"
                message={QUESTION}
                confirmLabel="Set up"
                onCancel={() => setAsking(false)}
                onConfirm={() => void start()}
            />
        </>
    );
};
