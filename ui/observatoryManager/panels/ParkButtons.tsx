/**
 * @file ParkButtons.tsx
 * @description Park and Unpark, in the title bar of Telescope Control. A parked mount takes no other command, so
 * they are on screen whichever tab is open. The button of the state the mount is in is highlighted, and a
 * pressed one shows that it waits until the mount follows.
 */

import React, { useEffect, useState } from 'react';
import { Button } from '../../common/components/Button';
import { PENDING_ACTION_TIMEOUT_MS } from './TelescopeControl';

export interface ParkButtonsProps {
    isParked: boolean;
    /** Parks the mount. Resolve to false (or reject) when it did not happen. */
    onPark: () => Promise<unknown> | void;
    /** Unparks the mount. Resolve to false (or reject) when it did not happen. */
    onUnpark: () => Promise<unknown> | void;
    /** True when the app may not command the mount. */
    disabled?: boolean;
    /** Whether Park alone is off. It follows `disabled` when left out. */
    parkDisabled?: boolean;
}

/**
 * Shows the two buttons.
 * @param props See {@link ParkButtonsProps}.
 * @return The buttons.
 */
export const ParkButtons: React.FC<ParkButtonsProps> = ({ isParked, onPark, onUnpark, disabled = false, parkDisabled }) => {
    // The state that was asked for, until the mount reaches it.
    const [wanted, setWanted] = useState<'parked' | 'unparked' | null>(null);
    useEffect(() => {
        if (wanted === (isParked ? 'parked' : 'unparked')) setWanted(null);
    }, [isParked, wanted]);
    // A command whose state never comes must not leave its button waiting.
    useEffect(() => {
        if (wanted === null) return undefined;
        const timer = setTimeout(() => setWanted(null), PENDING_ACTION_TIMEOUT_MS);
        return () => clearTimeout(timer);
    }, [wanted]);

    /**
     * Sends a command and waits for its state; a command that did nothing stops the wait at once.
     * @param state The state the command leads to.
     * @param command The command.
     */
    const ask = async (state: 'parked' | 'unparked', command: () => Promise<unknown> | void): Promise<void> => {
        setWanted(state);
        try {
            if (await command() === false) setWanted(null);
        } catch {
            setWanted(null);
        }
    };

    return (
        <div className="park-buttons">
            <Button
                id="btn-telescope-park"
                size="small"
                fit
                variant={isParked ? 'primary' : 'secondary'}
                pressed={isParked}
                pending={wanted === 'parked'}
                disabled={parkDisabled ?? disabled}
                onClick={() => { void ask('parked', onPark); }}
            >
                Park
            </Button>
            <Button
                id="btn-telescope-unpark"
                size="small"
                fit
                variant={isParked ? 'secondary' : 'primary'}
                pressed={!isParked}
                pending={wanted === 'unparked'}
                disabled={disabled}
                onClick={() => { void ask('unparked', onUnpark); }}
            >
                Unpark
            </Button>
        </div>
    );
};
