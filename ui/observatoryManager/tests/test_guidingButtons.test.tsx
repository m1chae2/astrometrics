/**
 * @fileoverview Tests of Start Guiding and Stop Guiding on the Mount tab: start sends the Limits tab's
 * exposure and gain, the buttons follow the guider, a start that did not happen stops showing "pending",
 * and both are off while guiding may not be commanded.
 */

import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';

const callBackendMock = vi.fn();

vi.mock('../../common/services/backendApi', () => ({
    callBackend: (...args: unknown[]) => callBackendMock(...args),
}));

vi.mock('../../common/context/AstrometricsContext', async (importActual) => ({
    ...await importActual<Record<string, unknown>>(),
    useOptionalAstrometrics: () => ({ telescope: { guiding_state: guiding ? 'guiding' : null, guidingStartRefusal: refusal } }),
}));

import { useIsGuiding } from '../hooks/useIsGuiding';
import { useObservatoryControl } from '../hooks/useObservatoryControl';
import { TelescopeControlPanel, type TelescopeCapabilityGates } from '../panels/TelescopeControlPanel';

/** The Mount tab wired to the real guiding commands and guider status, as the Observatory Manager does it. */
const WiredPanel: React.FC<{ gates?: TelescopeCapabilityGates }> = ({ gates }) => {
    const isGuiding = useIsGuiding();
    const { handlers, guidingExposure, guidingGain, setGuidingExposure, setGuidingGain } = useObservatoryControl();
    return (
        <TelescopeControlPanel
            isTracking={false}
            isParked={false}
            onSetTracking={vi.fn()}
            onPark={vi.fn()}
            onUnpark={vi.fn()}
            onStartMove={vi.fn()}
            onStopMove={vi.fn()}
            onSetSlewRate={vi.fn()}
            onStop={vi.fn()}
            isGuiding={isGuiding}
            onStartGuiding={handlers.onStartGuiding}
            onStopGuiding={handlers.onStopGuiding}
            guidingExposure={guidingExposure}
            guidingGain={guidingGain}
            onGuidingExposureChange={setGuidingExposure}
            onGuidingGainChange={setGuidingGain}
            capabilityGates={gates}
        />
    );
};

/** What the status says stops guiding from starting; an older backend leaves it out. */
let refusal: string | null | undefined;
/** Whether the guider says it guides. */
let guiding = false;
/** The guider in the settings. */
let guider = 'simulator';
/** Whether the backend accepts a start. */
let startAccepted = true;

/**
 * Renders the wired panel in a fresh query client.
 * @param gates The capability gates.
 */
function renderPanel(gates?: TelescopeCapabilityGates) {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const panel = () => <QueryClientProvider client={client}><WiredPanel key="panel" gates={gates} /></QueryClientProvider>;
    const view = render(panel());
    return () => view.rerender(panel());
}

/** Gives one of the two guiding buttons. */
const button = (name: 'Start Guiding' | 'Stop Guiding') => screen.getByRole('button', { name: new RegExp(name) }) as HTMLButtonElement;

/** Tells whether a button shows the pending state. */
const isPending = (element: HTMLElement) => element.className.includes('pending') || element.getAttribute('aria-busy') === 'true';

beforeEach(() => {
    refusal = undefined;
    guiding = false;
    guider = 'simulator';
    startAccepted = true;
    callBackendMock.mockReset();
    callBackendMock.mockImplementation(async (method: string) => {
        if (method === 'guiding:start') {
            guiding = startAccepted;
            return startAccepted;
        }
        if (method === 'guiding:stop') {
            guiding = false;
            return true;
        }
        if (method === 'observatory:get_active_telescope') {
            return {
                id: 't1', name: 'Scope', guiding_protocol: guider, altitude_limits_enabled: true, min_altitude_deg: 0, max_altitude_deg: 90,
                hour_angle_limits_enabled: false, max_hour_angle_hours: 2, flip_hour_angle_deg: 1,
            };
        }
        throw new Error(`unexpected ${method}`);
    });
});

