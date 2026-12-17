/**
 * @file test_targetHandoff.test.tsx
 * @description Checks that a target handed to the Astronomy Manager through the hand-off store
 * (an AI agent's "navigate to the Astronomy Manager with this target") is the target it shows,
 * both when the request waits for the display to mount and when it arrives while it is open,
 * and that it wins over the first target of the list.
 */

import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, render, waitFor } from '@testing-library/react';
import { postHandoff, resetHandoffsForTests } from '../../common/utils/displayHandoffStore';
import { ASTRONOMY_SELECT_TARGET_KIND } from '../../common/utils/navigateTarget';

vi.mock('../hooks/useTargetBrowserItems', () => ({
    useTargetBrowserItems: () => ({
        items: [
            { id: 'Albireo', value: 'Albireo', label: 'Albireo' },
            { id: 'Navi', value: 'Navi', label: 'Navi' },
            { id: 'Vega', value: 'Vega', label: 'Vega' },
        ],
        filterText: '', setFilterText: () => undefined, isLoading: false, isError: false, retry: () => undefined,
    }),
}));

vi.mock('../hooks/useSpectralClassBrowserItems', () => ({
    ALL_SPECTRAL_CLASSES_VALUE: '__all__',
    useSpectralClassBrowserItems: () => ({
        items: [], filterText: '', setFilterText: () => undefined, isLoading: false, isError: false, retry: () => undefined,
    }),
}));

vi.mock('../hooks/useStarsBySpectralClassList', () => ({
    useStarsBySpectralClassList: () => ({
        items: [], filterText: '', setFilterText: () => undefined, page: 1, setPage: () => undefined,
        selectStar: () => undefined, rememberPickedStar: () => undefined, hasMore: false, totalPages: 1,
        isLoading: false, isError: false, retry: () => undefined,
    }),
}));

/** Every target whose star list the display asked for, in order. */
const requestedTargets: (string | undefined)[] = [];
vi.mock('../../common/queries/useAstronomyListQuery', () => ({
    useAstronomyListQuery: (options: { targetId?: string }) => {
        requestedTargets.push(options.targetId);
        return { data: [], isLoading: false, isError: false, error: null, refetch: () => undefined };
    },
}));
vi.mock('../../common/queries/useAstronomyCountQuery', () => ({
    useAstronomyCountQuery: () => ({ data: 0 }),
}));
vi.mock('../hooks/useSpectrumData', () => ({
    useSpectrumData: () => ({ astronomyData: null, loading: false, error: null, replaceAstronomyData: () => undefined }),
}));

import { AstronomyManager } from '../AstronomyManager';

describe('Astronomy Manager target hand-off', () => {
    beforeEach(() => {
        requestedTargets.length = 0;
        localStorage.clear();
    });

    afterEach(() => {
        resetHandoffsForTests();
    });

    /** A target posted before the display mounts is selected instead of the first target. */
    it('selects the handed-off target on first mount', async () => {
        postHandoff('Astronomy Manager', ASTRONOMY_SELECT_TARGET_KIND, { targetId: 'Navi' });
        render(<AstronomyManager />);
        await waitFor(() => expect(requestedTargets[requestedTargets.length - 1]).toBe('Navi'));
    });

    /** A target posted while the display is open replaces the one it shows. */
    it('selects a target handed off while the display is open', async () => {
        render(<AstronomyManager />);
        await waitFor(() => expect(requestedTargets[requestedTargets.length - 1]).toBe('Albireo'));
        act(() => {
            postHandoff('Astronomy Manager', ASTRONOMY_SELECT_TARGET_KIND, { targetId: 'Vega' });
        });
        await waitFor(() => expect(requestedTargets[requestedTargets.length - 1]).toBe('Vega'));
    });
});
