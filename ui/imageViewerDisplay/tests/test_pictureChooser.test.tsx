/**
 * @file test_pictureChooser.test.tsx
 * @description Tests the Image Viewer's picture chooser: it lists every picture of the target as
 * "<camera> <focal> mm · Black and white" or "... · Color", is hidden when there is nothing to
 * switch to, reports the picture the user chose, and the star profile measures the chosen FITS file.
 */

import React from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render as renderBare, screen, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

let measurePathFinder: (() => Promise<string | null>) | undefined;
const NO_JOBS: never[] = [];
vi.mock('../../common/context/AstrometricsContext', () => ({ useAstrometrics: () => ({ activeJobs: NO_JOBS }) }));
vi.mock('../../common/fitsViewer/FitsViewerManager', () => ({
  FitsViewerManager: (props: { resolveMeasurePath?: () => Promise<string | null> }) => {
    measurePathFinder = props.resolveMeasurePath;
    return <div data-testid="viewer" />;
  },
}));
vi.mock('../../common/components/SwitchDisplayButton', () => ({ SwitchDisplayButton: () => null }));

import { TargetViewerManager } from '../targetViewerManager/TargetViewerManager';
import { pictureLabel } from '../targetViewerManager/pictureLabel';
import type { TargetPicture } from '../../common/types/backendTypes';

/** Draws a component with a query cache, which the viewer's Astrometry switch needs. */
const render = (element: React.ReactElement) => renderBare(
  <QueryClientProvider client={new QueryClient()}>{element}</QueryClientProvider>
);

const COLOR: TargetPicture = {
  path: '/stacks/M 81/M_81_L_color_preview.fits', kind: 'color', configuration_key: 'ASI533MM@1000mm',
  camera: 'ASI533MM', focal_length_mm: 1000, stack_path: '/stacks/M 81/M_81_L.fits', modified_time: 3000, made_time: 3000,
};
const MONO: TargetPicture = {
  path: '/stacks/M 81/M_81_L_processed.fits', kind: 'black and white', configuration_key: 'ASI533MM@1000mm',
  camera: 'ASI533MM', focal_length_mm: 1000, stack_path: '/stacks/M 81/M_81_L.fits', modified_time: 2000, made_time: 2000,
};
const NIKON: TargetPicture = {
  path: '/stacks/M 81/M_81_RGB_processed.fits', kind: 'color', configuration_key: 'D5600@400mm',
  camera: 'D5600', focal_length_mm: 400, stack_path: '/stacks/M 81/M_81_RGB.fits', modified_time: 1000, made_time: 1000,
};

describe('picture chooser', () => {
  afterEach(cleanup);

  it('names a picture by its setup and its colors', () => {
    expect(pictureLabel(COLOR)).toBe('ASI533MM 1000 mm · Color');
    expect(pictureLabel(MONO)).toBe('ASI533MM 1000 mm · Black and white');
    expect(pictureLabel({ camera: '', focal_length_mm: null, kind: 'color' })).toBe('Color');
  });

  /** One picture leaves nothing to switch to, so the chooser is hidden. */
  it('is hidden for a target with one picture', () => {
    render(<TargetViewerManager selectedTarget="M 81" pictures={[MONO]} picturePath={MONO.path} onPicturePathChange={vi.fn()} />);
    expect(screen.queryByRole('button', { name: /Picture/ })).toBeNull();
  });

  /** The chooser lists every picture, newest first, and reports the one picked. */
  it('lists every picture and reports the one the user picks', () => {
    const onChange = vi.fn();
    render(
      <TargetViewerManager
        selectedTarget="M 81"
        pictures={[COLOR, MONO, NIKON]}
        picturePath={COLOR.path}
        onPicturePathChange={onChange}
      />
    );
    const chooser = screen.getByRole('button', { name: /Picture/ });
    expect(chooser.textContent).toContain('ASI533MM 1000 mm · Color');
    fireEvent.click(chooser);
    const menu = within(screen.getByRole('group', { name: 'Picture' }));
    const labels = menu.getAllByRole('button').map((option) => option.textContent);
    expect(labels).toEqual([
      'ASI533MM 1000 mm · Color',
      'ASI533MM 1000 mm · Black and white',
      'D5600 400 mm · Color',
    ]);
    fireEvent.click(menu.getByRole('button', { name: /D5600 400 mm · Color/ }));
    expect(onChange).toHaveBeenCalledWith(NIKON.path);
  });

  /** The star profile measures the FITS file of the picture on screen. */
  it('measures the chosen picture', async () => {
    const { rerender } = render(
      <TargetViewerManager selectedTarget="M 81" pictures={[COLOR, MONO]} picturePath={COLOR.path} onPicturePathChange={vi.fn()} />
    );
    expect(await measurePathFinder?.()).toBe(COLOR.path);
    rerender(
      <QueryClientProvider client={new QueryClient()}>
        <TargetViewerManager selectedTarget="M 81" pictures={[COLOR, MONO]} picturePath={MONO.path} onPicturePathChange={vi.fn()} />
      </QueryClientProvider>
    );
    expect(await measurePathFinder?.()).toBe(MONO.path);
  });
});
