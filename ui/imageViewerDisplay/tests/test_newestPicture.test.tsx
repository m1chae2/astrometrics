/**
 * @file test_newestPicture.test.tsx
 * @description Tests the Image Viewer's choice of picture: it opens on the target's newest picture, the
 * Astrometry labels use the stack of the chosen picture, Send to Phone and the star profile follow the
 * chosen picture, switching within a stack never gives the viewer an empty picture (so it keeps its
 * zoom), and a target with no picture shows the status.
 */

import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';

const NEWEST = '/stacks/M 27/M_27_L_color_preview.fits';
const OLDER = '/stacks/M 27/M_27_L_processed.fits';
const OTHER_SETUP = '/stacks/M 27/M_27_RGB_processed.fits';
const makePicture = (
  path: string, kind: string, stackPath: string, modifiedTime: number, isDefaultConfiguration = false,
) => ({
  path, kind, configurationKey: 'ASI533MM@1000mm', camera: 'ASI533MM', focalLengthMm: 1000, stackPath, modifiedTime, madeTime: modifiedTime,
  isDefaultConfiguration,
});
const makeDefaultList = () => [
  makePicture(NEWEST, 'color', '/stacks/M 27/M_27_L.fits', 3000),
  makePicture(OLDER, 'black and white', '/stacks/M 27/M_27_L.fits', 2000),
  makePicture(OTHER_SETUP, 'color', '/stacks/M 27/M_27_RGB.fits', 1000),
];
let listed = makeDefaultList();
const fetchPictureMock = vi.fn(async (path: string) => new Blob([path], { type: 'application/fits' }));
vi.mock('../../common/services/imaging/imageService', () => ({
  fetchTargetPictures: async () => listed,
  fetchNewestPicturePath: async () => listed[0]?.path ?? null,
  fetchPicture: (...args: unknown[]) => (fetchPictureMock as (...a: unknown[]) => Promise<Blob>)(...(args as [string])),
}));
vi.mock('../../common/services/backendApi', () => ({ callBackend: vi.fn(async () => null) }));
vi.mock('../../common/context/AstrometricsContext', () => ({
  useAstrometrics: () => ({ connected: true, activeJobs: [] }),
}));
vi.mock('../../common/utils/appBootReadiness', () => ({ useReportModeReady: () => undefined }));
vi.mock('../../common/context/TargetContext', () => ({
  useTargetContext: () => ({
    selectedTarget: 'M 27', pendingTarget: '', setPendingTarget: () => undefined,
    setSelectedTarget: () => undefined, reloadKey: 0, forceReload: () => undefined,
    commonName: '', catalogId: '', setCatalogId: () => undefined, setCommonName: () => undefined,
  }),
}));
vi.mock('../../common/context/RemoteStatusContext', () => ({ useRemoteStatusContext: () => ({ remoteTargets: new Set() }) }));
vi.mock('../../common/hooks/useTargetListLogic', () => ({
  useTargetListLogic: () => ({
    items: [{ id: 'M 27', value: 'M 27', label: 'M 27' }],
    filterPanel: {}, filterText: '', setFilterText: () => undefined, highlightedIds: new Set(), isLoading: false,
  }),
}));
vi.mock('../../common/radioList/TargetListFilterPanel', () => ({ TargetListFilterPanel: () => null }));
vi.mock('../hooks/useNeighborPrefetch', () => ({ useNeighborPrefetch: () => undefined }));
vi.mock('../citedFrames/CitedFramesPanel', () => ({ CitedFramesPanel: () => null }));

/** What the viewer was given at each draw: its picture URL, or null when it had none. */
const drawn: Array<string | null> = [];
let viewerProps: Record<string, unknown> = {};
vi.mock('../targetViewerManager/TargetViewerManager', () => ({
  TargetViewerManager: (props: Record<string, unknown>) => {
    viewerProps = props;
    drawn.push((props.imageUrl as string | null) ?? null);
    const onChange = props.onPicturePathChange as (path: string) => void;
    return (
      <div>
        <span data-testid="shown">{String(props.picturePath)}</span>
        <span data-testid="count">{String((props.pictures as unknown[]).length)}</span>
        <span data-testid="stack">{String(props.stackPath)}</span>
        <button onClick={() => onChange(OLDER)}>older</button>
        <button onClick={() => onChange(NEWEST)}>newest</button>
        <button onClick={() => onChange(OTHER_SETUP)}>other setup</button>
      </div>
    );
  },
}));
let detailsPicture: string | null | undefined;
vi.mock('../targetDetailsManager/TargetDetailsManager', () => ({
  TargetDetailsManager: (props: { picturePath?: string | null }) => {
    detailsPicture = props.picturePath;
    return null;
  },
}));

