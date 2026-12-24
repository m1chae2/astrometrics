/**
 * @fileoverview Tests of the right column: the devices with how each is doing, the night's performance, the mount,
 * and a picked device's settings, with the less used ones under "Advanced". In Safe Mode the values can be read but nothing can be
 * sent, with the reason in the panel header; when commands are allowed, a switch and a value are sent.
 */

import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

const callBackendMock = vi.fn();

vi.mock('../../common/services/backendApi', () => ({
    callBackend: (...args: unknown[]) => callBackendMock(...args),
}));

vi.mock('../../common/context/AstrometricsContext', () => ({
    useAstrometrics: () => ({ telescope: { connectionStatus: 'Disconnected' } }),
}));

import { IndiStatusPanel } from '../IndiStatusPanel';
import { observingNightId } from '../panels/PerformancePanel';

const REASON = 'Ekos controls the equipment.';

/** Draws the panel. */
function draw(commandsDisabled = false): void {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
        <QueryClientProvider client={client}>
            <IndiStatusPanel commandsDisabled={commandsDisabled} commandsDisabledReason={commandsDisabled ? REASON : ''} />
        </QueryClientProvider>,
    );
}

/** Draws the panel and selects its one device. */
async function openDevice(commandsDisabled: boolean): Promise<void> {
    draw(commandsDisabled);
    fireEvent.click(await screen.findByRole('button', { name: 'Mount' }));
    await screen.findByText('RATE: 0.5');
}

/** Lists the settings that were sent. */
const sent = () => callBackendMock.mock.calls.filter(([method]) => method === 'telescope:set_indi_property');

