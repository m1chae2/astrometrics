/**
 * @fileoverview Tests of the Cooling section: it reads and sets the main camera, not the guide camera, refuses a
 * temperature out of range, and only reads while the app may not command the equipment. The Camera panel's
 * Warm Up button is on only while the cooler is.
 */

import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

const callBackendMock = vi.fn();
vi.mock('../../common/services/backendApi', () => ({ callBackend: (...args: unknown[]) => callBackendMock(...args) }));
vi.mock('../../common/components/plotting/TimeSeriesPlot', () => ({ TimeSeriesPlot: () => null }));

import { CameraPanel } from '../panels/CameraPanel';
import { CoolingControl } from '../panels/CoolingControl';

/** Builds a cooled camera of a given width. */
const cooledCamera = (width: number, temperature: number, extra = {}) => ({
    CCD_INFO: { elements: { CCD_MAX_X: width, CCD_MAX_Y: width } },
    CCD_TEMPERATURE: { elements: { CCD_TEMPERATURE_VALUE: temperature }, state: 'Ok' },
    CCD_COOLER: { elements: { COOLER_ON: 'On', COOLER_OFF: 'Off' } },
    ...extra,
});
let devices: Record<string, unknown>;

/** Draws the section. */
function draw(disabled = false): void {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<QueryClientProvider client={client}><CoolingControl disabled={disabled} /></QueryClientProvider>);
}

/** Lists the settings that were sent. */
const sent = () => callBackendMock.mock.calls.filter(([method]) => method === 'telescope:set_indi_property').map(([, params]) => params);

const button = (name: string) => screen.getByRole('button', { name }) as HTMLButtonElement;

beforeEach(() => {
    devices = {
        'Guide Camera': cooledCamera(1280, 5),
        'Main Camera': cooledCamera(3008, -10, { CCD_COOLER_POWER: { elements: { CCD_COOLER_VALUE: 42.4 } } }),
    };
    callBackendMock.mockReset();
    callBackendMock.mockImplementation(async (method: string, params: Record<string, string>) => {
        // The camera takes a setting at once, so the next read shows it.
        if (method === 'telescope:set_indi_property') {
            const camera = devices[params.device] as Record<string, { elements: Record<string, unknown> }>;
            camera[params.name].elements[params.element] = params.value;
        }
        if (method === 'telescope:indi_devices') return Object.keys(devices);
        return method === 'telescope:indi_properties' ? devices[params.device] : true;
    });
});

