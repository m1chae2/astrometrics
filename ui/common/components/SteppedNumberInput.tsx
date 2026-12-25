/**
 * @fileoverview SteppedNumberInput: a number field whose arrows, and the Up and Down keys, go through a
 * list of common values instead of adding one fixed amount. Any other value can still be typed. It is
 * reached through the `steps` prop of NumberInput and looks like every other number field.
 */

import React, { useEffect, useRef } from 'react';
import { TextInput, TextInputProps } from './TextInput';

/** How wide the arrows are drawn, in pixels (the spinner rule in styles/index.css). */
const ARROWS_WIDTH_PX = 14;
/** What one notch of the mouse wheel adds or takes off, as it does without a list. */
const WHEEL_STEP = 0.1;

/**
 * Finds the value an arrow goes to.
 * @param steps The common values, smallest first.
 * @param value The text in the field.
 * @param direction 1 for up, -1 for down.
 * @return The next value of the list; the first for an empty or invalid field; the value itself past
 * either end.
 */
export function steppedValue(steps: readonly number[], value: string, direction: 1 | -1): number {
    const current = value.trim() === '' ? Number.NaN : Number(value);
    if (!Number.isFinite(current)) return steps[0];
    const next = direction > 0
        ? steps.find((step) => step > current)
        : [...steps].reverse().find((step) => step < current);
    return next ?? current;
}

/** Puts a value into the field as typing would, so the owner's onChange hears of it. */
function enter(input: HTMLInputElement, value: number): void {
    const text = String(value);
    if (text === input.value) return;
    const setValue = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!;
    setValue.call(input, text);
    input.dispatchEvent(new Event('input', { bubbles: true }));
}

export type SteppedNumberInputProps = Omit<TextInputProps, 'type' | 'step'> & {
    /** The values the arrows go through, smallest first. */
    steps: readonly number[];
};

/**
 * A number field that steps through a list.
 * @param props See {@link SteppedNumberInputProps}. All other props go to the native input.
 * @return The input element.
 */
export const SteppedNumberInput = React.forwardRef<HTMLInputElement, SteppedNumberInputProps>(({
    steps, onKeyDown, onMouseDown, ...props
}, ref) => {
    const field = useRef<HTMLInputElement | null>(null);
    // The wheel keeps its small steps. Its own listener, because React's cannot stop the page's.
    useEffect(() => {
        const input = field.current;
        if (!input) return undefined;
        /** Adds or takes off a little while the field has the focus. */
        const handleWheel = (event: WheelEvent) => {
            if (document.activeElement !== input || input.disabled || event.deltaY === 0) return;
            event.preventDefault();
            const next = (Number(input.value) || 0) + (event.deltaY < 0 ? WHEEL_STEP : -WHEEL_STEP);
            enter(input, Math.max(Number(input.min) || 0, Number(next.toFixed(3))));
        };
        input.addEventListener('wheel', handleWheel, { passive: false });
        return () => input.removeEventListener('wheel', handleWheel);
    }, []);

    /** Goes through the list instead of the browser's own step. */
    const handleKeyDown = (event: React.KeyboardEvent<HTMLInputElement>) => {
        onKeyDown?.(event);
        if (event.defaultPrevented || (event.key !== 'ArrowUp' && event.key !== 'ArrowDown')) return;
        event.preventDefault();
        enter(event.currentTarget, steppedValue(steps, event.currentTarget.value, event.key === 'ArrowUp' ? 1 : -1));
    };

    /** A press on the arrows: the upper half goes up, the lower half down. */
    const handleMouseDown = (event: React.MouseEvent<HTMLInputElement>) => {
        onMouseDown?.(event);
        const input = event.currentTarget;
        if (event.defaultPrevented || event.button !== 0 || input.disabled) return;
        const box = input.getBoundingClientRect();
        const right = box.width - (parseFloat(getComputedStyle(input).paddingRight) || 0) - 1;
        const x = event.clientX - box.left;
        if (x < right - ARROWS_WIDTH_PX || x > right) return;
        event.preventDefault();
        input.focus();
        enter(input, steppedValue(steps, input.value, event.clientY - box.top < box.height / 2 ? 1 : -1));
    };

    /** Keeps the element for the wheel, and hands it to the owner too. */
    const keep = (input: HTMLInputElement | null) => {
        field.current = input;
        if (typeof ref === 'function') ref(input);
        else if (ref) ref.current = input;
    };

    return (
        // "any" keeps a typed value such as 0.05 valid: there is no step it has to fit.
        <TextInput {...props} ref={keep} type="number" step="any" onKeyDown={handleKeyDown} onMouseDown={handleMouseDown} />
    );
});
SteppedNumberInput.displayName = 'SteppedNumberInput';
