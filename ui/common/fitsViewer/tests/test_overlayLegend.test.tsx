/**
 * @file test_overlayLegend.test.tsx
 * @description Tests for the overlay's color key: stars are counted by the color they are drawn in (a
 * spectrum wins over photometry), detections with no catalog star are left out, every kind is always listed, the object word follows the kinds present, and the key takes no clicks.
 */
import React from 'react';
import { describe, expect, it } from 'vitest';
import { render } from '@testing-library/react';
import type { AstrometryOverlayObject, AstrometryOverlayStar } from '../../services/astronomyService';
import { legendEntries, OverlayLegend } from '../OverlayLegend';

/** Builds an overlay star with the given flags. */
function star(id: string, flags: Partial<AstrometryOverlayStar> = {}): AstrometryOverlayStar {
  return { id, name: id, x: 1, y: 1, ...flags } as AstrometryOverlayStar;
}

/** Builds an overlay object of the given kind. */
function object(kind: string): AstrometryOverlayObject {
  return { name: kind, kind } as AstrometryOverlayObject;
}

describe('overlay legend', () => {
  /**
   * Counts each star once, by its drawn color, and leaves out unmatched detections.
   */
  it('counts stars by the color they are drawn in', () => {
    const stars = [
      star('a'), star('b'),
      star('c', { has_photometry: true }),
      star('d', { has_photometry: true, has_spectroscopy: true }),
      star('e', { match_kind: 'unmatched' }),
    ];
    expect(legendEntries(stars, [object('galaxy')])).toEqual([
      { kind: 'identified', label: 'Identified', count: 2 },
      { kind: 'photometry', label: 'Photometry', count: 1 },
      { kind: 'spectroscopy', label: 'Spectroscopy', count: 1 },
      { kind: 'object', label: 'Galaxies', count: 1 },
    ]);
  });

  /**
   * Lists every kind even at zero, and names nebulae when they are there.
   */
  it('always lists every kind and words the objects by kind', () => {
    expect(legendEntries([star('a')], [])).toEqual([
      { kind: 'identified', label: 'Identified', count: 1 },
      { kind: 'photometry', label: 'Photometry', count: 0 },
      { kind: 'spectroscopy', label: 'Spectroscopy', count: 0 },
      { kind: 'object', label: 'Galaxies', count: 0 },
    ]);
    expect(legendEntries([], [object('nebula')])[3].label).toBe('Nebulae');
    expect(legendEntries([], [object('nebula'), object('group')])[3].label).toBe('Galaxies & nebulae');
  });

  /**
   * Draws a non-interactive key with every entry.
   */
  it('draws every entry and is not interactive', () => {
    const { getByTestId } = render(<OverlayLegend stars={[star('a', { has_spectroscopy: true })]} objects={[]} />);
    const legend = getByTestId('overlay-legend');
    expect(legend.textContent).toBe('Identified 0Photometry 0Spectroscopy 1Galaxies 0');
    expect(legend.querySelector('button')).toBeNull();
    expect(legend.querySelector('.overlay-legend__dot--spectroscopy')).not.toBeNull();
  });

});
