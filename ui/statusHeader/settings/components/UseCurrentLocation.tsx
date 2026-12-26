/**
 * @file UseCurrentLocation.tsx
 * @description The button that fills the location fields from the computer's location service. Nothing is
 * stored until Save. It is not shown where there is no such service. In the simulator it is shown turned
 * off, with a short note.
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

/** What the button does here: nothing to ask, it works, or it is the simulator. */
type Offer = 'hidden' | 'ready' | 'simulator';

/**
 * Reads the backend's answer to `system:can_locate`. A backend that was not restarted yet answers with
 * a plain true or false, which cannot tell the simulator apart.
 * @param answer The answer.
 * @return What to show.
 */
function offerOf(answer: unknown): Offer {
    if (answer === true) return 'ready';
    const { available, reason } = (answer || {}) as { available?: boolean; reason?: string | null };
    if (available) return 'ready';
    return reason === 'offline' ? 'simulator' : 'hidden';
}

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
    const [offer, setOffer] = useState<Offer>('hidden');

    useEffect(() => {
        let isShown = true;
        callBackend('system:can_locate', {}, { silent: true })
            .then((answer) => { if (isShown) setOffer(offerOf(answer)); })
            .catch(() => { /* A backend that cannot be asked offers no button. */ });
        return () => { isShown = false; };
    }, []);

    /** Looks for the position and fills the fields with it. */
    const locate = async () => {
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
        }
    };

    if (offer === 'hidden') return null;
    const isSimulator = offer === 'simulator';
    return (
        // The row keeps the button as wide as its words.
        <div className="settings__locate">
            <Button
                variant="secondary"
                fit
                disabled={disabled || isSimulator}
                onClick={locate}
            >
                Use current location
            </Button>
            {isSimulator && <span className="settings__locate-note">Not available in the simulator</span>}
        </div>
    );
};
