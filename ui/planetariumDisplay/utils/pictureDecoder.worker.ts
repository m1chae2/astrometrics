/**
 * @module pictureDecoder.worker
 * @fileoverview Decodes a stack picture file, and shrinks it when asked, away from the thread that
 * draws the sky. Decoding one 3000 pixel picture on that thread stops the map for about a tenth of
 * a second, and a wide view asks for dozens of them.
 */

/** A picture file to decode, and the size to shrink it to; no size keeps its own. */
export interface DecodeRequest {
  id: number;
  file: Blob;
  width?: number;
  height?: number;
}

/** The decoded picture, or null when the file cannot be read as one. */
export interface DecodeAnswer {
  id: number;
  bitmap: ImageBitmap | null;
}

/**
 * Decodes one file and sends the picture back without copying its pixels.
 *
 * @param {MessageEvent<DecodeRequest>} event - The request.
 * @returns {Promise<void>}
 */
self.onmessage = async ({ data: { id, file, width, height } }: MessageEvent<DecodeRequest>) => {
  try {
    const size = width && height ? { resizeWidth: width, resizeHeight: height } : undefined;
    const bitmap = await createImageBitmap(file, size);
    self.postMessage({ id, bitmap } satisfies DecodeAnswer, { transfer: [bitmap] });
  } catch {
    self.postMessage({ id, bitmap: null } satisfies DecodeAnswer);
  }
};
