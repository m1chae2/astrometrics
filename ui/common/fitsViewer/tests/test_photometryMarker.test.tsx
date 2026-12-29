/**
 * @fileoverview Tests for how the star overlay marks a named star that has photometry: its label group carries
 * the photometry class and an accessible name that says a click opens the light curve. A named star without photometry
 * that has a library record opens its star card and is not marked.
 */
import React from 'react';
import { cleanup, fireEvent, render } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { StarLabelLayer } from '../StarLabelLayer';
import type { AstrometryOverlayStar } from '../../services/astronomyService';

const withPhotometry = {
  id: 'd0', name: 'V* XY Peg', x: 10, y: 10, library_id: 'Gaia DR3 1', has_photometry: true, match_kind: 'matched',
} as AstrometryOverlayStar;
const withoutPhotometry = {
  id: 'd1', name: 'HD 214181', x: 20, y: 20, library_id: 'Gaia DR3 2', has_photometry: false, match_kind: 'matched',
} as AstrometryOverlayStar;

/** Draws the two stars, both labeled. */
function renderLayer(onStarClick = vi.fn()) {
  const view = render(
    <StarLabelLayer
      stars={[withPhotometry, withoutPhotometry]}
      labeledIds={new Set(['d0', 'd1'])}
      selectedStarId={null}
      hoveredStarId={null}
      onHoverChange={() => undefined}
      onStarClick={onStarClick}
      scaleX={1} scaleY={1} panX={0} panY={0} containerW={800}
    />
  );
  return { ...view, onStarClick };
}

describe('star overlay photometry marker', () => {
  afterEach(cleanup);

  it('marks only the star with photometry', () => {
    const { container } = renderLayer();
    const marked = container.querySelectorAll('.fits-renderer__star-group--photometry');
    expect(marked).toHaveLength(1);
    expect(marked[0].getAttribute('data-star-id')).toBe('d0');
  });

  it('says in the accessible name what a click opens', () => {
    const { container } = renderLayer();
    const titles = Array.from(container.querySelectorAll('g[data-star-id]')).map((node) => node.getAttribute('aria-label'));
    expect(titles).toEqual([
      'Open V* XY Peg and its light curve in the Astronomy Manager',
      'Open HD 214181 in the Astronomy Manager',
    ]);
  });

  it('opens either kind of star from the keyboard', () => {
    const { container, onStarClick } = renderLayer();
    container.querySelectorAll('g[data-star-id]').forEach((group) => fireEvent.keyDown(group, { key: 'Enter' }));
    expect(onStarClick).toHaveBeenCalledTimes(2);
  });
});
