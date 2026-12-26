/**
 * @fileoverview Button: the one button of the app. Every screen uses it, so every button has the
 * same look, the same sizes and the same keyboard and screen-reader behavior.
 */

import React, { useEffect, useRef, useState } from 'react';
import './Button.css';

/**
 * The fill of a button. `default` is the plain blue button; `ghost` has no fill; `heading` is a section's
 * heading line that opens and closes it, and does not look like a button.
 */
export type ButtonVariant = 'default' | 'primary' | 'secondary' | 'danger' | 'ghost' | 'heading';

/**
 * The size of a button. `regular` is 36px tall, `small` is 24px tall, `square` is a 36px icon button.
 * `compact` is as tall as a regular one with small text on one line, for buttons that share a narrow row.
 */
export type ButtonSize = 'regular' | 'small' | 'square' | 'compact';

/** The longest a button stays white for a command whose state never follows, in milliseconds. */
export const PENDING_ACTION_TIMEOUT_MS = 15000;

/** Work shorter than this shows nothing, so a tab or a menu button does not flash, in milliseconds. */
export const PENDING_SHOW_DELAY_MS = 100;

export interface ButtonProps extends Omit<React.ButtonHTMLAttributes<HTMLButtonElement>, 'title' | 'onClick'> {
    /**
     * Run on a click. When it starts a command, give back the command's promise: the button stays white
     * until it settles. A promise that gives `false` or fails is a refusal. With `pressed`, the button
     * also stays white until `pressed` follows, for at most {@link PENDING_ACTION_TIMEOUT_MS}.
     */
    onClick?: (event: React.MouseEvent<HTMLButtonElement>) => unknown;
    /** For a command that takes minutes: the longest the button stays white for it, in milliseconds. */
    pendingLimitMs?: number;
    /** A stop button: a click while it is white goes out again. */
    repeatable?: boolean;
    /** The fill. Leave it out for the plain blue button. */
    variant?: ButtonVariant;
    /** The size. Leave it out for the regular size. */
    size?: ButtonSize;
    /** Draws the button as switched on, without saying anything to screen readers. */
    active?: boolean;
    /**
     * For a button that switches something on or off: true while it is on. Sets `aria-pressed`
     * and draws the button as switched on.
     */
    pressed?: boolean;
    /** Makes the button fill the width of its container. */
    fullWidth?: boolean;
    /** Sizes the button to its text instead of the container width, and keeps the text on one line. */
    fit?: boolean;
    /** Cuts a long label short with an ellipsis. */
    truncate?: boolean;
    /** Marks a hardware command button (telescope, guiding, INDI): sized to share a row. */
    control?: boolean;
    /**
     * Draws the button white, as for a command under way, and sets `aria-busy`. Only for what a click
     * does not explain, such as a form sent with Enter: a click's own command is followed by itself.
     */
    pending?: boolean;
}

/**
 * Builds the class list of a button from its props.
 * @param props The variant, size and state flags.
 * @return The class names, joined by spaces.
 */
export function buttonClassName({
    variant = 'default', size = 'regular', active = false, fullWidth = false, control = false,
    pending = false, fit = false, truncate = false, className = '',
}: Pick<ButtonProps, 'variant' | 'size' | 'active' | 'fullWidth' | 'control' | 'pending' | 'fit' | 'truncate' | 'className'>): string {
    const classes: string[] = [];
    if (variant === 'heading') {
        classes.push('btn-heading');
    } else if (variant === 'ghost') {
        classes.push('btn-ghost');
        if (pending) classes.push('btn-ghost--pending');
        if (size === 'square') classes.push('btn-ghost--square');
        if (active) classes.push('btn-ghost--active');
    } else {
        classes.push('btn');
        if (variant !== 'default') classes.push(`btn--${variant}`);
        if (size === 'small') classes.push('btn--tiny');
        if (size === 'square') classes.push('btn--square');
        if (size === 'compact') classes.push('btn--compact');
        if (control) classes.push('btn--control');
        if (active) classes.push('btn--active');
        if (fullWidth) classes.push('btn--full-width');
        if (pending) classes.push('btn--pending');
        if (fit) classes.push('btn--fit');
        if (truncate) classes.push('btn--truncate');
    }
    if (className) classes.push(className);
    return classes.join(' ');
}