describe('Start Guiding and Stop Guiding', () => {
    /** Start uses what the Limits tab shows, not fixed values. */
    it('starts with the exposure and gain of the Limits tab', async () => {
        renderPanel();
        fireEvent.click(screen.getByRole('tab', { name: 'Limits' }));
        fireEvent.change(screen.getByLabelText('Guiding Exposure Seconds'), { target: { value: '2.5' } });
        fireEvent.change(screen.getByLabelText('Guiding Gain'), { target: { value: '55' } });
        fireEvent.click(screen.getByRole('tab', { name: 'Mount' }));
        await waitFor(() => expect(button('Start Guiding').disabled).toBe(false));
        await act(async () => { fireEvent.click(button('Start Guiding')); });
        // Calibrating takes minutes, so the call is given longer than usual.
        expect(callBackendMock).toHaveBeenCalledWith('guiding:start', { exposure_s: 2.5, gain: 55 }, { timeoutMs: 600_000 });
    });

    /** Only one of the two can be pressed at a time. */
    it('follows the guider: only Stop is on while it guides', async () => {
        guiding = true;
        const rerender = renderPanel();
        await waitFor(() => expect(button('Stop Guiding').disabled).toBe(false));
        expect(button('Start Guiding').disabled).toBe(true);

        await act(async () => { fireEvent.click(button('Stop Guiding')); });
        expect(callBackendMock).toHaveBeenCalledWith('guiding:stop', {});
        // The next pushed state draws the panel again.
        rerender();
        await waitFor(() => expect(button('Start Guiding').disabled).toBe(false));
        expect(button('Stop Guiding').disabled).toBe(true);
        expect(isPending(button('Stop Guiding'))).toBe(false);
    });

    /** A start the guider did not accept does not leave the button waiting. */
    it('ends the pending state when guiding did not start', async () => {
        startAccepted = false;
        renderPanel();
        await waitFor(() => expect(button('Start Guiding').disabled).toBe(false));
        await act(async () => { fireEvent.click(button('Start Guiding')); });
        expect(isPending(button('Start Guiding'))).toBe(false);
        expect(button('Start Guiding').disabled).toBe(false);
    });

    /** The app only listens to PHD2, so it must not offer to stop it. */
    it('is off while PHD2 guides', async () => {
        guiding = true;
        guider = 'phd2';
        renderPanel();
        await waitFor(() => expect(callBackendMock).toHaveBeenCalledWith('observatory:get_active_telescope', {}));
        expect(button('Start Guiding').disabled).toBe(true);
        expect(button('Stop Guiding').disabled).toBe(true);
    });

    /** Both buttons are off, and send nothing, while guiding belongs to another program. */
    it('is off when the guiding gate is off', async () => {
        guiding = true;
        renderPanel({ mount: { disabled: false, reason: '' }, guiding: { disabled: true, reason: 'Ekos controls the guiding.' } });
        await waitFor(() => expect(callBackendMock).toHaveBeenCalledWith('observatory:get_active_telescope', {}));
        expect(button('Start Guiding').disabled).toBe(true);
        expect(button('Stop Guiding').disabled).toBe(true);
        fireEvent.click(button('Stop Guiding'));
        expect(callBackendMock).not.toHaveBeenCalledWith('guiding:stop', {});
    });
});

describe('when the status says whether guiding can start', () => {
    /** With no refusal any guider can be started, PHD2 too; with one, Start is off. */
    it.each([[null, false], ['PHD2 is not connected.', true]])('follows the refusal %s', async (reason, isOff) => {
        refusal = reason;
        guider = 'phd2';
        renderPanel();
        await waitFor(() => expect(button('Start Guiding').disabled).toBe(isOff));
        expect(screen.queryByText('PHD2 is not connected.')).toBeNull();
    });

    /** Guiding that runs can always be stopped. */
    it('keeps Stop on while the mount guides', async () => {
        refusal = 'Guiding is already running.';
        guider = 'phd2';
        guiding = true;
        renderPanel();
        await waitFor(() => expect(button('Stop Guiding').disabled).toBe(false));
    });
});
