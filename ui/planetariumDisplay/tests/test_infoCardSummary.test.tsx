/**
 * @fileoverview Tests of what the Planetarium's information card leads with: when the object is up, the
 * library's pictures, a star's chips and drawings, and the closed "Details" part, with `callBackend` mocked.
 */

import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ToastContext } from '../../common/hooks/useToast';

const callBackendMock = vi.fn();
vi.mock('../../common/services/backendApi', () => ({
  callBackend: (...args: unknown[]) => callBackendMock(...args),
}));

import { PlanetariumInfoCard } from '../components/PlanetariumInfoCard';
import { exposureText, pictureRows, upText } from '../utils/cardFacts';
import { nightSlots } from '../utils/starCardFacts';
import { observeHandoffs } from '../../common/utils/displayHandoffStore';
import type { PlanetariumSource } from '../../common/types/planetariumTypes';

const target = { id: 'M 31', name: 'M 31', type: 'target', ra: 10.68, dec: 41.27 } as unknown as PlanetariumSource;

/**
 * Makes one kept frame.
 * @param filter The short filter name.
 * @param exposureS The exposure in seconds.
 * @returns The frame.
 */
const frame = (filter: string, exposureS: number) => ({ filter, exposure_s: exposureS });

/**
 * Sets what the fake backend answers.
 * @param options The frames. `failFrames` makes their read fail.
 */
function setBackend(
  options: { frames?: unknown[]; failFrames?: boolean; star?: unknown } = {},
): void {
  callBackendMock.mockImplementation(async (method: string) => {
    if (method === 'target:get_files') {
      if (options.failFrames) throw new Error('offline');
      return { files: options.frames ?? [] };
    }
    if (method === 'plan:list_observations') return [];
    if (method === 'astronomy:get') return options.star ?? null;
    return null;
  });
}

/**
 * Renders the card.
 * @param card The object shown.
 * @param isLibraryTarget Whether the library holds it as a target.
 * @returns The user-event handle.
 */
function renderCard(card: PlanetariumSource = target, isLibraryTarget = true) {
  const client = new QueryClient();
  render(
    <QueryClientProvider client={client}>
      <ToastContext.Provider value={{ show: vi.fn() }}>
        <PlanetariumInfoCard source={card} observerLocation={null} onClose={vi.fn()} isLibraryTarget={isLibraryTarget} />
      </ToastContext.Provider>
    </QueryClientProvider>,
  );
  return userEvent.setup();
}

beforeEach(() => callBackendMock.mockReset());

/**
 * Waits for the images table and gives its text, one entry per row.
 * @returns The rows, the heading first.
 */
async function imageRows(): Promise<string[]> {
  const table = await screen.findByRole('table', { name: 'Images of M 31' });
  return Array.from(table.querySelectorAll('tr'), (row) => (
    Array.from(row.children, (cell) => cell.textContent).join(' | ')
  ));
}

describe('a library target', () => {
  /** The id is the title with the common name under it; a target with no common name shows its id once. */
  it('is titled by its id, with the common name under it', () => {
    setBackend();
    renderCard({ ...target, name: 'Andromeda Galaxy' } as PlanetariumSource);
    expect(screen.getByRole('heading', { name: 'M 31' })).toBeTruthy();
    expect(screen.getByText('Andromeda Galaxy')).toBeTruthy();
  });

  /** The jump to its frames is for a target of the library only. */
  it('opens the target in Image Processing', async () => {
    setBackend();
    const user = renderCard({ ...target, name: 'Andromeda Galaxy' } as PlanetariumSource);
    const post = vi.fn();
    const stop = observeHandoffs('targetSelected', post);
    await user.click(screen.getByRole('button', { name: 'Image Processing' }));
    stop();
    await waitFor(() => expect(post).toHaveBeenCalledWith(expect.objectContaining({
      display: 'Image Processing', payload: { targetId: 'M 31' },
    })));
  });

  it('shows the id once without a common name', () => {
    setBackend();
    renderCard();
    expect(screen.getAllByText('M 31')).toHaveLength(1);
  });

  /** One row for each filter and exposure time, and no other words. */
  it('lists its images by filter and exposure', async () => {
    setBackend({ frames: [frame('L', 60), frame('SPEC', 10), frame('L', 300), frame('L', 60), frame('None', 30)] });
    renderCard();
    expect(await imageRows()).toEqual([
      'Filter | Count | Exposure | Total',
      'L | 1 | 300 s | 5 min',
      'L | 2 | 60 s | 2 min',
      'SPEC | 1 | 10 s | 10 s',
      'No filter | 1 | 30 s | 30 s',
    ]);
    expect(callBackendMock.mock.calls.map((call) => call[1])).not.toContainEqual(expect.objectContaining({ status: ['suggested'] }));
  });

  /** With no pictures, or when they cannot be read, there is no empty table and no error box. */
  it.each([['no images', {}], ['a failed read', { failFrames: true }]])('shows no table with %s', async (_, options) => {
    setBackend(options);
    renderCard();
    await waitFor(() => expect(screen.queryByLabelText('Reading your library')).toBeNull());
    expect(screen.queryByRole('table')).toBeNull();
    expect(screen.queryByRole('alert')).toBeNull();
  });
});

