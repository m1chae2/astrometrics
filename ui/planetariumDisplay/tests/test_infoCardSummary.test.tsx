/**
 * @fileoverview Tests of what the Planetarium's information card leads with: when the object is up, the
 * library's pictures, data and suggestion, and the closed "Details" part, with `callBackend` mocked.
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
import { exposureText, lastImagedText, picturesText, upText } from '../utils/cardFacts';
import type { PlanetariumSource } from '../../common/types/planetariumTypes';

const target = { id: 'M 31', name: 'M 31', type: 'target', ra: 10.68, dec: 41.27 } as unknown as PlanetariumSource;

/**
 * Makes one kept frame.
 * @param filter The short filter name.
 * @param exposureS The exposure in seconds.
 * @param date When it was taken.
 * @returns The frame.
 */
const frame = (filter: string, exposureS: number, date = '2026-10-03 22:00:00') => ({ filter, exposureS, date });

/**
 * Makes a suggestion answer.
 * @param confidence How much it rests on measurements.
 * @returns The observations list the backend gives.
 */
const suggested = (confidence: string) => [{
  status: 'suggested',
  suggestion: { confidence, exposure_s: 7200, noise_reduction_per_hour: 0.0566, reason: 'Long words.' },
}];

/**
 * Sets what the fake backend answers.
 * @param options The frames, the data flags and the suggestions. `failFrames` makes the frame read fail.
 */
function setBackend(
  options: { frames?: unknown[]; data?: object; suggestions?: unknown[]; failFrames?: boolean } = {},
): void {
  callBackendMock.mockImplementation(async (method: string) => {
    if (method === 'target:get_files') {
      if (options.failFrames) throw new Error('offline');
      return { files: options.frames ?? [] };
    }
    if (method === 'plan:list_observations') return options.suggestions ?? [];
    if (method === 'astronomy:target_data_availability') return { 'M 31': options.data ?? {} };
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

/**
 * Waits for the library's lines and gives their text, one entry per line.
 * @returns The lines.
 */
async function summaryLines(): Promise<string[]> {
  const block = await screen.findByTestId('planetarium-info-card-lines');
  return Array.from(block.querySelectorAll('p'), (line) => line.textContent ?? '');
}

beforeEach(() => callBackendMock.mockReset());

describe('a library target', () => {
  /** Pictures per filter with the month, the data it has and the suggestion, in that order. */
  it('shows pictures per filter, its data and the suggestion', async () => {
    setBackend({
      frames: [frame('L', 1500, '2026-09-01 21:00:00'), frame('Ha', 4200)],
      data: { hasPhotometry: true, hasSpectra: true },
      suggestions: suggested('partly_measured'),
    });
    renderCard();
    expect(await summaryLines()).toEqual([
      'L 25 min, Ha 1 h 10 min · Oct 2026',
      'Photometry · Spectrum',
      'One more hour removes about 6% of the noise.',
    ]);
  });

  /** With no pictures and no data there is one line and no empty rows. */
  it('says there are no pictures yet', async () => {
    setBackend();
    renderCard();
    expect(await summaryLines()).toEqual(['No pictures yet']);
  });

  /** A best-case estimate is not shown. */
  it('hides a suggestion that is only an estimate', async () => {
    setBackend({ frames: [frame('L', 60)], suggestions: suggested('estimate') });
    renderCard();
    expect(await summaryLines()).toEqual(['L 1 min · Oct 2026']);
  });

  /** A failed read leaves its line out, with no error box. */
  it('leaves the pictures line out when the frames cannot be read', async () => {
    setBackend({ failFrames: true, data: { hasPhotometry: true } });
    renderCard();
    expect(await summaryLines()).toEqual(['Photometry']);
    expect(screen.queryByRole('alert')).toBeNull();
  });

  /** More than three filters show as a total, with each filter in Details. */
  it('totals many filters and lists them in Details', async () => {
    setBackend({ frames: [frame('L', 3600), frame('R', 600), frame('G', 600), frame('B', 600)] });
    const user = renderCard();
    expect(await summaryLines()).toEqual(['4 filters, 1 h 30 min · Oct 2026']);
    await user.click(screen.getByRole('button', { name: 'Details' }));
    expect(screen.getByText('R').closest('tr')?.textContent).toBe('R10 min');
  });
});

describe('a star outside the library', () => {
  const star = {
    id: 'HD 1', name: 'HD 1', type: 'star', ra: 1, dec: 2, magnitude: 5.2, hasCatalogMagnitude: true, spectralType: 'G2V',
  } as unknown as PlanetariumSource;

  /** It shows its magnitude and type, and reads nothing from the library. */
  it('shows magnitude and type only', async () => {
    setBackend();
    renderCard(star, false);
    expect(await summaryLines()).toEqual(['Magnitude 5.20 · Type G2V']);
    expect(callBackendMock.mock.calls.map((call) => call[0])).not.toContain('target:get_files');
  });

  /** A star with its own spectrum says so, with the type measured from it. */
  it('shows the measured type of a star with a spectrum', async () => {
    setBackend();
    renderCard({ ...star, hasSpectra: true, measuredSpectralType: 'Be' } as PlanetariumSource, false);
    expect(await summaryLines()).toEqual(['Spectrum · type Be']);
  });
});

describe('Details', () => {
  /** Closed at first, opened and closed again with the keyboard. */
  it('starts closed and works with the keyboard', async () => {
    setBackend();
    const user = renderCard();
    const button = screen.getByRole('button', { name: 'Details' });
    expect(button.getAttribute('aria-expanded')).toBe('false');
    expect(screen.queryByText('RA/Dec (Sexa)')).toBeNull();
    button.focus();
    await user.keyboard('{Enter}');
    expect(button.getAttribute('aria-expanded')).toBe('true');
    expect(screen.getByText('RA/Dec (Sexa)')).toBeTruthy();
    await user.keyboard(' ');
    expect(button.getAttribute('aria-expanded')).toBe('false');
    await waitFor(() => expect(screen.queryByText('RA/Dec (Sexa)')).toBeNull());
  });
});

describe('the words', () => {
  /** Exposure times read as minutes and hours, and the month comes from the newest frame. */
  it('writes exposure times and months', () => {
    expect(exposureText(45)).toBe('45 s');
    expect(exposureText(7200)).toBe('2 h');
    expect(lastImagedText([frame('L', 1, '')])).toBeNull();
    expect(picturesText([frame('None', 3600, '2024-01-31 19:00:00')])).toBe('1 h · Jan 2024');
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
    ['says the altitude limit phrase', { observableFrom: null, observableUntil: null, altitudeLimits: { min: 30, max: 90 },
      clearOfHorizon: true, altitude: 10, setTime: 'Circumpolar' }, 'Too low all night'],
    ['falls back to the set words', { setTime: 'Circumpolar' }, 'Up all night'],
  ])('%s', async (_, fields, expected) => {
    setBackend();
    renderCard({ ...target, ...fields });
    expect(await screen.findByText(expected)).toBeTruthy();
  });
});
