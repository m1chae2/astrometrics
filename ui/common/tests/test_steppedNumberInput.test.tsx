/**
 * @file test_steppedNumberInput.test.tsx
 * @description Tests of the number field whose arrows go through common values.
 */
import React, { useState } from 'react';
import { describe, expect, it } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { NumberInput } from '../components/NumberInput';
import { steppedValue } from '../components/SteppedNumberInput';

const STEPS = [0.1, 1, 30, 60, 600];

/** A field that keeps what it is given, as a screen does. */
const Field: React.FC<{ start: string }> = ({ start }) => {
    const [value, setValue] = useState(start);
    return <NumberInput aria-label="Exposure" min="0" steps={STEPS} value={value} onChange={(e) => setValue(e.target.value)} />;
};

/** Shows the field and gives the input. */
const show = (start: string) => {
    render(<Field start={start} />);
    return screen.getByRole('spinbutton', { name: 'Exposure' }) as HTMLInputElement;
};

describe('stepped number field', () => {
    it.each([
        ['45', 1, 60], ['45', -1, 30], ['30', 1, 60], ['600', 1, 600], ['900', 1, 900], ['900', -1, 600],
        ['0.1', -1, 0.1], ['0.05', -1, 0.05], ['0.05', 1, 0.1], ['', 1, 0.1], ['', -1, 0.1], ['abc', -1, 0.1],
    ] as const)('from "%s" goes %i to %s', (value, direction, expected) => {
        expect(steppedValue(STEPS, value, direction)).toBe(expected);
    });

    it('steps with the Up and Down keys and keeps a typed value valid', () => {
        const input = show('45');
        fireEvent.keyDown(input, { key: 'ArrowUp' });
        expect(input.value).toBe('60');
        fireEvent.keyDown(input, { key: 'ArrowDown' });
        expect(input.value).toBe('30');
        fireEvent.change(input, { target: { value: '0.05' } });
        expect(input.validity.valid).toBe(true);
        expect(input).toHaveAttribute('step', 'any');
    });

    it('steps with a press on the upper or lower half of the arrows, and not elsewhere', () => {
        const input = show('45');
        input.getBoundingClientRect = () => ({ left: 0, top: 0, width: 80, height: 36 }) as DOMRect;
        fireEvent.mouseDown(input, { button: 0, clientX: 20, clientY: 5 });
        expect(input.value).toBe('45');
        fireEvent.mouseDown(input, { button: 0, clientX: 72, clientY: 5 });
        expect(input.value).toBe('60');
        fireEvent.mouseDown(input, { button: 0, clientX: 72, clientY: 30 });
        expect(input.value).toBe('30');
    });

    it('keeps the small steps of the mouse wheel while the field has the focus', () => {
        const input = show('1');
        fireEvent.wheel(input, { deltaY: -100 });
        expect(input.value).toBe('1');
        input.focus();
        fireEvent.wheel(input, { deltaY: -100 });
        expect(input.value).toBe('1.1');
    });
});
