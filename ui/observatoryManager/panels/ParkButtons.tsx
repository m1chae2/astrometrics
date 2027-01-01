/**
 * @file ParkButtons.tsx
 * @description Park and Unpark, in the title bar of Telescope Control. A parked mount takes no other command, so
 * they are on screen whichever tab is open. The button of the state the mount is in is highlighted, and a
 * pressed one stays white until the mount follows.
 */

import React from 'react';
import { Button } from '../../common/components/Button';

export interface ParkButtonsProps {
    /** `null` for a mount that says parked but stands elsewhere: neither button is pressed. */
    isParked: boolean | null;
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
    return (
        <div className="park-buttons">
            <Button
                id="btn-telescope-park"
                size="small"
                fit
                variant={isParked ? 'primary' : 'secondary'}
                pressed={isParked === true}
                repeatable
                disabled={parkDisabled ?? disabled}
                onClick={() => onPark()}
            >
                Park
            </Button>
            <Button
                id="btn-telescope-unpark"
                size="small"
                fit
                variant={isParked === false ? 'primary' : 'secondary'}
                pressed={isParked === false}
                disabled={disabled}
                onClick={() => onUnpark()}
            >
                Unpark
            </Button>
        </div>
    );
};