import { ImageViewerDisplay } from '../ImageViewerDisplay';
import { clearTargetImageCache } from '../hooks/targetImageCache';

describe('Image Viewer opens on the newest picture', () => {
  beforeEach(() => {
    let counter = 0;
    URL.createObjectURL = vi.fn(() => `blob:${(counter += 1)}`);
    URL.revokeObjectURL = vi.fn();
    listed = makeDefaultList();
    fetchPictureMock.mockClear();
    drawn.length = 0;
    localStorage.clear();
  });
  afterEach(() => {
    cleanup();
    clearTargetImageCache();
  });

  /** The first picture of the list is read and shown; the chooser gets them all. */
  it('opens on the newest picture and offers all of them', async () => {
    render(<ImageViewerDisplay />);
    await waitFor(() => expect(screen.getByTestId('shown').textContent).toBe(NEWEST));
    expect(screen.getByTestId('count').textContent).toBe('3');
    await waitFor(() => expect(fetchPictureMock).toHaveBeenCalledTimes(1));
    expect(fetchPictureMock.mock.calls[0][0]).toBe(NEWEST);
    expect(detailsPicture).toBe(NEWEST);
  });

  /** The newest picture of the default configuration wins over a newer picture of another configuration. */
  it('opens on the newest picture of the default configuration, then the newest overall', async () => {
    listed = [
      makePicture(NEWEST, 'color', '/stacks/M 27/M_27_L.fits', 3000, false),
      makePicture(OLDER, 'black and white', '/stacks/M 27/M_27_L.fits', 2000, true),
      makePicture(OTHER_SETUP, 'color', '/stacks/M 27/M_27_RGB.fits', 1000, true),
    ];
    render(<ImageViewerDisplay />);
    await waitFor(() => expect(screen.getByTestId('shown').textContent).toBe(OLDER));
    expect(detailsPicture).toBe(OLDER);
  });

  /** The labels use the stack of the chosen picture; Send to Phone gets its path. */
  it('follows the chosen picture with the labels and Send to Phone', async () => {
    render(<ImageViewerDisplay />);
    await waitFor(() => expect(screen.getByTestId('stack').textContent).toBe('/stacks/M 27/M_27_L.fits'));
    fireEvent.click(screen.getByText('other setup'));
    await waitFor(() => expect(screen.getByTestId('stack').textContent).toBe('/stacks/M 27/M_27_RGB.fits'));
    expect(detailsPicture).toBe(OTHER_SETUP);
    await waitFor(() => expect(fetchPictureMock.mock.calls.map((call) => call[0])).toContain(OTHER_SETUP));
  });

  /** Switching between a stack's two pictures keeps the viewer fed: no empty draw, so no lost zoom. */
  it('never gives the viewer an empty picture when switching within a stack', async () => {
    render(<ImageViewerDisplay />);
    await waitFor(() => expect(viewerProps.imageUrl).toBeTruthy());
    const drawsBeforeSwitch = drawn.length;
    fireEvent.click(screen.getByText('older'));
    await waitFor(() => expect(fetchPictureMock).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(screen.getByTestId('shown').textContent).toBe(OLDER));
    await waitFor(() => expect(viewerProps.loading).toBe(false));
    fireEvent.click(screen.getByText('newest'));
    await waitFor(() => expect(screen.getByTestId('shown').textContent).toBe(NEWEST));
    expect(drawn.slice(drawsBeforeSwitch).every((url) => url !== null)).toBe(true);
    // The first picture is kept: going back reads no file.
    expect(fetchPictureMock).toHaveBeenCalledTimes(2);
  });

  /** A target with no picture gives the viewer nothing to draw and no chooser entries. */
  it('shows no picture for a target with none', async () => {
    listed = [];
    render(<ImageViewerDisplay />);
    await waitFor(() => expect(viewerProps.loading).toBe(false));
    expect(viewerProps.imageUrl).toBeNull();
    expect(screen.getByTestId('shown').textContent).toBe('null');
    expect(fetchPictureMock).not.toHaveBeenCalled();
  });
});
