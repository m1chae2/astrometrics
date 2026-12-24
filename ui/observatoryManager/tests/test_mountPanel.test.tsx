/**
 * @fileoverview Tests of the Mount panel: the time until the meridian flip, the pier side, the altitude and
 * its room above the lowest altitude, dashes for what is not known, and nothing for a past night.
 */

import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';

const callBackendMock = vi.fn();
let telescope: Record<string, string> = {};

vi.mock('../../common/services/backendApi', () => ({
    callBackend: (...args: unknown[]) => callBackendMock(...args),
}));

vi.mock('../../common/context/AstrometricsContext', () => ({
    useAstrometrics: () => ({ telescope }),
}));

import { calculateLST } from '../../planetariumDisplay/utils/siderealTime';
import { LIVE_NIGHT_VALUE_OBJECT, ObservatoryNightContext } from '../ObservatoryNightContext';
import { hourAngleDegrees, MountPanel, secondsToFlip } from '../panels/MountPanel';

/** Draws the panel, live or for a past night. */
function draw(isLive = true) {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return render(
        <QueryClientProvider client={client}>
            <ObservatoryNightContext.Provider value={{ ...LIVE_NIGHT_VALUE_OBJECT, isLive }}>
                <MountPanel />
            </ObservatoryNightContext.Provider>
        </QueryClientProvider>,
    );
}

/** Lists the lines as text. */
const lines = () => Array.from(document.querySelectorAll('.performance-list__line')).map((line) => line.textContent);

/** Answers the backend calls with a mount at longitude 249 east and the given lowest altitude. */
function answer(lowestAltitude: number): void {
    callBackendMock.mockImplementation(async (method: string) => {
        if (method === 'telescope:indi_devices') return ['Mount'];
        if (method === 'telescope:indi_properties') {
            return {
                TELESCOPE_PIER_SIDE: { elements: { PIER_EAST: 'On', PIER_WEST: 'Off' } },
                GEOGRAPHIC_COORD: { elements: { LAT: 45, LONG: 249 } },
            };
        }
        return { altitude_limits_enabled: true, min_altitude_deg: lowestAltitude, flip_hour_angle_deg: 5 };
    });
}

describe('MountPanel', () => {
    beforeEach(() => {
        callBackendMock.mockReset();
        telescope = { connectionStatus: 'Connected', trackingStatus: 'Tracking', altitude: '42° 18′ 0.0″', ra: '00h 00m 00.00s' };
    });
    afterEach(() => vi.useRealTimers());

    /** The hour angle wraps at the half circle, and the flip time counts in sidereal time. */
    it('counts the time to the flip', () => {
        expect(hourAngleDegrees(10, 23)).toBe(25);
        expect(hourAngleDegrees(350, 1)).toBe(-25);
        expect(secondsToFlip(-15, 5)).toBeCloseTo(20 / 360 * 86164, 5);
        expect(secondsToFlip(6, 5)).toBeNull();
    });

    /** All four lines, with the flip 1 h 20 min of sky away. */
    it('shows the live values', async () => {
        vi.useFakeTimers({ toFake: ['Date'] });
        vi.setSystemTime(new Date('2026-12-23T03:00:00Z'));
        const rightAscensionHours = (calculateLST(new Date(), 0, 249) + 15) / 15 % 24;
        const hours = Math.floor(rightAscensionHours);
        const minutes = (rightAscensionHours - hours) * 60;
        telescope.ra = `${hours}h ${Math.floor(minutes)}m ${((minutes % 1) * 60).toFixed(2)}s`;
        answer(30);
        draw();
        await screen.findByText('East');
        await screen.findByText('12.3°');
        expect(lines()).toEqual([
            'Pier sideEast', 'Altitude42.3°', 'Room above lowest altitude12.3°', 'Meridian flip1 h 20 min',
        ]);
    });

    /** Little room is marked Low, and none is marked Below limit. */
    it.each([[40, 'Low2.3°'], [50, 'Below limit-7.7°']])('marks the room above a lowest altitude of %s', async (lowest, text) => {
        answer(lowest);
        draw();
        await screen.findByText('East');
        await screen.findByText(text.replace(/^\D*?(?=-?\d)/, ''));
        expect(lines()[2]).toBe(`Room above lowest altitude${text}`);
    });

    /** A negative altitude as the backend writes it is read. */
    it('reads an altitude below the horizon', () => {
        telescope.altitude = '-4° 43′ 1.46″';
        callBackendMock.mockResolvedValue([]);
        draw();
        expect(lines()[1]).toBe('Altitude-4.7°');
    });

    /** Nothing is made up for a mount that is not connected. */
    it('shows dashes for what is not known', () => {
        telescope = { connectionStatus: 'Disconnected', altitude: '0.0', ra: '00 00 00' };
        callBackendMock.mockResolvedValue([]);
        draw();
        expect(lines()).toEqual(['Pier side—', 'Altitude—', 'Room above lowest altitude—', 'Meridian flip—']);
    });

    /** A past night has no live values. */
    it('is left out for a past night', () => {
        callBackendMock.mockResolvedValue([]);
        expect(draw(false).container.textContent).toBe('');
    });
});