describe('IndiStatusPanel', () => {
    beforeEach(() => {
        callBackendMock.mockReset();
        callBackendMock.mockImplementation(async (method: string) => {
            if (method === 'telescope:indi_devices') return ['Mount'];
            if (method === 'telescope:indi_properties') {
                return {
                    CONNECTION: { type: 'Switch', elements: { CONNECT: 'Off' }, perm: 'rw' },
                    GUIDE_RATE: { type: 'Number', elements: { RATE: 0.5 }, perm: 'rw' },
                };
            }
            return true;
        });
    });

    /** The values stay visible, every control is off and the header says why. */
    it('only shows the properties in Safe Mode', async () => {
        await openDevice(true);
        for (const control of [
            screen.getByRole('button', { name: 'CONNECT' }),
            screen.getByRole('button', { name: 'Apply' }),
            screen.getByPlaceholderText('New Value'),
        ]) {
            expect((control as HTMLButtonElement | HTMLInputElement).disabled).toBe(true);
            fireEvent.click(control);
        }
        expect(screen.getByRole('button', { name: 'Why unavailable?' })).toBeTruthy();
        expect(screen.getByRole('group', { description: REASON })).toBeTruthy();
        expect(sent()).toEqual([]);
    });

    /** With commands allowed, both kinds of property are sent as before. */
    it('sends a setting when commands are allowed', async () => {
        await openDevice(false);
        expect(screen.queryByRole('button', { name: 'Why unavailable?' })).toBeNull();
        fireEvent.click(screen.getByRole('button', { name: 'CONNECT' }));
        fireEvent.change(screen.getByPlaceholderText('New Value'), { target: { value: '0.9' } });
        fireEvent.click(screen.getByRole('button', { name: 'Apply' }));
        await waitFor(() => expect(sent().map(([, params]) => params)).toEqual([
            { device_name: 'Mount', property_name: 'CONNECTION', value: 'On', element: 'CONNECT' },
            { device_name: 'Mount', property_name: 'GUIDE_RATE', value: '0.9', element: 'RATE' },
        ]));
    });

    /** Each device says in a word how it is doing. */
    it('tells a connected device from one that is not and one with a fault', async () => {
        const properties: Record<string, unknown> = {
            Mount: { CONNECTION: { elements: { CONNECT: 'On' }, state: 'Ok' } },
            Focuser: { CONNECTION: { elements: { CONNECT: 'Off' }, state: 'Idle' } },
            Camera: { CONNECTION: { elements: { CONNECT: 'On' }, state: 'Ok' }, CCD_TEMPERATURE: { elements: {}, state: 'Alert' } },
        };
        callBackendMock.mockImplementation(async (method: string, params: { device_name: string }) => {
            if (method === 'telescope:indi_devices') return Object.keys(properties);
            return method === 'telescope:indi_properties' ? properties[params.device_name] : null;
        });
        draw();
        await screen.findByRole('button', { name: 'Mount' });
        expect(screen.getAllByRole('listitem').map((line) => line.textContent)).toEqual(['MountConnected', 'FocuserDisconnected', 'CameraFault']);
    });

    /** The night's performance is shown until a device is picked, and again when it is closed. */
    it('shows the performance of the night, marked against the limits of the equipment', async () => {
        callBackendMock.mockImplementation(async (method: string) => {
            if (method === 'telescope:indi_devices') return ['Mount'];
            if (method === 'performance:get') return { guiding_rms_arcsec: 1.236, guiding_lost_fraction: 0.006, tracking_drift_arcsec_per_min: 0.01, focus_change_c: 3, time_lost_s: 18929, polar_alignment_error_arcmin: null };
            if (method === 'performance:get_limits') return { guiding_rms_arcsec: 0.74, guiding_lost_fraction: 0.094 };
            return {};
        });
        draw();
        await screen.findByText('High');
        const lines = Array.from(screen.getByText('Guiding error').closest('dl')!.querySelectorAll('.performance-list__line')).map((line) => line.textContent);
        expect(lines).toEqual([
            'Guiding errorHigh1.24″', 'Guiding frames lostGood0.6%', 'Tracking drift0.01″/min',
            'Polar alignment error—', 'Temperature change since focus3.0 °C', 'Time not imaging5 h 15 min',
        ]);
        fireEvent.click(screen.getByRole('button', { name: 'Mount' }));
        expect(screen.queryByText('Performance')).toBeNull();
        expect(screen.queryByText('Pier side')).toBeNull();
        fireEvent.click(screen.getByRole('button', { name: 'Close device' }));
        expect(screen.getByText('Performance')).toBeTruthy();
    });

    /** Only the main settings show at first; the others open by group and close again for another device. */
    it('keeps the less used settings under Advanced', async () => {
        const properties = {
            CONNECTION: { type: 'Switch', elements: { CONNECT: 'On' }, perm: 'rw', group: 'Main Control' },
            DRIVER_INFO: { type: 'Text', label: 'Driver info', elements: {}, perm: 'ro', group: 'General Info' },
            POLLING: { type: 'Number', label: 'Polling', elements: { PERIOD: 1 }, perm: 'rw', group: 'Options' },
        };
        callBackendMock.mockImplementation(async (method: string) => {
            if (method === 'telescope:indi_devices') return ['Mount', 'Focuser'];
            return method === 'telescope:indi_properties' ? properties : null;
        });
        draw();
        fireEvent.click(await screen.findByRole('button', { name: 'Mount' }));
        const advanced = await screen.findByRole('button', { name: 'Advanced' });
        expect(advanced.getAttribute('aria-expanded')).toBe('false');
        expect(screen.queryByText('Polling')).toBeNull();
        fireEvent.click(advanced);
        expect(screen.getByRole('heading', { name: 'General Info' })).toBeTruthy();
        expect(screen.getByRole('heading', { name: 'Options' })).toBeTruthy();
        expect(screen.getByText('Polling')).toBeTruthy();
        fireEvent.click(screen.getByRole('button', { name: 'Focuser' }));
        const nextAdvanced = await screen.findByRole('button', { name: 'Advanced' });
        expect(nextAdvanced.getAttribute('aria-expanded')).toBe('false');
    });

    /** A device with no main group shows everything. */
    it('shows every setting when a device names no main group', async () => {
        await openDevice(false);
        expect(screen.queryByRole('button', { name: 'Advanced' })).toBeNull();
    });

    /** An observing night runs from noon to noon. */
    it('counts the morning to the night before', () => {
        expect(observingNightId(new Date(2026, 11, 24, 3, 0))).toBe('2026-12-23');
        expect(observingNightId(new Date(2026, 11, 24, 21, 0))).toBe('2026-12-24');
        expect(observingNightId(new Date(2027, 0, 1, 2, 0))).toBe('2026-12-31');
    });
});
