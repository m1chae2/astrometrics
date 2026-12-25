/**
 * @fileoverview Badge: a small tinted label. One component gives every badge in the app the same
 * fill, edge, corners and text size; the tone only picks the color.
 */

import React from 'react';
import { Button } from './Button';
import './Badge.css';

/** The color of a badge. `ok` is green, `warning` amber, `error` red, `info` and `accent` blue. */
export type BadgeTone = 'ok' | 'warning' | 'error' | 'info' | 'neutral' | 'accent' | 'purple';

export interface BadgeProps extends Omit<React.HTMLAttributes<HTMLSpanElement>, 'onClick' | 'title'> {
    /** The color. Leave it out for neutral grey. */
    tone?: BadgeTone;
    /** An icon drawn before the text, so the tone is not the only sign. It should carry `aria-hidden`. */
    icon?: React.ReactNode;
    /** Makes the badge a button that opens something. Without it the badge is plain text. */
    onClick?: React.MouseEventHandler<HTMLButtonElement>;
    /** Draws the edge dashed or dotted, for readers who cannot tell the tints apart. */
    edge?: 'solid' | 'dashed' | 'dotted';
    /** Draws the tint over a solid dark base, so what is behind the badge (such as stars) does not show through. */
    opaque?: boolean;
    /** `plain` draws no box: no fill and no edge, only the icon and the text (for a quiet key or count row). */
    appearance?: 'tinted' | 'plain';
    /** With `appearance="plain"`, a number or word shown after the text, bright and bold like a Status Header reading. */
    value?: React.ReactNode;
    /** With `onClick`, makes the badge a toggle: `true` draws it pressed (on) and the button says so to screen readers. */
    pressed?: boolean;
    /** With `onClick`, turns the badge off: it keeps its place, greyed, and cannot be pressed. */
    disabled?: boolean;
    /** The text of the badge. */
    children?: React.ReactNode;
}

/**
 * Shows a badge. With `onClick` it is a native button, so it keeps keyboard access.
 * @param props See {@link BadgeProps}. Other props go to the element.
 * @return The badge element.
 */
export const Badge: React.FC<BadgeProps> = ({
    tone = 'neutral', icon, onClick, edge = 'solid', opaque = false, appearance = 'tinted', value, pressed, className = '', children, ...elementProps
}) => {
    const classes = [
        'badge', `badge--${tone}`,
        edge !== 'solid' ? `badge--${edge}` : '',
        opaque ? 'badge--opaque' : '',
        appearance === 'plain' ? 'badge--plain' : '',
        onClick ? 'badge--clickable' : '',
        onClick && pressed ? 'badge--pressed' : '',
        className,
    ].filter(Boolean).join(' ');
    const content = (
        <>
            {icon}
            {value === undefined ? children : (
                <>
                    <span className="badge__label">{children}</span>
                    <span className="badge__value">{value}</span>
                </>
            )}
        </>
    );
    if (onClick) {
        return (
            <Button
                {...(elementProps as React.ButtonHTMLAttributes<HTMLButtonElement>)}
                variant="ghost"
                aria-pressed={pressed}
                className={classes}
                onClick={onClick}
            >
                {content}
            </Button>
        );
    }
    return <span {...elementProps} className={classes}>{content}</span>;
};
