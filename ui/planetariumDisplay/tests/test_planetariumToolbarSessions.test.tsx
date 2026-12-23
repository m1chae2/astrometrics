/**
 * @file test_planetariumToolbarSessions.test.tsx
 * @description Tests that the Planetarium toolbar still offers its session picker (now the shared
 * SessionPicker): "No Session Selected" first, "All Nights (Newest of Each Target)" and each past
 * night with its counts, the picked entry on the button, and the pick reported to the caller.
 */

import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import userEvent from '@testing-library/user-event';
import { render, screen, within } from '@testing-library/react';

vi.mock('../../common/components/PlanningTimeIndicator', () => ({ PlanningTimeIndicator: () => null }));

import { PlanetariumToolbar } from '../components/PlanetariumToolbar';
import type { Alignment } from '../../common/types/backendTypes';

/**
 * Makes an alignment with some measured offsets, a few of them plate solves.
 * @param frameCount The number of offsets.
 * @param solves The number of plate solves.
 * @return The alignment.
 */
const alignment = (frameCount: number, solves: number): Alignment => ({
    id: 'a', targetName: 'M 81', frameCount, rmsRaArcsec: 0, rmsDecArcsec: 0, rmsTotalArcsec: 0,
    driftRaArcsecPerMin: 0, driftDecArcsecPerMin: 0, elapsedS: 0,
    attempts: Array.from({ length: solves }, () => ({ status: 'aligned' })),
});

const sessions = [
    {
        night: '2026-09-24',
        polar_alignment_error_arcmin: 2,
        alignments: [...Array.from({ length: 7 }, () => alignment(40, 0)), alignment(41, 1)],
    },
    { night: '2026-09-23', alignments: [alignment(2, 2)] },
];

/**
 * Renders the toolbar with the given session choice.
 * @param selectedSessionId The picked session id, 'all', or null.
 * @param onSelectSession The pick handler.
 * @return The render result.
 */
function renderToolbar(selectedSessionId: string | null, onSelectSession = vi.fn()) {
    const noop = (): void => undefined;
    return render(
        <PlanetariumToolbar
            showStars onToggleStars={noop} showFOV onToggleFOV={noop} showEnvironment onToggleEnvironment={noop}
            showGrid onToggleGrid={noop} showMyStars onToggleMyStars={noop} showConstellations onToggleConstellations={noop}
            showTelescope onToggleTelescope={noop} availableSessions={sessions}
            selectedSessionId={selectedSessionId} onSelectSession={onSelectSession}
            currentFOV={10}
        />,
    );
}

describe('PlanetariumToolbar session picker', () => {
    /** With nothing picked the button reads "No Session Selected" and the menu lists the choices. */
    it('offers no session, all nights and each night', async () => {
        const user = userEvent.setup();
        renderToolbar(null);
        await user.click(screen.getByRole('button', { name: 'Session: No Session Selected' }));
        const menu = screen.getByRole('group', { name: 'Session' });
        expect(within(menu).getAllByRole('button').map((entry) => entry.textContent)).toEqual([
            'No Session Selected',
            'All Nights (Newest of Each Target)',
            "2026-09-24 (8 targets, 1 sync • PA: 2.0')",
            '2026-09-23 (2 syncs)',
        ]);
    });

    /** Picking an entry reports its id; picking the first entry reports null. */
    it('reports the picked session', async () => {
        const user = userEvent.setup();
        const onSelectSession = vi.fn();
        renderToolbar('all', onSelectSession);
        expect(screen.getByRole('button', { name: 'Session: All Nights (Newest of Each Target)' })).toBeTruthy();
        await user.click(screen.getByRole('button', { name: /^Session:/ }));
        await user.click(screen.getByRole('button', { name: '2026-09-23 (2 syncs)' }));
        expect(onSelectSession).toHaveBeenLastCalledWith('2026-09-23');
        await user.click(screen.getByRole('button', { name: /^Session:/ }));
        await user.click(screen.getByRole('button', { name: 'No Session Selected' }));
        expect(onSelectSession).toHaveBeenLastCalledWith(null);
    });
});

describe('PlanetariumToolbar Measured Stars layer', () => {
    /** The Layers menu offers "Measured Stars" and no longer "Deep Catalog". */
    it('labels the library star switch Measured Stars', async () => {
        const user = userEvent.setup();
        renderToolbar(null);
        await user.click(screen.getByRole('button', { name: /Layers/ }));
        expect(screen.getByRole('checkbox', { name: 'Measured Stars' })).toBeTruthy();
        expect(screen.queryByRole('checkbox', { name: 'Deep Catalog' })).toBeNull();
    });
});
