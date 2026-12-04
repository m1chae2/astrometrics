/**
 * @fileoverview Unit tests for loading a target's stretched FITS pictures.
 *
 * Verifies that:
 * 1. Only the pipeline's `<stack>_processed.fits` files are treated as stretched pictures.
 * 2. A picture is fetched as raw bytes and typed as FITS, not converted to a PNG on the server.
 * 3. A picture file that is missing on the server gives no image instead of an error.
 * 4. A target's pictures are listed by the backend, newest first, and the newest one's path is found.
 * 5. A color picture is read from the served folders as FITS, with no JPEG placeholder.
 */

import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../common/services/backendApi', () => ({
  callBackend: vi.fn(),
  loadStaticMounts: async () => undefined,
  resolveImageSrc: (path: string) => `http://backend/static/frames${path}`,
  fetchImageFile: (url: string, signal?: AbortSignal) => fetch(url, { method: 'GET', signal }),
}));
vi.mock('../common/utils/reportError', () => ({ reportError: vi.fn() }));

import { callBackend } from '../common/services/backendApi';
import {
  FITS_BLOB_TYPE,
  fetchNewestPicturePath,
  fetchPicture,
  fetchTargetPictures,
  isProcessedFitsPath,
} from '../common/services/imaging/imageService';

const PROCESSED = '/lights/M 57/M_57_L_Stacked_processed.fits';
const COLOR = '/lights/M 57/M_57_L_Stacked_color_preview.fits';

describe('stretched FITS pictures', () => {
  const originalFetch = global.fetch;

  beforeEach(() => {
    vi.mocked(callBackend).mockReset();
  });

  afterEach(() => {
    global.fetch = originalFetch;
  });

  it('recognises only the stretched pictures the pipeline saves', () => {
    expect(isProcessedFitsPath(PROCESSED)).toBe(true);
    expect(isProcessedFitsPath('/x/Y_PROCESSED.FIT')).toBe(true);
    expect(isProcessedFitsPath('/lights/M 57/M_57_L_Stacked.fits')).toBe(false);
    expect(isProcessedFitsPath('/x/Y_processed.jpg')).toBe(false);
  });

  it('fetches the file as bytes and types it as FITS', async () => {
    global.fetch = vi.fn().mockResolvedValue(
      new Response(new Uint8Array([1, 2, 3]), { status: 200, headers: { 'Content-Type': 'image/fits' } })
    );

    const blob = await fetchPicture(PROCESSED);

    expect(blob?.type).toBe(FITS_BLOB_TYPE);
    expect(blob?.size).toBe(3);
    expect(vi.mocked(callBackend)).not.toHaveBeenCalled();
  });

  it('returns no image when the file is missing', async () => {
    global.fetch = vi.fn().mockResolvedValue(new Response(null, { status: 404 }));

    expect(await fetchPicture(PROCESSED)).toBeNull();
  });

  /** A color picture saved as FITS is typed as FITS, so the viewer decodes it as three planes. */
  it('types a color picture FITS file as FITS', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(new Uint8Array([1, 2, 3, 4]), { status: 200, headers: { 'Content-Type': 'image/png' } })
    );
    global.fetch = fetchMock;
    const onPreview = vi.fn();

    const blob = await fetchPicture(COLOR, undefined, onPreview);

    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock).toHaveBeenCalledWith(`http://backend/static/frames${COLOR}`, expect.anything());
    expect(blob?.type).toBe(FITS_BLOB_TYPE);
    expect(blob?.size).toBe(4);
    // The small JPEG placeholder is for the processed picture only.
    expect(onPreview).not.toHaveBeenCalled();
  });

  /** A processed picture asks for its small JPEG preview beside it. */
  it('asks for the preview JPEG beside a processed picture', async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(new Uint8Array([1]), { status: 200 }));
    global.fetch = fetchMock;

    await fetchPicture(PROCESSED, undefined, vi.fn());

    const urls = fetchMock.mock.calls.map((call) => call[0]);
    expect(urls).toContain('http://backend/static/frames/lights/M 57/M_57_L_Stacked_preview.jpg');
  });

  /** A color FITS file that is not on disk is a status (null), not an error. */
  it('gives no picture when the color FITS file is missing', async () => {
    global.fetch = vi.fn().mockResolvedValue(new Response(null, { status: 404 }));
    expect(await fetchPicture(COLOR)).toBeNull();
  });

  /** The backend lists the pictures; the newest comes first and its path is the newest picture's. */
  it('lists a target\'s pictures and finds the newest', async () => {
    const pictures = [{ path: COLOR, kind: 'color' }, { path: PROCESSED, kind: 'black and white' }];
    vi.mocked(callBackend).mockResolvedValue(pictures as never);

    expect(await fetchTargetPictures('M 57')).toEqual(pictures);
    expect(vi.mocked(callBackend)).toHaveBeenCalledWith('images:list_pictures', { target_id: 'M 57' }, expect.anything());
    expect(await fetchNewestPicturePath('M 57')).toBe(COLOR);
    vi.mocked(callBackend).mockResolvedValue([] as never);
    expect(await fetchNewestPicturePath('M 57')).toBeNull();
  });
});
