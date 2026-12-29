/**
 * @fileoverview Tests of the counts beside the target filter's rows: the pure counting rule (each row
 * counts what the list would show if it were picked, the other filters applied) and the panel drawing the
 * number at the right of a compact row, with no second line.
 */
import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { render, screen, fireEvent, within } from '@testing-library/react';
import { TargetListFilterPanel } from '../common/radioList/TargetListFilterPanel';
import {
  CAMERA_ALL, CATALOG_ALL, CATALOG_MESSIER, CATALOG_NO_IMAGE, SORT_ALPHABETICAL, countTargetChoices,
} from '../common/hooks/targetListFiltering';

const targets = [
  { id: 'M 31', name: 'M 31', object_type: 'messier' as const, stacks: [{ stacked_image: '/a.fits' }] },
  { id: 'M 13', name: 'M 13', object_type: 'messier' as const, stacks: [{ stacked_image: '/b.fits' }] },
  { id: 'M 1', name: 'M 1', object_type: 'ngc' as const, stacks: [] },
];
const cameraIndex = {
  cameras: [{ name: 'A', target_count: 1 }, { name: 'B', target_count: 0 }],
  targets: {
    'M 31': { last_frame_time: 1, cameras: { A: { frame_count: 2, last_frame_time: 1 } } },
    'M 13': { last_frame_time: 1, cameras: {} },
  },
} as never;

describe('countTargetChoices', () => {
  /** A catalog row counts with the camera applied, and a camera row with the catalog applied. */
  it('counts each row with the other choice applied', () => {
    const counts = countTargetChoices(targets, [CATALOG_ALL, CATALOG_NO_IMAGE], ['A', 'B'], CATALOG_ALL, 'A', cameraIndex);
    expect(counts.catalog).toEqual({ [CATALOG_ALL]: 1, [CATALOG_NO_IMAGE]: 0 });
    expect(counts.camera).toEqual({ [CAMERA_ALL]: 2, A: 1, B: 0 });
  });

  /** Targets the extra rule rejects (the horizon box, the search) leave every number. */
  it('leaves out the targets the extra rule rejects', () => {
    const counts = countTargetChoices(
      targets, [CATALOG_ALL, CATALOG_MESSIER], ['A'], CATALOG_ALL, CAMERA_ALL, cameraIndex,
      (target) => target.id !== 'M 31',
    );
    expect(counts.catalog[CATALOG_ALL]).toBe(1);
    expect(counts.camera.A).toBe(0);
  });

  /** A list that shows everything while unfiltered counts unprocessed targets in the two "All" rows. */
  it('counts every target for the unfiltered list when asked', () => {
    const counts = countTargetChoices(targets, [CATALOG_ALL], ['A'], CATALOG_ALL, CAMERA_ALL, cameraIndex, () => true, true);
    expect(counts.catalog[CATALOG_ALL]).toBe(3);
    expect(counts.camera[CAMERA_ALL]).toBe(3);
  });
});

describe('TargetListFilterPanel counts', () => {
  const props = {
    catalogOptions: [CATALOG_ALL, CATALOG_NO_IMAGE],
    selectedCatalog: CATALOG_ALL,
    onCatalogChange: vi.fn(),
    cameras: [{ name: 'A', target_count: 5 }, { name: 'B', target_count: 0 }],
    selectedCamera: CAMERA_ALL,
    onCameraChange: vi.fn(),
    sort: SORT_ALPHABETICAL as typeof SORT_ALPHABETICAL,
    onSortChange: vi.fn(),
  };

  /** Catalog rows show the given counts; a row with none shows no number. */
  it('draws the catalog counts at the right of each row', () => {
    render(<TargetListFilterPanel {...props} catalogCounts={{ [CATALOG_ALL]: 7 }} />);
    const row = screen.getByText(CATALOG_ALL).closest('label') as HTMLElement;
    expect(within(row).getByText('7').className).toContain('selectable-list__count');
    expect(within(screen.getByText(CATALOG_NO_IMAGE).closest('label') as HTMLElement).queryByText(/\d/)).toBeNull();
  });

  /** Camera rows keep the compact height: the number replaces the "N targets" line and "No images yet". */
  it('shows the camera counts with no second line', () => {
    render(<TargetListFilterPanel {...props} />);
    fireEvent.click(screen.getByRole('tab', { name: 'By camera' }));
    expect(within(screen.getByText('A').closest('label') as HTMLElement).getByText('5')).toBeTruthy();
    expect(within(screen.getByText('B').closest('label') as HTMLElement).getByText('0')).toBeTruthy();
    expect(screen.queryByText(/targets$/)).toBeNull();
    expect(screen.queryByText('No images yet')).toBeNull();
  });
});
