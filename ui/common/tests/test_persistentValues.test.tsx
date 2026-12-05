/**
 * @file test_persistentValues.test.tsx
 * @description Tests the saved states in `usePersistentFlag.ts`: a number kept inside its range,
 * a default when nothing usable is saved, and a text that can be set to nothing.
 */
import { act, renderHook } from '@testing-library/react';
import { beforeEach, describe, expect, it } from 'vitest';
import { usePersistentNumber, usePersistentText } from '../hooks/usePersistentFlag';

describe('usePersistentNumber', () => {
    beforeEach(() => localStorage.clear());

    /** Nothing saved, or text that is not a number, gives the default. */
    it('starts at the default when nothing usable is saved', () => {
        expect(renderHook(() => usePersistentNumber('test:opacity', 0.8)).result.current[0]).toBe(0.8);
        localStorage.setItem('test:opacity', 'half');
        expect(renderHook(() => usePersistentNumber('test:opacity', 0.8)).result.current[0]).toBe(0.8);
    });

    /** A set value is kept inside the range and saved; the next start reads it back. */
    it('keeps a set value inside the range and saves it', () => {
        const { result } = renderHook(() => usePersistentNumber('test:opacity', 0.8, { min: 0.05, max: 1 }));
        act(() => result.current[1](0));
        expect(result.current[0]).toBe(0.05);
        expect(localStorage.getItem('test:opacity')).toBe('0.05');
        act(() => result.current[1](0.4));
        expect(renderHook(() => usePersistentNumber('test:opacity', 0.8, { min: 0.05, max: 1 })).result.current[0]).toBe(0.4);
    });

    /** A saved value outside the range is brought inside it. */
    it('keeps a saved value inside the range', () => {
        localStorage.setItem('test:opacity', '7');
        expect(renderHook(() => usePersistentNumber('test:opacity', 0.8, { max: 1 })).result.current[0]).toBe(1);
    });
});

describe('usePersistentText', () => {
    beforeEach(() => {
        localStorage.clear();
    });

    /** A saved text is read back, a new one is saved, and setting nothing forgets it. */
    it('reads the saved text, saves a new one and forgets it when set to nothing', () => {
        localStorage.setItem('new:star', 'Vega');
        const { result } = renderHook(() => usePersistentText('new:star', null));
        expect(result.current[0]).toBe('Vega');
        act(() => result.current[1]('Deneb'));
        expect(localStorage.getItem('new:star')).toBe('Deneb');
        act(() => result.current[1](null));
        expect(result.current[0]).toBeNull();
        expect(localStorage.getItem('new:star')).toBeNull();
    });
});
