/**
 * @file UseCurrentLocation.tsx
 * @description The button that fills the location fields from the computer's location service. Nothing is
 * stored until Save. It is not shown where there is no such service.
 */
import React, { useEffect, useState } from 'react';
import { Button } from '../../../common/components/Button';
import { callBackend } from '../../../common/services/backendApi';
import { emitToast } from '../../../common/utils/emitToast';
import type { SiteKey } from '../utils/siteLocation';

/** How long the backend may look, in milliseconds: it waits 15 s for the computer's position. */
const LOCATE_TIMEOUT_MS = 40000;

/** How many decimals each value is filled in with. */
const DECIMALS: Record<SiteKey, number> = { latitude: 6, longitude: 6, elevation: 0 };

export interface UseCurrentLocationProps {
    /** Puts one value into its field. */
    onFill: (key: SiteKey, value: string) => void;
    /** True while the location cannot be changed. */
    disabled?: boolean;
}

/**
 * Shows the button, when there is something to ask.
 * @param props See {@link UseCurrentLocationProps}.
 * @return The button, or null.
 */
export const UseCurrentLocation: React.FC<UseCurrentLocationProps> = ({ onFill, disabled = false }) => {
    const [isAvailable, setIsAvailable] = useState(false);
    const [isLooking, setIsLooking] = useState(false);

    useEffect(() => {
        let isShown = true;
        callBackend('system:can_locate', {}, { silent: true })
            .then((answer) => { if (isShown) setIsAvailable(answer === true); })
            .catch(() => { /* A backend that cannot be asked offers no button. */ });
        return () => { isShown = false; };
    }, []);

    /** Looks for the position and fills the fields with it. */
    const locate = async () => {
        setIsLooking(true);
        try {
            const answer = await callBackend('system:locate', {}, { silent: true, timeoutMs: LOCATE_TIMEOUT_MS });
            if (!answer?.found) {
                emitToast('Location not found', 'error');
                return;
            }
            for (const key of Object.keys(DECIMALS) as SiteKey[]) {
                const value = answer[key];
                if (value !== undefined) onFill(key, String(Number(value.toFixed(DECIMALS[key]))));
            }
        } catch {
            emitToast('Location not found', 'error');
        } finally {
            setIsLooking(false);
        }
    };

    if (!isAvailable) return null;
    return (
        // The box keeps the button as wide as its words.
        <div>
            <Button variant="secondary" fit pending={isLooking} disabled={disabled} onClick={() => { void locate(); }}>
                Use current location
            </Button>
        </div>
    );
};