/**
 * Gives the text of each row of the star's facts table.
 * @returns The rows.
 */
async function starRows(): Promise<string[]> {
  const table = await screen.findByRole('table', { name: /^About / });
  return Array.from(table.querySelectorAll('tr'), (row) => (
    Array.from(row.children, (cell) => cell.textContent).join(' | ')
  ));
}

const star = {
  id: 'HD 1', name: 'HD 1', type: 'star', ra: 1, dec: 2, magnitude: 5.2, has_catalog_magnitude: true, spectral_type: 'G2V',
} as unknown as PlanetariumSource;

describe('a star outside the library', () => {
  /** It shows its magnitude, its catalog type as a chip, and no drawing. */
  it('shows magnitude and type only', async () => {
    setBackend();
    renderCard(star, false);
    expect(await starRows()).toEqual(['Magnitude | 5.20']);
    expect(screen.getByText('Catalog: G2V')).toBeTruthy();
    expect(screen.queryByRole('img')).toBeNull();
    expect(screen.queryByRole('button', { name: 'Astronomy Manager' })).toBeNull();
    expect(callBackendMock.mock.calls.map((call) => call[0])).not.toContain('target:get_files');
  });

  /** No chip for a type nobody knows. */
  it('has no "unknown type" chip', async () => {
    setBackend();
    renderCard({ ...star, spectral_type: undefined } as PlanetariumSource, false);
    await starRows();
    expect(screen.queryByText('Type: unknown')).toBeNull();
  });
});

describe('a library star', () => {
  const at = (day: number, hour: number) => `2026-01-${String(day).padStart(2, '0')}T${String(hour).padStart(2, '0')}:00:00Z`;
  const record = {
    id: 'HD 1', spectral_type: 'M5', has_catalog_magnitude: true, magnitude: 11.9, has_spectra: true, has_photometry: true,
    vsx_variability_type: 'SR', vsx_bright_magnitude: 11.73, vsx_faint_magnitude: 12.06, vsx_period_days: 56.2,
    plot_data: { wavelengths: [3900, 4861, 5500, 6563, 7200], intensities: [1, 0.5, 1.2, 2, 0.9] },
    spectroscopy: {
      features: [
        { name: 'Hydrogen Balmer series (H-beta)', verdict: 'detected', line_type: 'absorption', measured_wavelength: 4861 },
        { name: 'Sodium D doublet', verdict: 'not_seen', line_type: 'absorption', rest_wavelength: 5893 },
        { name: 'Titanium oxide band (7054)', verdict: 'possible', line_type: 'band', rest_wavelength: 8000 },
      ],
    },
    photometry: {
      timestamps: [at(10, 2), at(10, 3), at(10, 4), at(23, 2)],
      magnitudes: [11.8, 11.9, 9, 12],
      is_saturated: [false, false, true, false],
    },
  };
  const listed = { ...star, has_spectra: true, has_photometry: true } as PlanetariumSource;

  /** Chips, both drawings with only the lines inside the measured range, and the variable star's numbers. */
  it('shows its chips, drawings, magnitude range and period', async () => {
    setBackend({ star: record });
    renderCard(listed, false);
    expect(await screen.findByRole('img', { name: 'Spectrum' })).toBeTruthy();
    expect(screen.getByText('Variable')).toBeTruthy();
    expect(await starRows()).toEqual(['Magnitude | 11.73 to 12.06', 'Period | 56 days']);
    const spectrum = screen.getByRole('img', { name: 'Spectrum' });
    expect(Array.from(spectrum.querySelectorAll('line'))).toHaveLength(1);
    expect(spectrum.textContent).toContain('Hβ');
    const brightness = screen.getByRole('img', { name: 'Brightness' });
    // The saturated point is left out, and each night has its date.
    expect(brightness.querySelectorAll('circle')).toHaveLength(3);
    expect(Array.from(brightness.querySelectorAll('text'), (text) => text.textContent)).toHaveLength(2);
  });

  /** Each drawing and the button open the star. */
  it('opens the Astronomy Manager from a drawing', async () => {
    setBackend({ star: record });
    const user = renderCard(listed, false);
    const post = vi.fn();
    const stop = observeHandoffs('astronomySelectStar', post);
    await user.click(await screen.findByRole('button', { name: 'Spectrum, open in Astronomy Manager' }));
    await waitFor(() => expect(post).toHaveBeenCalled());
    stop();
    expect(screen.getByRole('button', { name: 'Astronomy Manager' })).toBeTruthy();
  });
});

