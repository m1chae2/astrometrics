/**
 * @file FocuserControl.tsx
 * @description The Focus section of the Camera panel. It shows where the focuser
 * is and its temperature, moves it in or out by a chosen number of steps, and has the telescope
 * focus again by itself. The position is read while the panel is visible and again after each move. With no focuser the
 * position shows a dash and the buttons are off.
 */

import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Button } from '../../common/components/Button';
import { PopoverSelect } from '../../common/components/PopoverSelect';
import { useIsDisplayActive } from '../../common/context/DisplayActiveContext';
import { useWindowVisible } from '../../common/hooks/useWindowVisible';
import { callBackend } from '../../common/services/backendApi';
import { emitToast } from '../../common/utils/emitToast';
import { focuserTemperature, useIndiDevices } from '../hooks/useIndiDevices';

/** The step sizes to offer, in focuser steps. A fixed list is always a valid whole number. */
export const FOCUSER_STEP_SIZES = [10, 50, 100, 500] as const;

/** The step size picked until the user picks another. */
export const DEFAULT_FOCUSER_STEP = 100;

/** Milliseconds between position reads while the section is visible. */
export const FOCUSER_POLL_INTERVAL_MS = 3000;

/**
 * Milliseconds to wait for a refocus. The telescope first ends the picture being taken, up to
 * half an hour, and the autofocus itself can take a quarter of an hour.
 */
export const REFOCUS_TIMEOUT_MS = 46 * 60 * 1000;

export interface FocuserControlProps {
    /** True when the app may not command the equipment. Reads stop and the buttons are off. */
    disabled?: boolean;
    /** True when Refocus is off too. A running session leaves it on. Follows `disabled` when left out. */
    refocusDisabled?: boolean;
}

/**
 * Shows the focuser position with In and Out buttons and a step size picker.
 * Sign convention: a positive step count moves the focuser OUT (the drawtube
 * extends, which is the INDI FOCUS_OUT direction) and a negative count moves it IN.
 * @param props See {@link FocuserControlProps}.
 * @return The section body.
 */
export const FocuserControl: React.FC<FocuserControlProps> = ({ disabled = false, refocusDisabled = disabled }) => {
    const [position, setPosition] = useState<number | null>(null);
    const [step, setStep] = useState<number>(DEFAULT_FOCUSER_STEP);
    const [moving, setMoving] = useState(false);
    const [refocusing, setRefocusing] = useState(false);
    const displayActive = useIsDisplayActive();
    const windowVisible = useWindowVisible();
    const mountedRef = useRef(true);
    useEffect(() => {
        mountedRef.current = true;
        return () => { mountedRef.current = false; };
    }, []);

    /** Reads the position; a failed read means there is no focuser to show. */
    const refreshPosition = useCallback(async (): Promise<void> => {
        try {
            const value = await callBackend('telescope:get_focuser_position', {});
            if (mountedRef.current) setPosition(typeof value === 'number' ? value : null);
        } catch {
            if (mountedRef.current) setPosition(null);
        }
    }, []);

    // Read now and then on a timer, but only while the display is visible and commands are allowed.
    useEffect(() => {
        // Reading is not commanding, so the position is read while another program has control too.
        if (!displayActive || !windowVisible) return undefined;
        void refreshPosition();
        const timer = window.setInterval(() => { void refreshPosition(); }, FOCUSER_POLL_INTERVAL_MS);
        return () => window.clearInterval(timer);
    }, [displayActive, windowVisible, refreshPosition]);

    /** Moves the focuser by the signed step count, then reads the new position. */
    const move = async (signedSteps: number): Promise<void> => {
        if (disabled || moving) return;
        setMoving(true);
        try {
            const accepted = await callBackend('telescope:focus_move', { steps: signedSteps });
            if (!accepted) emitToast('Focuser move failed', 'error');
        } catch {
            // callBackend has already shown the reason, so no second message is added here.
        } finally {
            if (mountedRef.current) setMoving(false);
            await refreshPosition();
        }
    };

    /** Has the telescope focus again, and reads the new position when it has. */
    const refocus = async (): Promise<void> => {
        setRefocusing(true);
        try {
            await callBackend('telescope:refocus', {}, { timeoutMs: REFOCUS_TIMEOUT_MS });
        } catch {
            // callBackend has already shown the reason.
        } finally {
            if (mountedRef.current) setRefocusing(false);
            await refreshPosition();
        }
    };

    const { data: devices = [] } = useIndiDevices();
    const temperature = focuserTemperature(devices);
    const noFocuser = position === null;
    const buttonsOff = disabled || noFocuser || refocusing;

    return (
        <div className="camera-control">
            <div className="camera-control__row">
                <span id="label-focuser-position">Position</span>
                <output aria-labelledby="label-focuser-position">{noFocuser ? '—' : position}</output>
            </div>
            <div className="camera-control__row">
                <span id="label-focuser-temperature">Temperature</span>
                <output aria-labelledby="label-focuser-temperature">{temperature === null ? '—' : `${temperature.toFixed(1)} °C`}</output>
            </div>
            <div className="focuser-control__moves">
                <Button
                    id="btn-focus-in"
                    size="small"
                    aria-label="Focus in"
                    pending={moving}
                    disabled={buttonsOff}
                    onClick={() => { void move(-step); }}
                >
                    In
                </Button>
                <PopoverSelect
                    label="Step size"
                    options={FOCUSER_STEP_SIZES.map((size) => ({ id: String(size), label: `${size} steps` }))}
                    selectedId={String(step)}
                    onSelect={(id) => { if (id) setStep(Number(id)); }}
                    disabled={disabled}
                    size="compact"
                    fill
                />
                <Button
                    id="btn-focus-out"
                    size="small"
                    aria-label="Focus out"
                    pending={moving}
                    disabled={buttonsOff}
                    onClick={() => { void move(step); }}
                >
                    Out
                </Button>
                <Button
                    id="btn-refocus"
                    size="small"
                    variant="secondary"
                    pending={refocusing}
                    disabled={refocusDisabled || noFocuser || refocusing}
                    onClick={() => { void refocus(); }}
                >
                    {refocusing ? 'Refocusing' : 'Refocus'}
                </Button>
            </div>
        </div>
    );
};
