/**
 * @fileoverview Tests of the Device Properties panel: in Safe Mode the values can be read but nothing can be
 * sent, with the reason in the panel header; when commands are allowed, a switch and a value are sent.
 */

import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

const callBackendMock = vi.fn();

vi.mock('../../common/services/backendApi', () => ({
    callBackend: (...args: unknown[]) => callBackendMock(...args),
}));

import { IndiStatusPanel } from '../IndiStatusPanel';

const REASON = 'Ekos controls the equipment.';

/** Draws the panel and selects its one device. */
async function openDevice(commandsDisabled: boolean): Promise<void> {
    render(<IndiStatusPanel commandsDisabled={commandsDisabled} commandsDisabledReason={commandsDisabled ? REASON : ''} />);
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
});