describe('the nights of the brightness drawing', () => {
  const night = (label: string, hours: number[]) => ({ label, points: hours.map((hour) => ({ at: hour * 3600000, value: 1 })) });

  /** One time scale for every night, a fixed gap, and only the dates that fit. */
  it('gives a long night more room than a short one', () => {
    const [short, long] = nightSlots([night('Jan 10', [0, 0.5]), night('May 23', [100, 103])], 288, 10, 5.4);
    expect(long.width).toBeGreaterThan(4 * short.width);
    expect(long.left).toBeCloseTo(short.width + 10);
    expect(long.left + long.width).toBeCloseTo(288);
    const many = nightSlots(Array.from({ length: 40 }, (_, index) => night('Jan 10', [index * 24, index * 24 + 1])), 288, 10, 5.4);
    expect(many.filter((slot) => slot.label).length).toBeLessThan(9);
    expect(many.every((slot) => slot.width > 0 && slot.left + slot.width <= 288.01)).toBe(true);
  });
});

describe('Details', () => {
  /** Closed at first, opened and closed again with the keyboard. */
  it('starts closed and works with the keyboard', async () => {
    setBackend();
    const user = renderCard();
    const button = screen.getByRole('button', { name: 'Details' });
    expect(button.getAttribute('aria-expanded')).toBe('false');
    expect(screen.queryByText('Azimuth')).toBeNull();
    button.focus();
    await user.keyboard('{Enter}');
    expect(button.getAttribute('aria-expanded')).toBe('true');
    expect(screen.getByText('Azimuth')).toBeTruthy();
    await user.keyboard(' ');
    expect(button.getAttribute('aria-expanded')).toBe('false');
    await waitFor(() => expect(screen.queryByText('Azimuth')).toBeNull());
  });
});

describe('the words', () => {
  /** Exposure times read as minutes and hours, and a frame that does not say its exposure still counts. */
  it('writes exposure times', () => {
    expect(exposureText(45)).toBe('45 s');
    expect(exposureText(7200)).toBe('2 h');
    expect(pictureRows([{ filter: 'L' }])).toEqual([{ filter: 'L', exposureS: 0, count: 1 }]);
  });

  /** An object that is up says when it sets; one that is down says when it rises. */
  it('writes when an object is up', () => {
    const now = new Date('2026-12-24T03:00:00Z');
    expect(upText(true, 'Circumpolar', 'Circumpolar', now)).toBe('Up all night');
    expect(upText(false, 'Never Rises', 'Never Rises', now)).toBe('Never rises here');
    expect(upText(true, '10:00:00', '05:00:00', now)).toMatch(/^Sets \d{1,2}:00\s[AP]M$/);
    expect(upText(false, '10:00:00', '05:00:00', now)).toMatch(/^Rises \d{1,2}:00\s[AP]M$/);
    expect(upText(true, undefined, undefined, now)).toBeNull();
  });
});

describe('when the object is within the altitude limits', () => {
  /** The library's times are written in place of rise and set; an older backend keeps those. */
  it.each([
    ['says when in the night', { observableKind: 'not_tonight' as const, setTime: 'Circumpolar' }, 'Not tonight'],
    ['falls back to the set words', { setTime: 'Circumpolar' }, 'Up all night'],
  ])('%s', async (_, fields, expected) => {
    setBackend();
    renderCard({ ...target, ...fields });
    expect(await screen.findByText(expected)).toBeTruthy();
  });
});
