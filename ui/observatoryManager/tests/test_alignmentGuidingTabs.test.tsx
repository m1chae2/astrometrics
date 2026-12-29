/**
 * @file test_alignmentGuidingTabs.test.tsx
 * @description Tests of which tab the Alignment and Guiding panel shows.
 */
import React from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen } from '@testing-library/react';

const app = vi.hoisted(() => ({ telescope: {} as { guiding_state?: string | null } }));
vi.mock('../../common/context/AstrometricsContext', () => ({ useAstrometrics: () => app }));
vi.mock('../ObservatoryNightContext', () => ({ useObservatoryNight: () => ({ isLive: true, nightId: null }) }));
vi.mock('../hooks/useNightAlignmentAttempts', () => ({ useNightAlignmentAttempts: () => ({ attempts: [] }) }));
vi.mock('../panels/GuidingStatusPanel', () => ({ GuidingTargetPlot: () => null }));

import { AlignmentGuidingTabs, GUIDING_PAUSE_HOLD_MS } from '../panels/AlignmentGuidingTabs';

/** The name of the chosen tab. */
const chosen = () => screen.getByRole('tab', { selected: true }).textContent;
/** A new panel element. */
const panel = () => <AlignmentGuidingTabs alignmentAttempts={[]} guidingHistory={[]} />;

afterEach(() => { vi.useRealTimers(); app.telescope = {}; });

describe('AlignmentGuidingTabs', () => {
    it('follows guiding, but not through a short pause', () => {
        vi.useFakeTimers();
        const { rerender } = render(panel());
        expect(chosen()).toBe('Alignment');
        app.telescope = { guiding_state: 'guiding' };
        rerender(panel());
        expect(chosen()).toBe('Guiding target');
        app.telescope = { guiding_state: null };
        rerender(panel());
        act(() => { vi.advanceTimersByTime(GUIDING_PAUSE_HOLD_MS - 1000); });
        expect(chosen()).toBe('Guiding target');
        act(() => { vi.advanceTimersByTime(2000); });
        expect(chosen()).toBe('Alignment');
    });

    it('keeps the tab the user picked', () => {
        const { rerender } = render(panel());
        fireEvent.click(screen.getByRole('tab', { name: 'Alignment' }));
        app.telescope = { guiding_state: 'guiding' };
        rerender(panel());
        expect(chosen()).toBe('Alignment');
    });
});
