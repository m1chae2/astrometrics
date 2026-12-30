/**
 * @module useStackPictures
 * @fileoverview The Planetarium's Images layer: each target's processed stack
 * picture, laid on the sky. This hook keeps the layer's switch and opacity
 * (remembered for this viewer), asks the backend where each picture lies on
 * the sky, and loads only the pictures the sky map asks for (the ones in
 * view), each as a smaller copy unless the view is zoomed in on it. A few load
 * at a time and are decoded away from the drawing thread (`utils/pictureDecoder`),
 * and the map is told of arrivals a few times a second, not once for each.
 */

import { useCallback, useEffect, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { callBackend, fetchImageFile, loadStaticMounts, resolveImageSrc } from '../../common/services/backendApi';
import { usePersistentFlag, usePersistentNumber } from '../../common/hooks/usePersistentFlag';
import { useIsDisplayActive } from '../../common/context/DisplayActiveContext';
import type { StackSkyPicture } from '../../common/types/planetariumTypes';
import { canDecodeInWorker, decodePicture } from '../utils/pictureDecoder';

/** Longest side, in pixels, of the smaller copy drawn at a wide view. */
export const OVERVIEW_PICTURE_SIZE_PX = 1024;

/** Most full-size pictures kept at once; each is several tens of megabytes decoded. */
const MAXIMUM_FULL_PICTURES = 4;

/** Most pictures loading at once, so decoding them does not crowd out the drawing or the memory. */
const MAXIMUM_LOADS_AT_ONCE = 3;

/**
 * The least time between two "a picture arrived" notices to the sky map, in milliseconds. Each one
 * draws the map again with every picture on it, so dozens arriving together share a few draws.
 */
export const PICTURE_NOTICE_INTERVAL_MS = 250;

/** How often a failed picture list is asked for again, in milliseconds (a minute). */
const PICTURE_LIST_RETRY_INTERVAL_MS = 60000;

/** Default opacity of the pictures, from 0 to 1. */
export const DEFAULT_PICTURE_OPACITY = 0.8;

/** Lowest opacity the slider can set, so the pictures never vanish completely. */
const MINIMUM_PICTURE_OPACITY = 0.05;

const OPACITY_STORAGE_KEY = 'astrometrics:planetarium:imagesOpacity';

/** Something the sky map can draw a picture from. */
export type PictureDrawable = HTMLImageElement | HTMLCanvasElement | ImageBitmap;

/** What the sky map needs to draw the Images layer. */
export interface StackPictureLayer {
  /** Whether the Images layer is on. */
  showImages: boolean;
  setShowImages: (value: boolean) => void;
  /** The pictures' opacity, from 0 to 1. */
  opacity: number;
  setOpacity: (value: number) => void;
  /** The placed pictures; empty while the layer is off or the list is not loaded. */
  pictures: StackSkyPicture[];
  /**
   * The loaded copy of a picture to draw, or null while it loads. Asking starts the load.
   * `full` asks for the full-size picture (a zoomed-in view); otherwise the smaller copy.
   */
  getDrawable: (picture: StackSkyPicture, full: boolean) => PictureDrawable | null;
  /** Goes up by one each time a picture finishes loading, so the sky map draws again. */
  loadedVersion: number;
}

/**
 * Loads a picture file as an image.
 *
 * @param {string} url The picture's address.
 * @returns {Promise<HTMLImageElement>} The decoded image.
 */
function loadImage(url: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const image = new Image();
    image.decoding = 'async';
    image.onload = () => resolve(image);
    image.onerror = () => reject(new Error(`Could not load the picture ${url}`));
    image.src = url;
  });
}

/**
 * Names a loaded picture in the caches: its file path and its version.
 *
 * @param {string} path The picture file's path.
 * @param {string} version The picture's version (it changes when the file is remade).
 * @returns {string} The cache key.
 */
function pictureCacheKey(path: string, version: string): string {
  return `${path}|${version}`;
}

/**
 * Adds the picture's version to its address, so the browser fetches a remade file
 * instead of the copy it kept for the old one. A file address is left as it is.
 *
 * @param {string} url The picture's address, or an empty text when it has none.
 * @param {string} version The picture's version.
 * @returns {string} The address to load.
 */
export function pictureUrl(url: string, version: string): string {
  if (!url || !version || /^file:/i.test(url)) return url;
  return `${url}${url.includes('?') ? '&' : '?'}v=${encodeURIComponent(version)}`;
}