describe('CoolingControl', () => {
    /** The main camera is the one with the most pixels. */
    it('shows and sets the main camera', async () => {
        draw();
        expect(await screen.findByText('-10.0 °C')).toBeTruthy();
        expect(screen.getByText('42%')).toBeTruthy();
        expect(screen.getByText('Steady')).toBeTruthy();
        expect(button('Set').disabled).toBe(true);
        fireEvent.change(screen.getByLabelText('Set to (°C)'), { target: { value: '-15' } });
        fireEvent.click(button('Set'));
        await waitFor(() => expect(button('Cooler Off').disabled).toBe(false));
        fireEvent.click(button('Cooler Off'));
        await waitFor(() => expect(sent()).toEqual([
            { device: 'Main Camera', name: 'CCD_TEMPERATURE', value: '-15', element: 'CCD_TEMPERATURE_VALUE' },
            { device: 'Main Camera', name: 'CCD_COOLER', value: 'On', element: 'COOLER_OFF' },
        ]));
    });

    /** A temperature the camera cannot hold is never sent. */
    it('does not send a temperature out of range', async () => {
        draw();
        await screen.findByText('-10.0 °C');
        for (const value of ['-31', '31', '']) {
            fireEvent.change(screen.getByLabelText('Set to (°C)'), { target: { value } });
            expect(button('Set').disabled).toBe(true);
        }
        fireEvent.submit(button('Set').closest('form') as HTMLFormElement);
        expect(sent()).toEqual([]);
    });

    /** While the temperature is on its way the word says so, also when the camera warms with its cooler off. */
    it('says when the temperature is changing', async () => {
        devices = { Camera: cooledCamera(3008, -7, {
            CCD_TEMPERATURE: { elements: { CCD_TEMPERATURE_VALUE: -7 }, state: 'Busy' }, CCD_COOLER: { elements: { COOLER_ON: 'Off', COOLER_OFF: 'On' } },
        }) };
        draw();
        expect(await screen.findByText('Changing')).toBeTruthy();
        expect(screen.queryByText('Off')).toBeNull();
    });

    /** Turning the cooler on again sends the chosen temperature again, as some cameras forget it. */
    it('sends the temperature again with Cooler On', async () => {
        devices = { Camera: cooledCamera(3008, 8, { CCD_COOLER: { elements: { COOLER_ON: 'Off', COOLER_OFF: 'On' } } }) };
        draw();
        expect(await screen.findByText('Off')).toBeTruthy();
        fireEvent.change(screen.getByLabelText('Set to (°C)'), { target: { value: '-10' } });
        fireEvent.click(button('Cooler On'));
        await waitFor(() => expect(sent().map((params) => [params.element, params.value])).toEqual([['COOLER_ON', 'On'], ['CCD_TEMPERATURE_VALUE', '-10']]));
    });

    /** The readings stay while the controls are off. */
    it('only reads while commands are off', async () => {
        draw(true);
        expect(await screen.findByText('-10.0 °C')).toBeTruthy();
        for (const name of ['Set', 'Cooler On', 'Cooler Off']) expect(button(name).disabled, name).toBe(true);
    });

    /** With no cooled camera there is nothing to read or set. */
    it('is off without a cooled camera', async () => {
        devices = { Mount: {} };
        draw();
        await waitFor(() => expect(callBackendMock).toHaveBeenCalledTimes(2));
        expect(screen.getAllByText('—')).toHaveLength(2);
        expect(button('Cooler On').disabled).toBe(true);
    });
});

describe('Warm Up', () => {
    const open = { disabled: false, reason: '' };

    /** Draws the Camera panel with the given gate on its cooling. */
    function drawPanel(cooling = open): void {
        const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
        render(<QueryClientProvider client={client}><CameraPanel cooling={cooling} focuser={open} filter={open} /></QueryClientProvider>);
    }

    /** Lists the warm-ups asked for. */
    const warmUps = () => callBackendMock.mock.calls.filter(([method]) => method === 'telescope:warm_camera');

    /** With the cooler on the button starts the warm-up. */
    it('warms the camera while the cooler is on', async () => {
        drawPanel();
        await waitFor(() => expect(button('Warm Up').disabled).toBe(false));
        fireEvent.click(button('Warm Up'));
        await waitFor(() => expect(warmUps()).toEqual([['telescope:warm_camera', {}]]));
    });

    /** There is nothing to warm with the cooler off. */
    it('is off while the cooler is off', async () => {
        devices = { Camera: cooledCamera(3008, 8, { CCD_COOLER: { elements: { COOLER_ON: 'Off', COOLER_OFF: 'On' } } }) };
        drawPanel();
        await screen.findByText('8.0 °C');
        expect(button('Warm Up').disabled).toBe(true);
    });

    /** It follows the other cooling controls: off while the app may not command the equipment. */
    it('is off while the cooling controls are off', async () => {
        drawPanel({ disabled: true, reason: 'A session is running or paused.' });
        await screen.findByText('-10.0 °C');
        expect(button('Warm Up').disabled).toBe(true);
    });

    /** A refused warm-up leaves the button usable. The message is the usual one of a failed call. */
    it('stays usable after a warm-up that was refused', async () => {
        const answer = callBackendMock.getMockImplementation()!;
        callBackendMock.mockImplementation(async (method: string, params: Record<string, string>) => {
            if (method === 'telescope:warm_camera') throw new Error('The camera is taking pictures.');
            return answer(method, params);
        });
        drawPanel();
        await waitFor(() => expect(button('Warm Up').disabled).toBe(false));
        fireEvent.click(button('Warm Up'));
        await waitFor(() => expect(button('Warm Up').getAttribute('aria-busy')).toBeNull());
        fireEvent.click(button('Warm Up'));
        await waitFor(() => expect(warmUps()).toHaveLength(2));
    });
});
