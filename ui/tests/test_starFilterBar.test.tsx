/**
 * @fileoverview Tests of the star filter chip row shared by the Planetarium and the Astronomy Manager:
 * each chip is a toggle with a count, the class chips are a single choice, there is no Lines chip,
 * and a pressed chip is cleared by clicking it again.
 */

import React, { useState } from 'react';
import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { StarFilterBar } from '../common/components/StarFilterBar';
import { NO_STAR_FILTERS, isStarFilterOn, type StarFilters } from '../common/types/starFilterTypes';
import type { PlanetariumCounts } from '../common/types/planetariumTypes';

const counts: PlanetariumCounts = {
  measured: 12, detected_stars: 14500, variable: 3, emission: 2, galaxies: 19,
  classes: { O: 0, B: 1, A: 2, F: 3, G: 4, K: 5, M: 6 },
  lines: { 'H-alpha': 7 },
};

/** Holds the chips in state, like a screen does, and reports every change. */
function Harness({ onChange }: { onChange: (filters: StarFilters) => void }) {
  const [filters, setFilters] = useState<StarFilters>(NO_STAR_FILTERS);
  return (
    <StarFilterBar
      filters={filters}
      onChange={(next) => { setFilters(next); onChange(next); }}
      counts={counts}
      scopeLabel={undefined}
      isLoading={false}
    >
      <span>right end</span>
    </StarFilterBar>
  );
}

/** Finds a chip by its data-chip name. */
const chip = (name: string) => document.querySelector(`[data-chip="${name}"]`) as HTMLElement;

describe('StarFilterBar', () => {
  /** Every chip shows its word and count; the classes follow the toggles. */
  it('shows each chip with its count and the right-end controls', () => {
    render(<Harness onChange={vi.fn()} />);
    const bar = screen.getByTestId('star-filter-bar');
    expect(bar.textContent).toContain('Stars14,500');
    expect(bar.textContent).toContain('Galaxies19');
    expect(Array.from(bar.querySelectorAll('[data-chip^="class-"]')).map((c) => c.textContent))
      .toEqual(['O0', 'B1', 'A2', 'F3', 'G4', 'K5', 'M6', 'C0', 'WR0']);
    expect(screen.getByText('right end')).toBeTruthy();
  });

  /** The toggles press and release, are keyboard accessible, and combine. */
  it('toggles Stars, Variable and Emission independently', async () => {
    const onChange = vi.fn();
    const user = userEvent.setup();
    render(<Harness onChange={onChange} />);
    await user.click(chip('measured'));
    chip('variable').focus();
    await user.keyboard('{Enter}');
    expect(chip('measured').getAttribute('aria-pressed')).toBe('true');
    expect(chip('variable').getAttribute('aria-pressed')).toBe('true');
    expect(chip('emission').getAttribute('aria-pressed')).toBe('false');
    expect(onChange).toHaveBeenLastCalledWith({ ...NO_STAR_FILTERS, measured: true, variable: true });
    await user.click(chip('measured'));
    expect(chip('measured').getAttribute('aria-pressed')).toBe('false');
  });

  /** One class at a time; the same chip again clears it. */
  it('keeps a single class and clears it on a second click', async () => {
    const user = userEvent.setup();
    render(<Harness onChange={vi.fn()} />);
    await user.click(chip('class-K'));
    await user.click(chip('class-G'));
    expect(chip('class-K').getAttribute('aria-pressed')).toBe('false');
    expect(chip('class-G').getAttribute('aria-pressed')).toBe('true');
    await user.click(chip('class-G'));
    expect(chip('class-G').getAttribute('aria-pressed')).toBe('false');
  });

  /** The bar has no Lines chip: lines are listed in the Astronomy Manager's Features found panel. */
  it('has no Lines chip', () => {
    render(<Harness onChange={vi.fn()} />);
    expect(screen.queryByRole('button', { name: /Lines/ })).toBeNull();
  });

  /** The C and WR chips follow the single-class rule; WR filters the library's W class. */
  it('has C and WR class chips, and WR means class W', async () => {
    const onChange = vi.fn();
    const user = userEvent.setup();
    render(<Harness onChange={onChange} />);
    expect(chip('class-W').textContent).toContain('WR');
    await user.click(chip('class-C'));
    await user.click(chip('class-W'));
    expect(onChange).toHaveBeenLastCalledWith({ ...NO_STAR_FILTERS, spectralClass: 'W' });
    expect(chip('class-C').getAttribute('aria-pressed')).toBe('false');
    expect(screen.queryByRole('button', { name: 'Clear filters' })).toBeNull();
  });
});

describe('isStarFilterOn', () => {
  /** Galaxies filters targets, so it alone does not filter stars. */
  it('ignores the Galaxies chip', () => {
    expect(isStarFilterOn({ ...NO_STAR_FILTERS, galaxies: true })).toBe(false);
    expect(isStarFilterOn({ ...NO_STAR_FILTERS, line: 'Mg b' })).toBe(true);
  });
});