/**
 * Makes the smaller copy of a picture, so a wide view does not keep every full picture.
 *
 * @param {HTMLImageElement} image The full picture.
 * @returns {PictureDrawable} A copy whose longest side is at most OVERVIEW_PICTURE_SIZE_PX.
 */
function overviewCopy(image: HTMLImageElement): PictureDrawable {
  const scale = Math.min(1, OVERVIEW_PICTURE_SIZE_PX / Math.max(image.naturalWidth, image.naturalHeight));
  if (scale >= 1) return image;
  const canvas = document.createElement('canvas');
  canvas.width = Math.max(1, Math.round(image.naturalWidth * scale));
  canvas.height = Math.max(1, Math.round(image.naturalHeight * scale));
  canvas.getContext('2d')?.drawImage(image, 0, 0, canvas.width, canvas.height);
  return canvas;
}

/**
 * Gives the size of a picture's smaller copy: its longest side at most OVERVIEW_PICTURE_SIZE_PX.
 *
 * @param {StackSkyPicture} picture The picture and its full size.
 * @returns {{ width: number; height: number } | undefined} The size, or undefined when the picture
 *   is already that small.
 */
function overviewSize(picture: StackSkyPicture): { width: number; height: number } | undefined {
  const scale = OVERVIEW_PICTURE_SIZE_PX / Math.max(picture.width, picture.height);
  if (scale >= 1) return undefined;
  return { width: Math.max(1, Math.round(picture.width * scale)), height: Math.max(1, Math.round(picture.height * scale)) };
}

/**
 * Loads a picture and makes the copies wanted of it, in the worker where that works.
 *
 * @param {string} url The picture's address.
 * @param {StackSkyPicture} picture The picture and its full size.
 * @param {{ overview: boolean; full: boolean }} wanted Which copies to make.
 * @returns {Promise<{ overview: PictureDrawable | null; full: PictureDrawable | null }>} The copies.
 */
async function loadCopies(
  url: string,
  picture: StackSkyPicture,
  wanted: { overview: boolean; full: boolean },
): Promise<{ overview: PictureDrawable | null; full: PictureDrawable | null }> {
  if (canDecodeInWorker(url)) {
    const response = await fetchImageFile(url);
    if (!response.ok) throw new Error(`Could not load the picture ${url}`);
    const file = await response.blob();
    return {
      overview: wanted.overview ? await decodePicture(file, overviewSize(picture)) : null,
      full: wanted.full ? await decodePicture(file) : null,
    };
  }
  const image = await loadImage(url);
  return { overview: wanted.overview ? overviewCopy(image) : null, full: wanted.full ? image : null };
}

/**
 * Frees a decoded picture's memory at once rather than whenever the browser gets to it.
 *
 * @param {PictureDrawable} drawable The picture that will not be drawn again.
 * @returns {void}
 */
function release(drawable: PictureDrawable): void {
  if ('close' in drawable) drawable.close();
}

/**
 * Removes a picture's copies from a cache and frees them.
 *
 * @param {Map<string, PictureDrawable>} cache The cache.
 * @param {(key: string) => boolean} isGone Which entries to remove.
 * @returns {void}
 */
function dropFrom(cache: Map<string, PictureDrawable>, isGone: (key: string) => boolean): void {
  for (const [key, drawable] of [...cache]) {
    if (!isGone(key)) continue;
    cache.delete(key);
    release(drawable);
  }
}

/**
 * Runs the Images layer of the Planetarium.
 *
 * The picture list is asked for only while the layer is on, and quietly: a
 * failure (such as a backend that does not have the request yet) shows no
 * error; the layer simply has no pictures and asks again a minute later.
 *
 * @func useStackPictures
 * @returns {StackPictureLayer} The switch, the opacity, the pictures and their loaded copies.
 */
