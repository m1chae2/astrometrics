/**
 * @file test_starFilters.test.tsx
 * @description Checks how the Astronomy Manager finds a star: the filter chips and the Lines menu across the
 * top, and the target list that slides to the picked target's stars. What the list, the title and the plots
 * show stays in step.
 */

import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

const filteredQuery = vi.hoisted(() => vi.fn());
vi.mock('../../common/queries/useFilteredStarsQuery', () => ({ useFilteredStarsQuery: filteredQuery }));
vi.mock('../../common/queries/usePlanetariumCountsQuery', () => ({
  usePlanetariumCountsQuery: () => ({
    data: {
      measured: 2, detected_stars: 2, variable: 4, emission: 1, galaxies: 3,
      classes: { O: 0, B: 3, K: 67, C: 0 },
      lines: { 'H-alpha': 7, 'Ca H&K': 12, 'Mg b': 0 },
    },
    isLoading: false,
  }),
}));
const noTargetFilter = { items: [], targets: [], filterPanel: undefined, cameraIndex: undefined };
vi.mock('../../common/hooks/useTargetListLogic', () => ({ useTargetListLogic: () => noTargetFilter }));
vi.mock('../../common/starBrowser/useTargetBrowserItems', () => ({
  useTargetBrowserItems: () => ({
    items: [
      { id: 'M 27', value: 'M 27', label: 'M 27' },
      { id: 'M 31', value: 'M 31', label: 'M 31' },
    ],
    filterText: '', setFilterText: () => undefined, isLoading: false, isError: false, retry: () => undefined,
  }),
}));
const ownStars = [{ id: 'own-star', name: 'Own Star', has_spectra: true }];
vi.mock('../../common/queries/useAstronomyListQuery', () => ({
  useAstronomyListQuery: () => ({ data: ownStars, isLoading: false, isError: false, error: null, refetch: () => undefined }),
}));
vi.mock('../../common/queries/useAstronomyCountQuery', () => ({ useAstronomyCountQuery: () => ({ data: 1 }) }));
vi.mock('../hooks/useSpectrumData', () => ({
  useSpectrumData: () => ({ astronomyData: null, loading: false, error: null, replaceAstronomyData: () => undefined }),
}));

import { AstronomyManager } from '../AstronomyManager';

const rows = [
  { id: 'Gamma Cas', name: 'Gamma Cas', ra: 14, dec: 60, magnitude: 2.4, spectral_type: 'B', has_spectra: true, has_photometry: false, class_probability: 0.8 },
];

/** Reads the filters and scope of the latest star list request. */
const lastRequest = () => filteredQuery.mock.calls.slice(-1)[0];
const level = () => screen.getByTestId('star-browser-track').getAttribute('data-level');
const chip = (name: RegExp) => within(screen.getByTestId('star-filter-bar')).getByRole('button', { name });

describe('Astronomy Manager star browser', () => {
  beforeEach(() => {
    localStorage.clear();
    filteredQuery.mockReset();
    filteredQuery.mockReturnValue({ data: { stars: rows, total: 1 }, isLoading: false, isError: false, refetch: vi.fn() });
  });

  /** The chips replace the tabs; this screen has no Galaxies chip. */
  it('has the filter chips and no tabs', async () => {
    render(<AstronomyManager />);
    expect(screen.getByTestId('star-filter-bar')).toBeTruthy();
    expect(screen.queryByRole('tab', { name: 'Classification' })).toBeNull();
    expect(screen.queryByRole('button', { name: /Galaxies/ })).toBeNull();
    expect(level()).toBe('list');
  });

  /** A picked target slides to its stars. */
  it('slides to the picked target\'s stars', async () => {
    const user = userEvent.setup();
    render(<AstronomyManager />);
    await user.click(screen.getByRole('radio', { name: /M 31/ }));
    expect(level()).toBe('stars');
    await user.click(screen.getByRole('button', { name: 'Back to Targets' }));
    expect(level()).toBe('list');
  });

  /** A class chip lists the library's stars of that class, with how likely each is. */
  it('lists a class library-wide', async () => {
    const user = userEvent.setup();
    render(<AstronomyManager />);
    await user.click(chip(/^K/));
    expect((await screen.findAllByText('Gamma Cas')).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/B · 80% likely/).length).toBeGreaterThan(0);
    const [filters, scope, enabled] = lastRequest();
    expect(filters.spectralClass).toBe('K');
    expect(scope).toMatchObject({ target: undefined, limit: 100, offset: 0 });
    expect(enabled).toBe(true);
  });

  /** The Lines menu lists the lines found, most stars first. */
  it('picks a line from the menu', async () => {
    const user = userEvent.setup();
    render(<AstronomyManager />);
    await user.click(screen.getByRole('button', { name: /^Lines/ }));
    const menu = within(screen.getByRole('group', { name: 'Lines' }));
    expect(menu.getAllByRole('button').map((entry) => entry.textContent)).toEqual(['All lines', 'Ca H&K · 12', 'H-alpha · 7']);
    await user.click(menu.getByRole('button', { name: 'H-alpha · 7' }));
    expect(lastRequest()[0].line).toBe('H-alpha');
  });
});
