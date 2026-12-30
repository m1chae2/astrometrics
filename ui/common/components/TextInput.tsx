/**
 * @fileoverview TextInput: the one text entry field of the app. Every text, password and
 * search field uses it, so every field has the same height, edge, focus ring and corners. With
 * `multiline` it holds several lines of text, such as a note, and looks the same.
 */

import React from 'react';
import './TextInput.css';

/** How wide a field is. `short` is 80px, `fill` takes the free space in a row, `full` is 100% of its container. */
export type TextInputWidth = 'full' | 'short' | 'fill';

/** How tall a field is. `small` is the 24px height of a small Button, for panel headers and toolbars. */
export type TextInputSize = 'small';

export interface TextInputProps extends Omit<React.InputHTMLAttributes<HTMLInputElement>, 'type' | 'size' | 'title'> {
    /** The kind of field. Defaults to plain text. Use NumberInput for numbers. */
    type?: 'text' | 'password' | 'search' | 'number' | 'time';
    /** The width of the field. Leave it out for 100% of the container. */
    width?: TextInputWidth;
    /** Centers the text, which suits a short numeric field. */
    centered?: boolean;
    /** Leave it out for the regular 38px field. `small` matches a small Button and a compact PopoverSelect. */
    size?: TextInputSize;
    /** Leave it out: a single line. {@link MultilineTextInputProps} is the field of several lines. */
    multiline?: false;
}

/** The field of several lines: a native textarea, `rows` lines tall, that wraps its text. */
export interface MultilineTextInputProps extends Omit<React.TextareaHTMLAttributes<HTMLTextAreaElement>, 'title'> {
    multiline: true;
    /** The width of the field. Leave it out for 100% of the container. */
    width?: TextInputWidth;
    /** Small text with no frame until the pointer or the focus is on it. */
    quiet?: boolean;
    /** As tall as its text: one line at least, six at most, then it scrolls. */
    autoHeight?: boolean;
}

/** TextInput takes a ref to an input, or with `multiline` to a textarea. */
interface TextInputComponent {
    (props: TextInputProps & React.RefAttributes<HTMLInputElement>): React.ReactElement;
    (props: MultilineTextInputProps & React.RefAttributes<HTMLTextAreaElement>): React.ReactElement;
    displayName?: string;
}

/**
 * Builds the class list of an entry field.
 * @param width The width modifier, if any.
 * @param centered True to center the text.
 * @param size The size modifier, if any.
 * @param className Extra layout classes from the caller.
 * @return The class names, joined by spaces.
 */
export function entryClassName(width: TextInputWidth | undefined, centered: boolean | undefined, className?: string, size?: TextInputSize): string {
    return [
        'entry',
        width === 'short' ? 'entry--short' : '',
        width === 'fill' ? 'entry--fill' : '',
        centered ? 'entry--centered' : '',
        size === 'small' ? 'entry--small' : '',
        className ?? '',
    ].filter(Boolean).join(' ');
}

/**
 * A text field. It is a native input or textarea, so labels, `aria-label`, focus and `disabled` work as usual.
 * Pass a layout-only `className` when the field needs a position; colors and sizes come from the component.
 * @param props See {@link TextInputProps} and {@link MultilineTextInputProps}. All other props go to the
 *     native element.
 * @return The input or textarea element.
 */
export const TextInput = React.forwardRef<
    HTMLInputElement | HTMLTextAreaElement, TextInputProps | MultilineTextInputProps
>((props, ref) => {
    if (props.multiline) {
        const { multiline: _multiline, width, quiet, autoHeight, className, ...nativeProps } = props;
        const variants = ['entry--multiline', quiet ? 'entry--quiet' : '', autoHeight ? 'entry--auto-height' : ''];
        return (
            <textarea
                {...nativeProps}
                ref={ref as React.Ref<HTMLTextAreaElement>}
                className={entryClassName(width, false, [...variants, className].filter(Boolean).join(' '))}
            />
        );
    }
    const { multiline: _multiline, type = 'text', width, centered, size, className, ...nativeProps } = props;
    return (
        <input
            {...nativeProps}
            ref={ref as React.Ref<HTMLInputElement>}
            type={type}
            className={entryClassName(width, centered, className, size)}
        />
    );
}) as unknown as TextInputComponent;
TextInput.displayName = 'TextInput';
