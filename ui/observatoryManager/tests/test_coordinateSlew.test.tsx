/**
 * @fileoverview Tests for the slew to coordinates on the Manual tab: the ways a coordinate may be written, the
 * button that stays off for a place that is not on the sky, and the hours and degrees it sends.
 */

import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { CoordinateSlew } from '../panels/CoordinateSlew';
import { parseSexagesimal } from '../sexagesimal';

/**
 * Renders the form and types the two coordinates.
 * @param ra The text of the RA box.
 * @param dec The text of the Dec box.
 * @param disabled Whether the app may not command the mount.
 * @return The slew spy and the button.
 */
function typePlace(ra: string, dec: string, disabled = false) {
    const onSlew = vi.fn().mockResolvedValue(true);
    render(<CoordinateSlew disabled={disabled} onSlew={onSlew} />);
    fireEvent.change(screen.getByLabelText('RA'), { target: { value: ra } });
    fireEvent.change(screen.getByLabelText('Dec'), { target: { value: dec } });
    return { onSlew, button: screen.getByRole('button', { name: 'Slew to Coordinates' }) as HTMLButtonElement };
}

describe('parseSexagesimal', () => {
    /** Units, colons, spaces and plain decimals all read as the same kind of number. */
    it.each([
        ['16h 41m 41s', 16 + 41 / 60 + 41 / 3600],
        ['16:41:41', 16 + 41 / 60 + 41 / 3600],
        ['16 41.7', 16 + 41.7 / 60],
        ['16.695', 16.695],
        ['+36° 27′ 41″', 36 + 27 / 60 + 41 / 3600],
        ['-4° 43′ 1.46″', -(4 + 43 / 60 + 1.46 / 3600)],
        // The minus sign counts although the degrees are zero.
        ['-0° 30′ 0″', -0.5],
    ])('reads %s', (text, expected) => {
        expect(parseSexagesimal(text)).toBeCloseTo(expected, 9);
    });

    /** Text that is not a coordinate is refused, including 60 or more minutes. */
    it.each(['abc', '', '16 75 0'])('refuses "%s"', (text) => {
        expect(parseSexagesimal(text)).toBeNull();
    });
});

describe('CoordinateSlew', () => {
    /** The mount is sent the right ascension in hours and the declination in degrees. */
    it('sends hours and degrees', async () => {
        const { onSlew, button } = typePlace('16h 30m', '-0° 30′ 0″');
        expect(button.disabled).toBe(false);
        await act(async () => { fireEvent.click(button); });
        expect(onSlew).toHaveBeenCalledTimes(1);
        expect(onSlew).toHaveBeenCalledWith(16.5, -0.5);
    });

    /** The button stays off for a place that is not on the sky, and while the mount may not be commanded. */
    it.each([
        ['', '', false],
        ['16', 'abc', false],
        ['24', '10', false],
        ['25 0 0', '10', false],
        ['-1', '10', false],
        ['16', '90.5', false],
        ['16', '-91', false],
        ['16', '10', true],
    ])('keeps the button off for RA "%s", Dec "%s" (commands off: %s)', (ra, dec, disabled) => {
        const { onSlew, button } = typePlace(ra, dec, disabled);
        expect(button.disabled).toBe(true);
        fireEvent.submit(button.closest('form') as HTMLFormElement);
        expect(onSlew).not.toHaveBeenCalled();
    });
});
