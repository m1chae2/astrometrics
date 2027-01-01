/**
 * @fileoverview Checks how the Images layer loads pictures when they can be decoded in a worker: a
 * few at a time, the map told of arrivals in groups, dropped full pictures freed, and the worker's
 * answers handed to the right request.
 */

import React from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { act, renderHook, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

const downloads: Array<{ url: string; finish: () => void }> = [];
vi.mock('../../common/services/backendApi', () => ({
  callBackend: async () => [],
  loadStaticMounts: async () => undefined,
  resolveImageSrc: (path: string) => `http://backend/static${path}`,
  fetchImageFile: (url: string) => new Promise((resolve) => {
    downloads.push({ url, finish: () => resolve({ ok: true, blob: async () => new Blob() }) });
  }),
}));

/** A stand-in for the worker: it answers each request with a picture of the size asked for. */
const closed: number[] = [];
class FakeWorker {
  onmessage: ((event: { data: unknown }) => void) | null = null;
  onerror: (() => void) | null = null;
  postMessage({ id, width }: { id: number; width?: number }) {
    const bitmap = { width: width ?? 3000, height: width ?? 3000, close: () => closed.push(width ?? 3000) };
    queueMicrotask(() => this.onmessage?.({ data: { id, bitmap } }));
  }
  terminate() {}
}

import { PICTURE_NOTICE_INTERVAL_MS, useStackPictures } from '../hooks/useStackPictures';
import type { StackSkyPicture } from '../../common/types/planetariumTypes';

/** A full-size picture 3000 pixels square. */
const pictureNamed = (name: string): StackSkyPicture => (
  { target_id: name, picture_path: `/${name}.jpg`, picture_version: '1', width: 3000, height: 3000 } as StackSkyPicture
);

/** Renders the layer's hook. */
const renderLayer = () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const wrapper = ({ children }: { children: React.ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  return renderHook(() => useStackPictures(), { wrapper });
};

/** Finishes every download that has been asked for, and lets the decoding settle. */
const finishDownloads = async () => {
  for (const download of downloads.splice(0)) download.finish();
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });
};

describe('loading stack pictures in the worker', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    downloads.length = 0;
    closed.length = 0;
  });

  /** Three load at once, the rest wait; many arrivals make few notices; the small copy is asked for. */
  it('loads a few at a time and groups its notices', async () => {
    vi.stubGlobal('Worker', FakeWorker);
    const { result } = renderLayer();
    const pictures = Array.from({ length: 8 }, (_, index) => pictureNamed(`p${index}`));
    act(() => { for (const picture of pictures) result.current.getDrawable(picture, false); });
    await waitFor(() => expect(downloads).toHaveLength(3));
    await finishDownloads();
    await waitFor(() => expect(downloads).toHaveLength(3));
    await finishDownloads();
    await waitFor(() => expect(downloads).toHaveLength(2));
    await finishDownloads();
    expect(result.current.getDrawable(pictures[7], false)).toMatchObject({ width: 1024, height: 1024 });
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, PICTURE_NOTICE_INTERVAL_MS + 50)); });
    expect(result.current.loadedVersion).toBeGreaterThan(0);
    expect(result.current.loadedVersion).toBeLessThanOrEqual(2);
  });

  /** Only four full pictures are kept; the ones dropped are freed, and a full one goes first in line. */
  it('frees the full pictures it drops', async () => {
    vi.stubGlobal('Worker', FakeWorker);
    const { result } = renderLayer();
    act(() => {
      for (let index = 0; index < 4; index += 1) result.current.getDrawable(pictureNamed(`small${index}`), false);
      result.current.getDrawable(pictureNamed('close-up'), true);
    });
    await waitFor(() => expect(downloads).toHaveLength(3));
    await finishDownloads();
    await waitFor(() => expect(downloads.map((download) => download.url)).toContain('http://backend/static/close-up.jpg?v=1'));
    expect(downloads[0].url).toContain('close-up');
    await finishDownloads();
    for (let index = 0; index < 5; index += 1) {
      act(() => { result.current.getDrawable(pictureNamed(`full${index}`), true); });
      await waitFor(() => expect(downloads).toHaveLength(1));
      await finishDownloads();
    }
    // The close-up and five more full pictures: the two oldest are dropped and closed.
    expect(closed).toEqual([3000, 3000]);
    expect(result.current.getDrawable(pictureNamed('full4'), true)).toMatchObject({ width: 3000 });
  });
});
