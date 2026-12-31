/**
 * @fileoverview Tests of the right column: the night's performance with its night picker, the devices with how each is doing, the mount,
 * and a picked device's settings, with the less used ones under "Advanced". In Safe Mode the values can be read but nothing can be
 * sent, with the reason in the panel header; when commands are allowed, a switch and a value are sent.
 */

import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';

const callBackendMock = vi.fn();

vi.mock('../../common/services/backendApi', () => ({
    callBackend: (...args: unknown[]) => callBackendMock(...args),
}));

vi.mock('../../common/context/AstrometricsContext', () => ({
    useAstrometrics: () => ({ telescope: { connection_status: 'Disconnected' } }),
}));

import { IndiStatusPanel } from '../IndiStatusPanel';
import { LIVE_NIGHT_VALUE_OBJECT } from '../ObservatoryNightContext';
import { observingNightId } from '../panels/PerformancePanel';
import type { NightPerformance } from '../../common/types/backendTypes';

const REASON = 'Ekos controls the equipment.';

/** A night picker that shows Live and offers no past night. */
const NIGHT_PICKER = { options: [], nights: undefined, selectedId: null, select: () => undefined, value: LIVE_NIGHT_VALUE_OBJECT };

/** Draws the panel, with the past nights the picker has read. */
function draw(commandsDisabled = false, nights?: NightPerformance[], connectAllowed = false): void {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
        <QueryClientProvider client={client}>
            <IndiStatusPanel
                commandsDisabled={commandsDisabled}
                commandsDisabledReason={commandsDisabled ? REASON : ''}
                connectAllowed={connectAllowed}
                nightPicker={{ ...NIGHT_PICKER, nights }}
            />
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
            { device: 'Mount', name: 'CONNECTION', value: 'On', element: 'CONNECT' },
            { device: 'Mount', name: 'GUIDE_RATE', value: '0.9', element: 'RATE' },
        ]));
    });

    /** During a session, a device that dropped out can be connected; everything else stays off. */
    it('keeps only CONNECT on for a disconnected device during a session', async () => {
        callBackendMock.mockImplementation(async (method: string) => {
            if (method === 'telescope:indi_devices') return ['Mount'];
            if (method === 'telescope:indi_properties') {
                return {
                    CONNECTION: { type: 'Switch', elements: { CONNECT: 'Off', DISCONNECT: 'On' }, perm: 'rw' },
                    GUIDE_RATE: { type: 'Number', elements: { RATE: 0.5 }, perm: 'rw' },
                };
            }
            return true;
        });
        draw(true, undefined, true);
        fireEvent.click(await screen.findByRole('button', { name: 'Mount' }));
        await screen.findByText('RATE: 0.5');
        const button = (name: string) => screen.getByRole('button', { name }) as HTMLButtonElement;
        expect([button('CONNECT'), button('DISCONNECT'), button('Apply')].map((control) => control.disabled))
            .toEqual([false, true, true]);
        fireEvent.click(button('DISCONNECT'));
        fireEvent.click(button('CONNECT'));
        await waitFor(() => expect(sent().map(([, params]) => params))
            .toEqual([{ device: 'Mount', name: 'CONNECTION', value: 'On', element: 'CONNECT' }]));
    });

    /** A connected device stays locked altogether. */
    it('keeps CONNECT off for a connected device during a session', async () => {
        callBackendMock.mockImplementation(async (method: string) => {
            if (method === 'telescope:indi_devices') return ['Mount'];
            if (method === 'telescope:indi_properties') {
                return { CONNECTION: { type: 'Switch', elements: { CONNECT: 'On', DISCONNECT: 'Off' }, perm: 'rw' } };
            }
            return true;
        });
        draw(true, undefined, true);
        fireEvent.click(await screen.findByRole('button', { name: 'Mount' }));
        const connect = await screen.findByRole('button', { name: 'CONNECT' }) as HTMLButtonElement;
        expect(connect.disabled).toBe(true);
        expect((screen.getByRole('button', { name: 'DISCONNECT' }) as HTMLButtonElement).disabled).toBe(true);
    });

    /** Each device says in a word how it is doing. */
    it('tells a connected device from one that is not and one with a fault', async () => {
        const properties: Record<string, unknown> = {
            Mount: { CONNECTION: { elements: { CONNECT: 'On' }, state: 'Ok' } },
            Focuser: { CONNECTION: { elements: { CONNECT: 'Off' }, state: 'Idle' } },
            Camera: { CONNECTION: { elements: { CONNECT: 'On' }, state: 'Ok' }, CCD_TEMPERATURE: { elements: {}, state: 'Alert' } },
        };
        callBackendMock.mockImplementation(async (method: string, params: { device: string }) => {
            if (method === 'telescope:indi_devices') return Object.keys(properties);
            return method === 'telescope:indi_properties' ? properties[params.device] : null;
        });
        draw();
        await screen.findByRole('button', { name: 'Mount' });
        expect(screen.getAllByRole('listitem').map((line) => line.textContent)).toEqual(['MountConnected', 'FocuserDisconnected', 'CameraFault']);
    });

    /** The night's performance comes first and stays; the mount's place gives way to a picked device. */
    it('shows the last recorded night, with its date, until tonight has a number', async () => {
        const tonight = observingNightId(new Date());
        const nights = [
            { night: tonight, guiding_rms_arcsec: 9, guiding_rms_total: 9 }, { night: '2026-09-30', guiding_rms_arcsec: null, guiding_rms_total: null, time_lost_s: null },
            { night: '2026-09-24', guiding_rms_arcsec: 1.24, guiding_rms_total: 1.24 }, { night: '2026-09-21', guiding_rms_arcsec: 0.5, guiding_rms_total: 0.5 },
        ] as unknown as NightPerformance[];
        let tonightNumbers: object | null = null;
        callBackendMock.mockImplementation(async (method: string) => {
            if (method === 'telescope:indi_devices') return ['Mount'];
            if (method === 'performance:get') return tonightNumbers;
            return {};
        });
        draw(false, nights);
        expect(await screen.findByText('Last recorded night: 2026-09-24')).toBeTruthy();
        expect(screen.getByText('1.24″')).toBeTruthy();
        cleanup();
        tonightNumbers = { guiding_rms_arcsec: 0.6, guiding_rms_total: 0.6 };
        draw(false, nights);
        expect(await screen.findByText('0.60″')).toBeTruthy();
        expect(screen.queryByText(/Last recorded night/)).toBeNull();
    });

    it('shows the performance of the night, marked against the limits of the equipment', async () => {
        callBackendMock.mockImplementation(async (method: string) => {
            if (method === 'telescope:indi_devices') return ['Mount'];
            if (method === 'performance:get') return { guiding_rms_total: 1.236, guiding_level: 'high', guiding_lost_fraction: 0.006, tracking_drift_arcsec_per_min: 0.01, focus_change_c: 3, time_lost_s: 18929, polar_alignment_error_arcmin: null };
            if (method === 'performance:get_limits') return { guiding_lost_fraction: 0.094 };
            return {};
        });
        draw();
        await screen.findByText('High');
        const lines = Array.from(screen.getByText('Guiding error').closest('dl')!.querySelectorAll('.performance-list__line')).map((line) => line.textContent);
        expect(lines).toEqual([
            'Guiding errorHigh1.24″', 'Guiding frames lostGood0.6%', 'Tracking drift0.01″/min',
            'Polar alignment error—', 'Temperature change since focus3.0 °C', 'Time not imaging5 h 15 min',
            // Nothing was read from the telescope computer for this night.
            'Battery, lowest—', 'Energy used—', 'Computer temperature, highest—',
            'Low voltage—', 'Devices dropped out—', 'Restarts—',
        ]);
        const titles = () => Array.from(document.querySelectorAll('.panel__title-text')).map((title) => title.textContent);
        expect(titles()).toEqual(['Performance', 'Devices', 'Mount']);
        const performancePanel = screen.getByText('Performance').closest('.panel__header') as HTMLElement;
        expect(within(performancePanel).getByRole('button', { name: 'Night: Live' })).toBeTruthy();
        fireEvent.click(screen.getByRole('button', { name: 'Mount' }));
        expect(titles()).toEqual(['Performance', 'Devices', 'Mount']);
        expect(screen.queryByText('Pier side')).toBeNull();
        fireEvent.click(screen.getByRole('button', { name: 'Close device' }));
        expect(screen.getByText('Pier side')).toBeTruthy();
    });

    /** The computer and power lines, with what needs a look in the warning color. */
    it('shows how the telescope computer and its power did', async () => {
        const at = (hour: number, minute: number) => new Date(2026, 8, 25, hour, minute).toISOString();
        const health = {
            lowest_voltage_v: 11.94, energy_used_wh: 83.6, highest_temperature_c: 81,
            events: [
                { time: at(2, 14), kind: 'low_voltage' }, { time: at(2, 30), kind: 'low_voltage' },
                { time: at(23, 32), kind: 'device_lost', device: 'Guide camera' },
            ],
        };
        callBackendMock.mockImplementation(async (method: string) => {
            if (method === 'telescope:indi_devices') return ['Mount'];
            if (method === 'performance:get') return { time_lost_s: 60, health };
            return {};
        });
        draw();
        await screen.findByText('11.9 V');
        const lines = Array.from(screen.getByText('Restarts').closest('dl')!.querySelectorAll('.performance-list__line')).slice(6);
        expect(lines.map((line) => line.textContent)).toEqual([
            'Battery, lowest11.9 V', 'Energy used84 Wh', 'Computer temperature, highestHigh81.0 °C',
            'Low voltage2 times, first 2:14 AM', 'Devices dropped outGuide camera, 11:32 PM', 'RestartsNone',
        ]);
        const yellow = lines.filter((line) => line.querySelector('.performance-list__value--warning'));
        expect(yellow.map((line) => line.querySelector('dt')!.textContent)).toEqual([
            'Computer temperature, highest', 'Low voltage', 'Devices dropped out',
        ]);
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
