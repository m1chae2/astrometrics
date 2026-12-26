/**
 * @fileoverview Tests of the filter row of the Camera panel: it lists the wheel's filters in slot order,
 * sends a new pick once, is off behind the command gate, and shows a dash with no filter wheel.
 */

import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

const callBackendMock = vi.fn();
const emitToastMock = vi.fn();
vi.mock('../../common/services/backendApi', () => ({ callBackend: (...args: unknown[]) => callBackendMock(...args) }));
vi.mock('../../common/utils/emitToast', () => ({ emitToast: (...args: unknown[]) => emitToastMock(...args) }));

import { FilterControl } from '../panels/FilterControl';

/** Builds a device that lists filters, with the given slot in place. */
const wheel = (names: Record<string, string>, slot: number, extra = {}) => ({
    FILTER_NAME: { elements: names },
    FILTER_SLOT: { elements: { FILTER_SLOT_VALUE: slot } },
    ...extra,
});

let devices: Record<string, unknown>;
let answer: () => Promise<boolean>;

/** Draws the row. */
function draw(disabled = false): void {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<QueryClientProvider client={client}><FilterControl disabled={disabled} /></QueryClientProvider>);
}

/** Lists the filter changes that were sent. */
const sent = () => callBackendMock.mock.calls.filter(([method]) => method === 'telescope:set_filter').map(([, params]) => params);

/** Waits for the picker that shows the given filter. */
const picker = (current: string) => screen.findByRole('button', { name: `Filter: ${current}` }) as Promise<HTMLButtonElement>;

/** Opens the picker and picks a filter. */
async function pick(current: string, name: string): Promise<void> {
    fireEvent.click(await picker(current));
    fireEvent.click(screen.getByRole('button', { name }));
}

beforeEach(() => {
    devices = {
        'Camera Simulator': wheel({ FILTER_SLOT_NAME_1: 'Red' }, 1, { CCD_EXPOSURE: { elements: {} } }),
        Wheel: wheel({ FILTER_SLOT_NAME_10: 'Dark', FILTER_SLOT_NAME_2: 'SPEC', FILTER_SLOT_NAME_1: 'L', FILTER_SLOT_NAME_3: '' }, 2),
    };
    answer = async () => true;
    emitToastMock.mockReset();
    callBackendMock.mockReset();
    callBackendMock.mockImplementation(async (method: string, params: { device_name: string }) => {
        if (method === 'telescope:indi_devices') return Object.keys(devices);
        return method === 'telescope:indi_properties' ? devices[params.device_name] : answer();
    });
});

describe('FilterControl', () => {
    /** The wheel is read, not the camera, and empty slots are left out. */
    it('lists the filters of the wheel in slot order', async () => {
        draw();
        fireEvent.click(await picker('SPEC'));
        const names = screen.getAllByRole('button').filter((entry) => entry.hasAttribute('aria-pressed')).map((entry) => entry.textContent);
        expect(names).toEqual(['L', 'SPEC', 'Dark']);
    });

    /** A new pick is sent once and the devices are read again. */
    it('sends a new pick once', async () => {
        draw();
        await pick('SPEC', 'L');
        await waitFor(() => expect(sent()).toEqual([{ filter_name: 'L' }]));
        await waitFor(() => expect(callBackendMock.mock.calls.filter(([method]) => method === 'telescope:indi_devices')).toHaveLength(2));
        expect(emitToastMock).not.toHaveBeenCalled();
    });

    /** The filter already in place is not sent. */
    it('does nothing for the filter in place', async () => {
        draw();
        await pick('SPEC', 'SPEC');
        expect(sent()).toEqual([]);
    });

    /** Behind the command gate the filter is shown but cannot be changed. */
    it('is off when commands are disabled', async () => {
        draw(true);
        expect((await picker('SPEC')).disabled).toBe(true);
    });

    /** With no filter wheel there is a dash and no picker. */
    it('shows a dash with no filter wheel', async () => {
        devices = { Mount: {} };
        draw();
        await waitFor(() => expect(callBackendMock).toHaveBeenCalledTimes(2));
        expect(screen.getByText('—')).toBeTruthy();
        expect(screen.queryByRole('button')).toBeNull();
    });

    /** A refused change shows one error message. */
    it('toasts a refused change once', async () => {
        answer = async () => false;
        draw();
        await pick('SPEC', 'L');
        await waitFor(() => expect(emitToastMock).toHaveBeenCalledWith('The filter did not change', 'error'));
        expect(emitToastMock).toHaveBeenCalledTimes(1);
    });

    /** A failed call is already reported by callBackend, so the row adds no message and turns on again. */
    it('adds no second message to a failed call', async () => {
        answer = async () => { throw new Error('boom'); };
        draw();
        await pick('SPEC', 'L');
        await waitFor(() => expect(sent()).toHaveLength(1));
        await waitFor(async () => expect((await picker('SPEC')).disabled).toBe(false));
        expect(emitToastMock).not.toHaveBeenCalled();
    });
});
