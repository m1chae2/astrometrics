/**
 * @file CoordinateSlew.tsx
 * @description The slew to a place on the sky on the Manual tab, by right ascension and declination. The mount
 * refuses a place it may not point at, and the app shows why.
 */

import React, { useState } from 'react';
import { Button } from '../../common/components/Button';
import { TextInput } from '../../common/components/TextInput';
import { parseSexagesimal } from '../sexagesimal';

export interface CoordinateSlewProps {
    /** True when the app may not command the mount. */
    disabled?: boolean;
    /** Slews to a place, in hours and degrees. */
    onSlew?: (raHours: number, decDeg: number) => Promise<unknown> | void;
}

/**
 * Shows the two coordinates and the button that slews to them.
 * @param props See {@link CoordinateSlewProps}.
 * @return The form.
 */
export const CoordinateSlew: React.FC<CoordinateSlewProps> = ({ disabled = false, onSlew }) => {
    const [ra, setRa] = useState('');
    const [dec, setDec] = useState('');
    const [busy, setBusy] = useState(false);
    const raHours = parseSexagesimal(ra);
    const decDeg = parseSexagesimal(dec);
    const isPlace = raHours !== null && raHours >= 0 && raHours < 24 && decDeg !== null && Math.abs(decDeg) <= 90;

    return (
        <form
            className="coordinate-slew"
            onSubmit={(event) => {
                event.preventDefault();
                if (disabled || busy || !isPlace) return;
                setBusy(true);
                void Promise.resolve(onSlew?.(raHours, decDeg)).finally(() => setBusy(false));
            }}
        >
            <label>
                <span>RA</span>
                <TextInput value={ra} onChange={(event) => setRa(event.target.value)} placeholder="16h 41m 41s" disabled={disabled} />
            </label>
            <label>
                <span>Dec</span>
                <TextInput value={dec} onChange={(event) => setDec(event.target.value)} placeholder="+36° 27′ 41″" disabled={disabled} />
            </label>
            <Button type="submit" variant="primary" pending={busy} disabled={disabled || busy || !isPlace}>Slew to Coordinates</Button>
        </form>
    );
};