export const useStackPictures = (): StackPictureLayer => {
  const [showImages, setShowImages] = usePersistentFlag('astrometrics:planetarium:showImages', false);
  const [opacity, setOpacity] = usePersistentNumber(
    OPACITY_STORAGE_KEY, DEFAULT_PICTURE_OPACITY, { min: MINIMUM_PICTURE_OPACITY, max: 1 });

  const isDisplayActive = useIsDisplayActive();
  const query = useQuery({
    queryKey: ['stackPictures'],
    queryFn: async () => {
      const data = await callBackend('planetarium:get_stack_pictures', {}, { silent: true });
      return Array.isArray(data) ? data : [];
    },
    enabled: showImages && isDisplayActive,
    staleTime: 5 * 60 * 1000,
    retry: false,
    refetchOnWindowFocus: false,
    refetchInterval: (state) => (state.state.status === 'error' ? PICTURE_LIST_RETRY_INTERVAL_MS : false),
  });
  const pictures = showImages ? (query.data ?? []) : [];

  const overviews = useRef(new Map<string, PictureDrawable>());
  const fulls = useRef(new Map<string, PictureDrawable>());
  const loading = useRef(new Set<string>());
  const failed = useRef(new Set<string>());
  const [loadedVersion, setLoadedVersion] = useState(0);
  const isMounted = useRef(true);
  useEffect(() => {
    isMounted.current = true;
    return () => { isMounted.current = false; };
  }, []);

  /** Loads waiting their turn, and how many are running. */
  const queue = useRef<Array<() => Promise<void>>>([]);
  const running = useRef(0);
  /** Starts waiting loads while there is room. */
  const startLoads = useCallback(function startNext(): void {
    while (running.current < MAXIMUM_LOADS_AT_ONCE && queue.current.length > 0) {
      const load = queue.current.shift()!;
      running.current += 1;
      void load().finally(() => {
        running.current -= 1;
        startNext();
      });
    }
  }, []);

  const noticeTimer = useRef<number | null>(null);
  const lastNoticeAt = useRef(Number.NEGATIVE_INFINITY);
  /** Tells the sky map that pictures have arrived: at once, or with the others of the next moment. */
  const noteArrival = useCallback(() => {
    if (noticeTimer.current !== null) return;
    const wait = Math.max(0, lastNoticeAt.current + PICTURE_NOTICE_INTERVAL_MS - performance.now());
    noticeTimer.current = window.setTimeout(() => {
      noticeTimer.current = null;
      lastNoticeAt.current = performance.now();
      if (isMounted.current) setLoadedVersion((count) => count + 1);
    }, wait);
  }, []);

  /** The picture version each picture path was last asked for with. */
  const versions = useRef(new Map<string, string>());

  const getDrawable = useCallback((picture: StackSkyPicture, full: boolean): PictureDrawable | null => {
    const path = picture.picture_path;
    const version = picture.picture_version ?? '';
    // A remade picture keeps its file name; a new version drops what was loaded from the old file.
    const knownVersion = versions.current.get(path);
    if (knownVersion !== undefined && knownVersion !== version) {
      dropFrom(overviews.current, (key) => key.startsWith(`${path}|`));
      dropFrom(fulls.current, (key) => key.startsWith(`${path}|`));
      for (const key of [...failed.current]) if (key.startsWith(`${path}|`)) failed.current.delete(key);
    }
    versions.current.set(path, version);
    const key = pictureCacheKey(path, version);
    const fullImage = fulls.current.get(key);
    if (fullImage) {
      // Keep the most recently used full pictures at the end of the list.
      fulls.current.delete(key);
      fulls.current.set(key, fullImage);
      if (full) return fullImage;
    }
    const overview = overviews.current.get(key) ?? null;
    const wanted = full && !fullImage;
    if ((overview && !wanted) || loading.current.has(key) || failed.current.has(key)) {
      return overview ?? fullImage ?? null;
    }
    loading.current.add(key);
    const load = async () => {
      try {
        await loadStaticMounts();
        const url = pictureUrl(resolveImageSrc(path), version);
        if (!url) {
          failed.current.add(key);
          return;
        }
        const copies = await loadCopies(url, picture, { overview: !overviews.current.has(key), full: wanted });
        // The picture was remade while this copy loaded: the newer version is loaded on its own.
        if (versions.current.get(path) !== version) return;
        if (copies.overview) overviews.current.set(key, copies.overview);
        if (copies.full) {
          fulls.current.set(key, copies.full);
          while (fulls.current.size > MAXIMUM_FULL_PICTURES) {
            const oldest = fulls.current.keys().next().value as string;
            dropFrom(fulls.current, (name) => name === oldest);
          }
        }
        noteArrival();
      } catch {
        // A picture that cannot be loaded is simply not drawn.
        failed.current.add(key);
      } finally {
        loading.current.delete(key);
      }
    };
    // The full picture is what the user has zoomed in on, so it goes ahead of the small copies.
    if (wanted) queue.current.unshift(load);
    else queue.current.push(load);
    startLoads();
    return overview ?? null;
  }, [noteArrival, startLoads]);

  return { showImages, setShowImages, opacity, setOpacity, pictures, getDrawable, loadedVersion };
};
