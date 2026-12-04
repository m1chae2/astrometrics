/**
 * @fileoverview Unit tests for loading a target's stretched processed FITS picture.
 *
 * Verifies that:
 * 1. Only the pipeline's `<stack>_processed.fits` files are treated as stretched pictures.
 * 2. Such a file is fetched as raw bytes and typed as FITS, not converted to a PNG on the server.
 * 3. A processed FITS that is missing on the server gives no image instead of an error.
 * 4. A target's color picture is named by its record and read from the served folders, as FITS.
 * 5. No JPEG is ever shown: a JPEG record gives the FITS file beside the stack, and a missing FITS gives no image.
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
  fetchColorPreviewPath,
  fetchColorPreviewPicture,
  fetchProcessedImage,
  isProcessedFitsPath,
} from '../common/services/imaging/imageService';

const PROCESSED = '/lights/M 57/M_57_L_Stacked_processed.fits';

describe('processed FITS pictures', () => {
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
    vi.mocked(callBackend).mockResolvedValue({ stacking: { processedImage: PROCESSED } } as never);
    global.fetch = vi.fn().mockResolvedValue(
      new Response(new Uint8Array([1, 2, 3]), { status: 200, headers: { 'Content-Type': 'image/fits' } })
    );

    const blob = await fetchProcessedImage('M 57');

    expect(blob?.type).toBe(FITS_BLOB_TYPE);
    expect(blob?.size).toBe(3);
    expect(vi.mocked(callBackend)).toHaveBeenCalledTimes(1);
    expect(vi.mocked(callBackend)).not.toHaveBeenCalledWith('images:convert_fits', expect.anything());
  });

  it('returns no image when the file is missing', async () => {
    vi.mocked(callBackend).mockResolvedValue({ stacking: { processedImage: PROCESSED } } as never);
    global.fetch = vi.fn().mockResolvedValue(new Response(null, { status: 404 }));

    expect(await fetchProcessedImage('M 57')).toBeNull();
  });

  /** The color picture's path comes from the target record as a FITS name, and a target without one gives null. */
  it('reads the color picture path from the target record', async () => {
    const colorFits = '/lights/M 57/M_57_L_Stacked_color_preview.fits';
    vi.mocked(callBackend).mockResolvedValueOnce({ stacking: { processedImage: PROCESSED, colorPreviewImage: colorFits } } as never);
    expect(await fetchColorPreviewPath('M 57')).toBe(colorFits);
    // A record that names the color JPEG gives the FITS file beside it, never the JPEG.
    vi.mocked(callBackend).mockResolvedValueOnce({
      stacking: { processedImage: PROCESSED, colorPreviewImage: '/lights/M 57/M_57_L_Stacked_color_preview.jpg' },
    } as never);
    expect(await fetchColorPreviewPath('M 57')).toBe(colorFits);
    vi.mocked(callBackend).mockResolvedValueOnce({ stacking: { processedImage: PROCESSED, colorPreviewImage: '' } } as never);
    expect(await fetchColorPreviewPath('M 57')).toBeNull();
  });

  /** A color picture saved as FITS is typed as FITS, so the viewer decodes it as three planes. */
  it('types a color picture FITS file as FITS', async () => {
    const color = '/lights/M 57/M_57_L_Stacked_color_preview.fits';
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(new Uint8Array([1, 2, 3, 4]), { status: 200, headers: { 'Content-Type': 'image/png' } })
    );
    global.fetch = fetchMock;

    const blob = await fetchColorPreviewPicture(color);

    expect(fetchMock).toHaveBeenCalledWith(`http://backend/static/frames${color}`, expect.anything());
    expect(blob?.type).toBe(FITS_BLOB_TYPE);
    expect(blob?.size).toBe(4);
  });

  /** A color FITS file that is not on disk is a status (null), not an error. */
  it('gives no color picture when the color FITS file is missing', async () => {
    global.fetch = vi.fn().mockResolvedValue(new Response(null, { status: 404 }));
    expect(await fetchColorPreviewPicture('/lights/M 57/M_57_L_Stacked_color_preview.fits')).toBeNull();
  });

  /** A JPEG processed image in the record is never shown: the stack's own stretched FITS is read instead. */
  it('reads the FITS beside the stack when the record names a JPEG', async () => {
    vi.mocked(callBackend).mockResolvedValue({
      stacking: { processedImage: '/lights/M 57/M_57_L_Stacked_preview.jpg', stackedImage: '/lights/M 57/M_57_L_Stacked.fits' },
    } as never);
    const fetchMock = vi.fn().mockResolvedValue(new Response(new Uint8Array([1, 2]), { status: 200 }));
    global.fetch = fetchMock;

    const blob = await fetchProcessedImage('M 57');

    expect(fetchMock).toHaveBeenCalledWith(`http://backend/static/frames${PROCESSED}`, expect.anything());
    expect(blob?.type).toBe(FITS_BLOB_TYPE);
  });

  /** A hand-attached JPEG with no stack is not shown, and nothing is requested. */
  it('gives no image for a JPEG-only target', async () => {
    vi.mocked(callBackend).mockResolvedValue({ stacking: { processedImage: '/x/mine.jpg' } } as never);
    const fetchMock = vi.fn();
    global.fetch = fetchMock;

    expect(await fetchProcessedImage('M 57')).toBeNull();
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
