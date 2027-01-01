/**
 * @module steadyProps
 * @fileoverview Keeps a memoized component from rendering again when nothing it shows has changed,
 * although its parent builds new objects and functions on every render.
 *
 * The Planetarium renders again whenever the sky view moves far enough to ask for other stars. Its
 * left column shows none of that, yet rendering its long lists took a good part of each frame while
 * the user panned. `useForwardedCallbacks` swaps every function in the props for one that stays the
 * same and calls the newest, and `showsTheSame` then compares what is left: the data.
 */

import { useLayoutEffect, useState } from 'react';

/** How many levels down the props are compared: a row's badge is four levels below the props. */
const COMPARED_LEVELS = 5;

/** How many levels down functions are looked for: a filter panel's handlers are three below. */
const FORWARDED_LEVELS = 3;

type AnyFunction = (...values: unknown[]) => unknown;

/**
 * Tells whether an object is a plain record, such as an object literal.
 *
 * @param {unknown} value - The value.
 * @returns {boolean} True for a plain record.
 */
function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && Object.getPrototypeOf(value) === Object.prototype;
}

/**
 * Tells whether two values would show the same: equal, or lists, sets or plain records of equal
 * values. Anything else, and anything too deep to look into, counts as changed unless it is the very
 * same thing.
 *
 * @param {unknown} previous - What was shown.
 * @param {unknown} next - What would be shown now.
 * @param {number} [levels] - How many more levels to look into.
 * @returns {boolean} True when nothing shown differs.
 */
export function showsTheSame(previous: unknown, next: unknown, levels: number = COMPARED_LEVELS): boolean {
  if (Object.is(previous, next)) return true;
  if (levels <= 0) return false;
  if (Array.isArray(previous)) {
    return Array.isArray(next) && previous.length === next.length
      && previous.every((value, index) => showsTheSame(value, next[index], levels - 1));
  }
  if (previous instanceof Set) {
    return next instanceof Set && previous.size === next.size && [...previous].every((value) => next.has(value));
  }
  if (!isRecord(previous) || !isRecord(next)) return false;
  const names = Object.keys(previous);
  return names.length === Object.keys(next).length
    && names.every((name) => name in next && showsTheSame(previous[name], next[name], levels - 1));
}

/**
 * Keeps one steady function for each place in the props and remembers the newest props.
 *
 * @returns {{ remember: (props: object) => void; steadied: <T extends object>(props: T) => T }} The store.
 */
function createForwarders() {
  let latest: object | undefined;
  const forwarders = new Map<string, AnyFunction>();

  /**
   * Gives the steady function for one place in the props.
   *
   * @param {string[]} path - The names leading to it.
   * @returns {AnyFunction} The function that calls the newest one there.
   */
  const forwarderAt = (path: string[]): AnyFunction => {
    const key = path.join('.');
    let forwarder = forwarders.get(key);
    if (!forwarder) {
      forwarder = (...values) => {
        const found = path.reduce<unknown>((value, name) => (value as Record<string, unknown> | undefined)?.[name], latest);
        return (found as AnyFunction | undefined)?.(...values);
      };
      forwarders.set(key, forwarder);
    }
    return forwarder;
  };

  /**
   * Replaces the functions of a record and of the records inside it. A record with no function in it,
   * such as a ref, is passed on as it is.
   *
   * @param {Record<string, unknown>} record - The record.
   * @param {string[]} path - The names leading to it.
   * @returns {Record<string, unknown>} The record, or a copy with steady functions.
   */
  const replaced = (record: Record<string, unknown>, path: string[]): Record<string, unknown> => {
    let isChanged = false;
    const entries = Object.entries(record).map(([name, value]) => {
      let next = value;
      if (typeof value === 'function') next = forwarderAt([...path, name]);
      else if (isRecord(value) && path.length + 1 < FORWARDED_LEVELS) next = replaced(value, [...path, name]);
      isChanged ||= next !== value;
      return [name, next];
    });
    return isChanged ? Object.fromEntries(entries) : record;
  };

  return {
    /** Remembers the newest props, whose functions the steady ones call. */
    remember: (props: object): void => { latest = props; },
    /** Gives the props with steady functions. */
    steadied: <T extends object>(props: T): T => replaced(props as Record<string, unknown>, []) as T,
  };
}

/**
 * Gives the props with every function replaced by one that is the same on every render and calls
 * the newest function in that place. Only for functions called on events, never while rendering.
 *
 * @param {T} props - The props as built in this render.
 * @returns {T} The same data with steady functions.
 */
export function useForwardedCallbacks<T extends object>(props: T): T {
  const [forwarders] = useState(createForwarders);
  useLayoutEffect(() => {
    forwarders.remember(props);
  });
  return forwarders.steadied(props);
}
