/**
 * @fileoverview Tests of the Focus section of the Camera panel: it shows the position, moves in and out by
 * the chosen step with the right sign, is off behind the command gate or with no focuser, and toasts only a failure.
 */

import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';

const callBackendMock = vi.fn();
const emitToastMock = vi.fn();

vi.mock('../../common/services/backendApi', () => ({
    callBackend: (...args: unknown[]) => callBackendMock(...args),
}));
vi.mock('../../common/utils/emitToast', () => ({
    emitToast: (...args: unknown[]) => emitToastMock(...args),
}));

vi.mock('../../common/components/plotting/TimeSeriesPlot', () => ({ TimeSeriesPlot: () => null }));

/** The telescope state the backend pushes. */
const app = vi.hoisted(() => ({ telescope: {} as Record<string, unknown> }));
vi.mock('../../common/context/AstrometricsContext', async (importActual) => ({
    ...await importActual<Record<string, unknown>>(),
    useOptionalAstrometrics: () => ({ telescope: app.telescope }),
}));

import { FocuserControl, REFOCUS_TIMEOUT_MS } from '../panels/FocuserControl';
import { CameraPanel } from '../panels/CameraPanel';
import { addTemperatureSample } from '../hooks/temperatureHistory';

/** Draws the section with a fresh query client. */
const draw = (section: React.ReactElement) => render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{section}</QueryClientProvider>,
);

/** Lists the backend methods that were called. */
const called = () => callBackendMock.mock.calls.map(([method]) => method);

/** Makes the backend answer the position read and the move. */
function answerBackend(move: () => Promise<boolean> = async () => true) {
    app.telescope = { connection_status: 'Connected', focuser_position: 1234 };
    callBackendMock.mockImplementation(async (method: string) => {
        if (method === 'telescope:indi_devices') return ['Focuser'];
        if (method === 'telescope:indi_properties') return { FOCUS_TEMPERATURE: { elements: { TEMPERATURE: 4.25 } } };
        return method === 'telescope:get_focuser_position' ? 1334 : move();
    });
}

describe('FocuserControl', () => {
    beforeEach(() => {
        callBackendMock.mockReset();
        emitToastMock.mockReset();
    });

    /** The position and the temperature are shown. */
    it('shows the focuser position and temperature', async () => {
        answerBackend();
        draw(<FocuserControl />);
        expect(await screen.findByText('1234')).toBeTruthy();
        expect(await screen.findByText('4.3 °C')).toBeTruthy();
    });

    /** With no telescope a dash shows and the buttons are off. */
    it('shows a dash and disables the buttons with no focuser', async () => {
        answerBackend();
        app.telescope = { connection_status: 'Disconnected', focuser_position: 0 };
        draw(<FocuserControl />);
        await screen.findByText('4.3 °C');
        expect(screen.getByText('—')).toBeTruthy();
        expect((screen.getByRole('button', { name: 'Focus in' }) as HTMLButtonElement).disabled).toBe(true);
        expect((screen.getByRole('button', { name: 'Focus out' }) as HTMLButtonElement).disabled).toBe(true);
    });

    /** Out sends a positive count, In a negative one, both with the default step. */
    it('moves out with positive steps and in with negative steps', async () => {
        answerBackend();
        draw(<FocuserControl />);
        await screen.findByText('1234');
        fireEvent.click(screen.getByRole('button', { name: 'Focus out' }));
        await waitFor(() => expect(callBackendMock).toHaveBeenCalledWith('telescope:focus_move', { steps: 100 }));
        await waitFor(() => expect((screen.getByRole('button', { name: 'Focus in' }) as HTMLButtonElement).disabled).toBe(false));
        fireEvent.click(screen.getByRole('button', { name: 'Focus in' }));
        await waitFor(() => expect(callBackendMock).toHaveBeenCalledWith('telescope:focus_move', { steps: -100 }));
        expect(emitToastMock).not.toHaveBeenCalled();
        // The new position shows without waiting for the next push.
        expect(await screen.findByText('1334')).toBeTruthy();
    });

    /** The picked step size is the one sent. */
    it('uses the chosen step size', async () => {
        answerBackend();
        draw(<FocuserControl />);
        await screen.findByText('1234');
        fireEvent.click(screen.getByRole('button', { name: /Step size/ }));
        fireEvent.click(await screen.findByText('500 steps'));
        fireEvent.click(screen.getByRole('button', { name: 'Focus in' }));
        await waitFor(() => expect(callBackendMock).toHaveBeenCalledWith('telescope:focus_move', { steps: -500 }));
    });

    /** A move that did not happen shows one message; for an error, callBackend has already shown it. */
    it('toasts a refused move, and nothing more for an error', async () => {
        answerBackend(async () => false);
        const { unmount } = draw(<FocuserControl />);
        await screen.findByText('1234');
        fireEvent.click(screen.getByRole('button', { name: 'Focus out' }));
        await waitFor(() => expect(emitToastMock).toHaveBeenCalledWith('Focuser move failed', 'error'));
        unmount();
        emitToastMock.mockReset();
        answerBackend(async () => { throw new Error('boom'); });
        draw(<FocuserControl />);
        await screen.findByText('1234');
        fireEvent.click(screen.getByRole('button', { name: 'Focus out' }));
        await waitFor(() => expect((screen.getByRole('button', { name: 'Focus out' }) as HTMLButtonElement).disabled).toBe(false));
        expect(emitToastMock).not.toHaveBeenCalled();
    });

    /** Refocus asks the telescope and says so until it has finished. */
    it('refocuses and shows Refocusing meanwhile', async () => {
        let finish: (value: boolean) => void = () => {};
        answerBackend(() => new Promise<boolean>((resolve) => { finish = resolve; }));
        draw(<FocuserControl />);
        await screen.findByText('1234');
        fireEvent.click(screen.getByRole('button', { name: 'Refocus' }));
        expect(callBackendMock).toHaveBeenCalledWith('telescope:refocus', {}, { timeoutMs: REFOCUS_TIMEOUT_MS });
        expect((screen.getByRole('button', { name: 'Refocusing' }) as HTMLButtonElement).disabled).toBe(true);
        expect((screen.getByRole('button', { name: 'Focus in' }) as HTMLButtonElement).disabled).toBe(true);
        await act(async () => { finish(true); });
        expect(await screen.findByRole('button', { name: 'Refocus' })).toBeTruthy();
    });

    /** A running session turns the moves off and leaves Refocus on. */
    it('keeps Refocus on while the moves are off', async () => {
        answerBackend();
        draw(<FocuserControl disabled refocusDisabled={false} />);
        await screen.findByText('1234');
        expect((screen.getByRole('button', { name: 'Refocus' }) as HTMLButtonElement).disabled).toBe(false);
    });

    /** Behind the command gate nothing can move, but reading the position is not commanding. */
    it('still shows the position when commands are disabled', async () => {
        answerBackend();
        draw(<FocuserControl disabled />);
        expect(await screen.findByText('1234')).toBeTruthy();
        expect((screen.getByRole('button', { name: 'Focus in' }) as HTMLButtonElement).disabled).toBe(true);
        expect((screen.getByRole('button', { name: 'Focus out' }) as HTMLButtonElement).disabled).toBe(true);
        expect(called()).not.toContain('telescope:focus_move');
    });
});