/** A click whose command is not yet applied. */
interface Waiting {
    /** Counts the clicks, so each gets its own time limit. */
    click: number;
    /** `pressed` when the button was clicked. */
    pressedThen: boolean | undefined;
    /** Whether the command's promise has settled, or there was none. */
    isSettled: boolean;
}

/**
 * Follows the command a click starts, from the click until it is applied.
 * @param pressed The button's `pressed`.
 * @param limitMs The longest to wait.
 * @return Whether it is still under way, whether that is long enough to show, and how to follow a click.
 */
function useClickCommand(pressed: boolean | undefined, limitMs: number) {
    const [waiting, setWaiting] = useState<Waiting | null>(null);
    const [shownClick, setShownClick] = useState(0);
    const clicks = useRef(0);

    // An on/off button is done once `pressed` changes, which is the state having followed. One that was
    // not on waits for that; any other is done when its promise settles.
    const isDone = waiting !== null && (
        pressed !== waiting.pressedThen || (waiting.isSettled && waiting.pressedThen !== false)
    );
    // Forgotten at once, so a state that changes back later does not turn the button white again.
    if (isDone) setWaiting(null);
    const isWaiting = waiting !== null && !isDone;
    const click = waiting?.click;

    useEffect(() => {
        if (click === undefined) return undefined;
        const show = setTimeout(() => setShownClick(click), PENDING_SHOW_DELAY_MS);
        const give = setTimeout(() => setWaiting((now) => (now?.click === click ? null : now)), limitMs);
        return () => {
            clearTimeout(show);
            clearTimeout(give);
        };
    }, [click, limitMs]);

    /**
     * Starts following what a click gave back.
     * @param result What `onClick` returned.
     */
    const follow = (result: unknown) => {
        const isPromise = typeof (result as PromiseLike<unknown> | undefined)?.then === 'function';
        // Nothing to follow: no promise, and no on/off state that has yet to come.
        if (result === false || (!isPromise && pressed !== false)) return;
        clicks.current += 1;
        const mine = clicks.current;
        setWaiting({ click: mine, pressedThen: pressed, isSettled: !isPromise });
        if (!isPromise) return;
        const end = (isRefused: boolean) => setWaiting((now) => {
            if (now?.click !== mine) return now;
            return isRefused ? null : { ...now, isSettled: true };
        });
        // The failure itself is told by whoever made the call; here it only ends the wait.
        (result as PromiseLike<unknown>).then((value) => end(value === false), () => end(true));
    };

    // A state to follow takes a while, so it shows at once; other work shows only when it is not quick.
    const isShown = isWaiting && (waiting.pressedThen === false || shownClick === click);
    return { isWaiting, isShown, follow };
}

/**
 * A button. It is a native button, so it keeps keyboard focus, Enter and Space, and `disabled`.
 * It defaults to `type="button"`, so inside a form it does not submit; pass `type="submit"` when it should.
 *
 * A button whose click starts a command turns white until the command is applied, and takes no second
 * click meanwhile (see `onClick`, `repeatable` and `pending`).
 * @param props See {@link ButtonProps}. All other props go to the native button.
 * @return The button element.
 */
export const Button = React.forwardRef<HTMLButtonElement, ButtonProps>(({
    variant, size, active, pressed, fullWidth, control, pending, fit, truncate, className, repeatable = false,
    pendingLimitMs = PENDING_ACTION_TIMEOUT_MS,
    onClick, type = 'button', ...nativeProps
}, ref) => {
    const { isWaiting, isShown, follow } = useClickCommand(pressed, pendingLimitMs);
    const isWhite = !!pending || isShown;

    /**
     * Runs the click, unless its command is still under way.
     * @param event The click.
     */
    const handleClick = (event: React.MouseEvent<HTMLButtonElement>) => {
        if ((isWaiting || pending) && !repeatable) {
            event.preventDefault();
            return;
        }
        follow(onClick?.(event));
    };

    return (
        <button
            {...nativeProps}
            ref={ref}
            type={type}
            onClick={handleClick}
            className={[
                buttonClassName({
                    variant, size, active: active || pressed === true, fullWidth, control, pending: isWhite, fit,
                    truncate, className,
                }),
                isWhite && repeatable ? 'btn--repeatable' : '',
            ].filter(Boolean).join(' ')}
            aria-pressed={pressed === undefined ? nativeProps['aria-pressed'] : pressed}
            aria-busy={isWhite ? true : nativeProps['aria-busy']}
        />
    );
});
Button.displayName = 'Button';
