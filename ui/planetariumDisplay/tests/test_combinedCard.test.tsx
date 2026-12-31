/**
 * @fileoverview Tests of the combined Planetarium card: one card, one close button, the object's rows
 * first and the session alignment as a section below, with no repeated rows. Also the single-content
 * cards and two cards for different objects sharing one side column.
 */

import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

vi.mock('../../common/services/backendApi', () => ({ callBackend: vi.fn().mockResolvedValue(null) }));

import { PlanetariumInfoCard } from '../components/PlanetariumInfoCard';
import { AlignmentPointCard } from '../components/AlignmentPointCard';
import { findAlignmentForSource, isSameTarget } from '../utils/alignmentMatch';
import { ToastContext } from '../../common/hooks/useToast';
import type { PlacedAlignment } from '../../common/types/planetariumTypes';

const session = {
  id: 'sess-m31', target_name: 'M 31', mean_ra_deg: 10.7, mean_dec_deg: 41.3, frame_count: 1103,
  initial_error_arcsec: 40, rms_ra_arcsec: 1, rms_dec_arcsec: 1, rms_total_arcsec: 1.4,
  drift_ra_arcsec_per_min: 0, drift_dec_arcsec_per_min: 0.2, elapsed_s: 3600,
  time_series: [
    { elapsed_s: 0, delta_ra_arcsec: 0.5, delta_dec_arcsec: 0.2 },
    { elapsed_s: 60, delta_ra_arcsec: -0.5, delta_dec_arcsec: -0.2 },
  ],
} as unknown as PlacedAlignment;

const object = {
  id: 'M 31', name: 'M 31', ra: 10.7, dec: 41.3, altitude: 50, azimuth: 120, type: 'target',
  has_spectra: false, has_photometry: false,
};

/** The word "Frames" means pictures, so the card must not use it for tracking readings. */
const PICTURE_WORD = /frames/i;

/** Renders with a query client, as the cards use one. */
function wrap(ui: React.ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <ToastContext.Provider value={{ show: vi.fn() }}>{ui}</ToastContext.Provider>
    </QueryClientProvider>,
  );
}

describe('combined card for the same target', () => {
  /** One card, one close button, both sections. */
  it('shows the object and the alignment in one card with one close button', async () => {
    const onClose = vi.fn();
    wrap(<PlanetariumInfoCard source={object as any} observerLocation={null} onClose={onClose} alignment={{ session }} />);
    const card = screen.getByRole('dialog');
    expect(screen.getAllByRole('dialog')).toHaveLength(1);
    expect(within(card).getAllByRole('button', { name: 'Close panel' })).toHaveLength(1);
    expect(within(card).getByText('Alignment')).toBeTruthy();
    expect(within(card).getByText('ALIGNED')).toBeTruthy();
    expect(within(card).getByText('Tracking error (RMS)')).toBeTruthy();
    await userEvent.setup().click(within(card).getByRole('button', { name: 'Close panel' }));
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  /** The position rows come from the object only. */
  it('does not repeat the position rows', async () => {
    wrap(<PlanetariumInfoCard source={object as any} observerLocation={null} onClose={vi.fn()} alignment={{ session }} />);
    await userEvent.setup().click(screen.getByRole('button', { name: 'Details' }));
    expect(screen.getAllByText('Altitude')).toHaveLength(1);
    expect(screen.queryByText('Altitude / Azimuth')).toBeNull();
    expect(screen.queryByText('Target Coordinates')).toBeNull();
    expect(screen.getByText('Meridian Side')).toBeTruthy();
  });
});

describe('single-content cards', () => {
  /** An object with no alignment shows no section. */
  it('shows only the object when there is no alignment', () => {
    wrap(<PlanetariumInfoCard source={object as any} observerLocation={null} onClose={vi.fn()} />);
    expect(screen.queryByText('Alignment')).toBeNull();
    expect(screen.getByRole('button', { name: 'Details' })).toBeTruthy();
  });

  /** An alignment point alone shows its own header and position rows. */
  it('shows only the alignment when no object matches', () => {
    const source = { ...object, id: 'sess-m31', name: 'Sync: M 31', type: 'alignment', alignmentSession: session };
    wrap(<AlignmentPointCard source={source as any} observerLocation={null} onClose={vi.fn()} />);
    expect(screen.getByText('1103 tracking readings')).toBeTruthy();
    expect(screen.getByText('Altitude / Azimuth')).toBeTruthy();
    expect(screen.queryByText('Alignment')).toBeNull();
  });
});

describe('the tracking numbers', () => {
  /** The time, the error and the readings are named plainly, with DEC in capitals. */
  it('keeps the numbers in the card', () => {
    wrap(<PlanetariumInfoCard source={object as any} observerLocation={null} onClose={vi.fn()} alignment={{ session }} />);
    const card = screen.getByRole('dialog');
    expect(within(card).getByText('Time tracked').nextElementSibling?.textContent).toBe('1h 0m');
    expect(within(card).getByText('Tracking readings').nextElementSibling?.textContent).toBe('1103');
    expect(within(card).getByText('DEC drift').nextElementSibling?.textContent).toContain('+0.20');
    expect(within(card).queryByText('RA drift')).toBeNull();
    expect(within(card).getByText('\u0394RA / \u0394DEC RMS')).toBeTruthy();
    expect(card.textContent).not.toMatch(PICTURE_WORD);
    expect(card.textContent).not.toContain('Dec ');
  });

  /** A plate solve that failed is named as a problem. */
  it('counts the failed plate solves', () => {
    const failed = { ...session, attempts: [{ status: 'failed' }, { status: 'aligned' }] } as unknown as PlacedAlignment;
    wrap(<PlanetariumInfoCard source={object as any} observerLocation={null} onClose={vi.fn()} alignment={{ session: failed }} />);
    expect(screen.getByText('Failed plate solves').nextElementSibling?.textContent).toBe('1');
  });
});

describe('two cards for different objects', () => {
  /** Both cards sit in one column, neither positioned on its own. */
  it('renders both in the same column without their own positioning class', () => {
    const other = { ...object, id: 'M 81', name: 'M 81' };
    const alignmentSource = { ...object, id: 'sess-m31', name: 'Sync: M 31', type: 'alignment', alignmentSession: session };
    wrap(
      <div className="planetarium-side-stack" data-testid="stack">
        <PlanetariumInfoCard source={other as any} observerLocation={null} onClose={vi.fn()} />
        <AlignmentPointCard source={alignmentSource as any} observerLocation={null} onClose={vi.fn()} />
      </div>,
    );
    const stack = screen.getByTestId('stack');
    expect(within(stack).getAllByRole('dialog')).toHaveLength(2);
    expect(stack.querySelector('.planetarium-info-card--top-right')).toBeNull();
  });
});

describe('same-target rule', () => {
  /** Names match after spaces, case and the Sync prefix are ignored. */
  it('matches names loosely and ignores empty names', () => {
    expect(isSameTarget('M 31', 'm31')).toBe(true);
    expect(isSameTarget('Sync: M 31', 'M31')).toBe(true);
    expect(isSameTarget('M 31', 'M 81')).toBe(false);
    expect(isSameTarget('', '')).toBe(false);
    expect(findAlignmentForSource([session], object as any)).toBe(session);
    expect(findAlignmentForSource([], object as any)).toBeNull();
  });
});