describe('Camera panel', () => {
    /** Cooling and focus are side by side, each with its own reason to be off. */
    it('shows the Cooling and Focus sections', async () => {
        callBackendMock.mockReset();
        answerBackend();
        draw(<CameraPanel cooling={{ disabled: false, reason: '' }} focuser={{ disabled: false, reason: '' }} filter={{ disabled: false, reason: '' }} />);
        expect(screen.getByRole('heading', { name: 'Cooling' })).toBeTruthy();
        expect(screen.getByRole('heading', { name: 'Focus' })).toBeTruthy();
        expect(await screen.findByText('1234')).toBeTruthy();
        expect(screen.queryByTestId('command-gate')).toBeNull();
        expect((screen.getByRole('button', { name: 'Refocus' }) as HTMLButtonElement).disabled).toBe(false);
        // Not built yet, so it is off even while commands are allowed.
        expect((screen.getByRole('button', { name: 'Warm Up' }) as HTMLButtonElement).disabled).toBe(true);
    });

    /** A delegated focuser greys only the focuser. */
    it('greys only the part that may not be commanded', async () => {
        callBackendMock.mockReset();
        answerBackend();
        draw(<CameraPanel cooling={{ disabled: false, reason: '' }} focuser={{ disabled: true, reason: 'Ekos controls the focuser.' }} filter={{ disabled: false, reason: '' }} />);
        expect((screen.getByRole('button', { name: 'Focus in' }) as HTMLButtonElement).disabled).toBe(true);
        expect(screen.getAllByTestId('command-gate')).toHaveLength(1);
        expect(screen.getByRole('button', { name: 'Why unavailable?' })).toBeTruthy();
    });

    /** The graph has one line for each temperature that is reported. */
    it('draws the temperatures that were read', async () => {
        callBackendMock.mockReset();
        answerBackend();
        draw(<CameraPanel cooling={{ disabled: false, reason: '' }} focuser={{ disabled: false, reason: '' }} filter={{ disabled: false, reason: '' }} />);
        act(() => addTemperatureSample({ time: 1, cameraC: null, focuserC: 4 }));
        const graph = screen.getByRole('figure', { name: 'Temperature since the app was opened' });
        expect(within(graph).getByText('Focuser')).toBeTruthy();
        expect(within(graph).queryByText('Camera')).toBeNull();
        act(() => addTemperatureSample({ time: 2, cameraC: -10, focuserC: 4 }));
        expect(within(graph).getByText('Camera')).toBeTruthy();
    });
});
