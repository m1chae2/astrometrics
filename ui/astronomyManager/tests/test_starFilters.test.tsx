/**
 * @file test_starFilters.test.tsx
 * @description Checks the Astronomy Manager's browse tabs: Targets, Classification and Features. The class
 * and feature lists show library-wide counts without zeros, and picking one lists the matching stars
 * with their class probability.
 */

import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

const filteredQuery = vi.hoisted(() => vi.fn());
vi.mock('../../common/queries/useFilteredStarsQuery', () => ({ useFilteredStarsQuery: filteredQuery }));
const countsRequests = vi.hoisted(() => [] as Array<string | undefined>);
vi.mock('../../common/queries/usePlanetariumCountsQuery', () => ({
  usePlanetariumCountsQuery: (target?: string) => {
    countsRequests.push(target);
    return {
      data: {
        measured: 0, detectedStars: 0, variable: 4, emission: 0, galaxies: 0,
        classes: { O: 0, B: 3, K: 67, C: 0 },
        lines: { 'H-alpha': 7, 'Ca H&K': 12, 'Mg b': 0 },
      },
      isLoading: false,
    };
  },
}));
vi.mock('../hooks/useTargetBrowserItems', () => ({
  useTargetBrowserItems: () => ({
    items: [
      { id: 'M 27', value: 'M 27', label: 'M 27' },
      { id: 'M 31', value: 'M 31', label: 'M 31' },
    ],
    filterText: '', setFilterText: () => undefined, isLoading: false, isError: false, retry: () => undefined,
  }),
}));
vi.mock('../../common/queries/useAstronomyListQuery', () => ({
  useAstronomyListQuery: () => ({ data: [], isLoading: false, isError: false, error: null, refetch: () => undefined }),
}));
vi.mock('../../common/queries/useAstronomyCountQuery', () => ({ useAstronomyCountQuery: () => ({ data: 0 }) }));
vi.mock('../hooks/useSpectrumData', () => ({
  useSpectrumData: () => ({ astronomyData: null, loading: false, error: null, replaceAstronomyData: () => undefined }),
}));

import { AstronomyManager } from '../AstronomyManager';

const rows = [
  { id: 'Gamma Cas', name: 'Gamma Cas', ra: 14, dec: 60, magnitude: 2.4, spectralType: 'B', hasSpectra: true, hasPhotometry: false, classProbability: 0.8 },
];

/** Reads the filters and scope of the latest star list request. */
const lastRequest = () => filteredQuery.mock.calls.slice(-1)[0];

describe('Astronomy Manager browse tabs', () => {
  beforeEach(() => {
    localStorage.clear();
    countsRequests.length = 0;
    filteredQuery.mockReset();
    filteredQuery.mockReturnValue({ data: { stars: rows, total: 1 }, isLoading: false, isError: false, refetch: vi.fn() });
  });

  /** The chip row is gone; three tabs sit on the Targets panel. */
  it('has the three tabs and no chip row', async () => {
    render(<AstronomyManager />);
    expect(screen.queryByTestId('star-filter-bar')).toBeNull();
    expect((await screen.findAllByRole('tab')).map((tab) => tab.textContent)).toEqual(['Targets', 'Classification', 'Features']);
    expect(screen.queryByRole('radio', { name: /All targets/ })).toBeNull();
    expect(countsRequests.every((target) => target === undefined)).toBe(true);
  });

  /** Classes show their counts, zeros are hidden, and a pick lists the class library-wide. */
  it('lists classes with counts and picks one', async () => {
    const user = userEvent.setup();
    render(<AstronomyManager />);
    await user.click(await screen.findByRole('tab', { name: 'Classification' }));
    expect(screen.getByText('67 stars')).toBeTruthy();
    expect(screen.getByRole('radio', { name: /^B/ })).toBeTruthy();
    expect(screen.queryByRole('radio', { name: /^O/ })).toBeNull();
    expect(screen.queryByRole('radio', { name: /carbon/ })).toBeNull();
    await user.click(screen.getByRole('radio', { name: /^K/ }));
    expect(await screen.findByText('Gamma Cas')).toBeTruthy();
    expect(screen.getByText(/B · 80% likely/)).toBeTruthy();
    expect(screen.getByText('Stars of class K — Orange dwarfs')).toBeTruthy();
    const [filters, scope, enabled] = lastRequest();
    expect(filters.spectralClass).toBe('K');
    expect(scope.target).toBeUndefined();
    expect(enabled).toBe(true);
    // The same row again clears the pick.
    await user.click(screen.getByRole('radio', { name: /^K/ }));
    expect(lastRequest()[2]).toBe(false);
  });

  /** Features lists emission and variable stars, then the lines, most stars first, without zeros. */
  it('lists features and picks emission, variable and a line', async () => {
    const user = userEvent.setup();
    render(<AstronomyManager />);
    await user.click(await screen.findByRole('tab', { name: 'Features' }));
    const names = screen.getAllByRole('radio').map((radio) => (radio as HTMLInputElement).value);
    expect(names.slice(0, 3)).toEqual(['variable', 'line:Ca H&K', 'line:H-alpha']);
    expect(screen.queryByRole('radio', { name: /Mg b/ })).toBeNull();
    expect(screen.queryByRole('radio', { name: /Emission-line/ })).toBeNull();
    await user.click(screen.getByRole('radio', { name: /Variable stars/ }));
    expect(lastRequest()[0].variable).toBe(true);
    await user.click(screen.getByRole('radio', { name: /H-alpha/ }));
    expect(lastRequest()[0]).toMatchObject({ line: 'H-alpha', variable: false });
    expect(lastRequest()[1].target).toBeUndefined();
  });

  /** Each tab keeps its own pick, and the Targets tab lists the open target's stars. */
  it('keeps each tab\'s pick when switching tabs', async () => {
    const user = userEvent.setup();
    render(<AstronomyManager />);
    await user.click(await screen.findByRole('tab', { name: 'Classification' }));
    await user.click(screen.getByRole('radio', { name: /^K/ }));
    await user.click(screen.getByRole('tab', { name: 'Targets' }));
    expect(screen.getByText('Stars in M 27')).toBeTruthy();
    await user.click(screen.getByRole('tab', { name: 'Classification' }));
    await waitFor(() => expect(screen.getByText('Stars of class K — Orange dwarfs')).toBeTruthy());
  });
});
