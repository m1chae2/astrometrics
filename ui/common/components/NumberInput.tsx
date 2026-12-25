/**
 * @fileoverview NumberInput: the one number field of the app. It is a TextInput of type number, so
 * it has the same look; `min`, `max` and `step` go to the native input.
 */

import React from 'react';
import { SteppedNumberInput } from './SteppedNumberInput';
import { TextInput, TextInputProps } from './TextInput';

export type NumberInputProps = Omit<TextInputProps, 'type'> & {
    /** Common values the arrows and the Up and Down keys go through, smallest first. `step` is then unused. */
    steps?: readonly number[];
};

/**
 * A number field with the app's spinner arrows.
 * @param props See {@link NumberInputProps}. All other props go to the native input.
 * @return The input element.
 */
export const NumberInput = React.forwardRef<HTMLInputElement, NumberInputProps>(({ steps, step, ...props }, ref) => (
    steps
        ? <SteppedNumberInput {...props} steps={steps} ref={ref} />
        : <TextInput {...props} step={step} ref={ref} type="number" />
));
NumberInput.displayName = 'NumberInput';
