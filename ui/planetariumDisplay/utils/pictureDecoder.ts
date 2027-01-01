/**
 * @module pictureDecoder
 * @fileoverview Hands picture files to the worker that decodes them (`pictureDecoder.worker.ts`).
 * One worker serves every picture and is started by the first one.
 */

import type { DecodeAnswer, DecodeRequest } from './pictureDecoder.worker';

let worker: Worker | null = null;
let lastId = 0;
const waiting = new Map<number, { resolve: (bitmap: ImageBitmap) => void; reject: (reason: Error) => void }>();

/**
 * Tells whether a picture can be decoded away from the drawing thread: a worker can be started and
 * the address can be downloaded (a file address cannot).
 *
 * @param {string} url - The picture's address.
 * @returns {boolean} True when `decodePicture` can be used.
 */
export function canDecodeInWorker(url: string): boolean {
  return typeof Worker !== 'undefined' && !/^file:/i.test(url);
}

/**
 * Starts the worker the first time, and answers each request as the worker finishes it.
 *
 * @returns {Worker} The worker.
 */
function decoder(): Worker {
  if (worker) return worker;
  worker = new Worker(new URL('./pictureDecoder.worker.ts', import.meta.url), { type: 'module' });
  worker.onmessage = ({ data: { id, bitmap } }: MessageEvent<DecodeAnswer>) => {
    const request = waiting.get(id);
    waiting.delete(id);
    if (bitmap) request?.resolve(bitmap);
    else request?.reject(new Error('The file is not a readable picture.'));
  };
  // A worker that fails to start answers nothing: fail what waits, and start afresh next time.
  worker.onerror = () => {
    for (const request of waiting.values()) request.reject(new Error('The picture decoder stopped.'));
    waiting.clear();
    worker?.terminate();
    worker = null;
  };
  return worker;
}

/**
 * Decodes a picture file in the worker.
 *
 * @param {Blob} file - The picture file's contents.
 * @param {{ width: number; height: number }} [size] - The size to shrink it to; its own when absent.
 * @returns {Promise<ImageBitmap>} The decoded picture.
 */
export function decodePicture(file: Blob, size?: { width: number; height: number }): Promise<ImageBitmap> {
  const target = decoder();
  lastId += 1;
  const request: DecodeRequest = { id: lastId, file, ...size };
  return new Promise((resolve, reject) => {
    waiting.set(request.id, { resolve, reject });
    target.postMessage(request);
  });
}
