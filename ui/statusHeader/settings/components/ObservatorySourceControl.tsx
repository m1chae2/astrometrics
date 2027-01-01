/**
 * @fileoverview ObservatorySourceControl: the "Observatory source" setting. Two buttons, REAL and SIMULATED, pick
 * the real telescope or a simulated sky, and the control switches by restarting the backend.
 */

import React, { useState } from 'react';
import { BusyStatus } from '../../../common/components/BusyStatus';
import { Button } from '../../../common/components/Button';
import { ConfirmDialog } from '../../../common/components/ConfirmDialog';
import { useAstrometrics } from '../../../common/context/AstrometricsContext';
import { isTrackingStatus } from '../../../common/utils/isTrackingStatus';
import { useObservatorySource } from '../../hooks/useObservatorySource';
import { SettingsRow } from './SettingsRow';
import { SimulatorSetupControl } from './SimulatorSetupControl';
import { isGuidingState } from '../../../common/utils/guidingState';

/** The two sources the user can pick, with the word shown in the question. */
const SOURCE_WORDS = { real: 'Real', simulated: 'Simulated' } as const;
type PickableSource = keyof typeof SOURCE_WORDS;

export interface ObservatorySourceControlProps {
    /** True while the Settings form has changes that are not saved. A restart would lose them, so the buttons wait. */
    hasUnsavedChanges?: boolean;
}

/**
 * Shows the "Observatory source" control: two buttons, REAL and SIMULATED. Pressing the one that is not active asks
 * "Restart on ...?" in a dialog; confirming restarts the backend on that source. Pressing the active one does nothing.
 *
 * @param props See {@link ObservatorySourceControlProps}.
 * @return The control.
 */
export const ObservatorySourceControl: React.FC<ObservatorySourceControlProps> = ({ hasUnsavedChanges = false }) => {
    const { state, switching, switchingTo, error, switchSource } = useObservatorySource();
    const { telescope } = useAstrometrics();
    const [asking, setAsking] = useState<PickableSource | null>(null);

    // A saved replay (from an older setting) counts as simulated.
    const active: PickableSource = !state || state.source === 'real' ? 'real' : 'simulated';
    const missing = state?.missing_programs ?? [];

    // Work that a restart would cut short: tracking, guiding or an exposure (a sequence) under way.
    const running: string[] = [];
    if (isTrackingStatus(telescope?.tracking_status)) running.push('tracking');
    if (isGuidingState(telescope?.guiding_state)) running.push('guiding');
    if (/expos/i.test(telescope?.camera_status ?? '')) running.push('a sequence');
    const confirmLines: string[] = [];
    if (running.length > 0) confirmLines.push(`The telescope is ${running.join(', ')} now. Restarting stops it.`);
    if (asking === 'simulated' && state?.failed) confirmLines.push(`The simulator failed to start last time: ${state.reason || 'no reason given'}.`);
    confirmLines.push('Astrometrics will restart.');

    /**
     * Why a button cannot be pressed, or undefined when it can.
     * @param source The button's source.
     * @return The reason, or undefined.
     */
    const disabledReason = (source: PickableSource): string | undefined => {
        if (source === active) return undefined;
        if (hasUnsavedChanges) return 'Save or revert your changes first';
        if (state?.available === false && state.unavailable_reason) return state.unavailable_reason;
        if (source === 'simulated' && missing.length > 0) return `The simulator needs these programs: ${missing.join(', ')}`;
        return undefined;
    };

    /** Draws one source button. */
    const sourceButton = (source: PickableSource) => {
        const isActive = source === active;
        const reason = disabledReason(source);
        return (
            <Button
                fit
                variant={isActive ? undefined : 'secondary'}
                pressed={isActive}
                pending={switching && !isActive}
                disabled={switching || reason !== undefined}
                // This only asks; nothing is under way until the question is answered, which `pending` shows.
                onClick={() => {
                    if (!isActive) setAsking(source);
                    return false;
                }}
            >
                {source === 'real' ? 'REAL' : 'SIMULATED'}
            </Button>
        );
    };

    return (
        <>
            <SettingsRow label="Observatory source">
                <div className="settings__row-buttons" role="group" aria-label="Observatory source">
                    {sourceButton('real')}
                    {sourceButton('simulated')}
                </div>
            </SettingsRow>
            {error && <div className="settings__help" role="alert">{error}</div>}
            {switching && (switchingTo === 'real'
                ? <BusyStatus label="Connecting to the real telescope" />
                : <BusyStatus label="Starting the simulator" hint="This usually takes one to two minutes." />)}
            {!switching && <SimulatorSetupControl state={state} />}
            {active === 'simulated' && (state?.notes ?? []).map((note) => (
                <div key={note} className="settings__help">{note}</div>
            ))}
            <ConfirmDialog
                open={asking !== null}
                title={`Restart on ${asking ? SOURCE_WORDS[asking] : ''}?`}
                message={confirmLines.join(' ')}
                confirmLabel="Restart"
                onCancel={() => setAsking(null)}
                onConfirm={() => {
                    const target = asking;
                    setAsking(null);
                    if (target) void switchSource(target);
                }}
            />
        </>
    );
};
