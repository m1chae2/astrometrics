import React, { useEffect, useRef, useState } from 'react';
import './popover.css';

export interface PopoverRenderProps {
    isOpen: boolean;
    toggle: () => void;
    close: () => void;
}

export interface PopoverProps {
    /** Renders the button (or other control) that opens/closes the popover. */
    trigger: (props: PopoverRenderProps) => React.ReactNode;
    /** Renders the popover's menu content. Only called while open. */
    children: (props: PopoverRenderProps) => React.ReactNode;
    className?: string;
}

/**
 * Wraps a trigger control and a dropdown menu with the open/close state and
 * click-outside-to-close behavior every bespoke toolbar popover in this app
 * was reimplementing on its own. Callers own all visual styling (className
 * on the container, plus whatever they render for the trigger and menu) --
 * this component only owns the open/closed mechanics.
 */
export const Popover: React.FC<PopoverProps> = ({ trigger, children, className = '' }) => {
    const [isOpen, setIsOpen] = useState(false);
    const containerRef = useRef<HTMLDivElement>(null);

    useEffect(() => {
        if (!isOpen) return;
        const handleClickOutside = (event: MouseEvent) => {
            if (containerRef.current && !containerRef.current.contains(event.target as Node)) {
                setIsOpen(false);
            }
        };
        document.addEventListener('mousedown', handleClickOutside);
        return () => document.removeEventListener('mousedown', handleClickOutside);
    }, [isOpen]);

    const renderProps: PopoverRenderProps = {
        isOpen,
        toggle: () => setIsOpen((prev) => !prev),
        close: () => setIsOpen(false),
    };

    return (
        <div className={`popover${className ? ` ${className}` : ''}`} ref={containerRef}>
            {trigger(renderProps)}
            {isOpen && children(renderProps)}
        </div>
    );
};

export interface PopoverMenuProps extends React.HTMLAttributes<HTMLDivElement> {
    /** Larger text and padding, the look of a regular-size PopoverSelect menu. Default: compact. */
    roomy?: boolean;
    /** Fixed position (a menu drawn in a portal; the caller sets top and left). Default: below its Popover. */
    floating?: boolean;
    /** No minimum width, for a menu sized to its button. */
    fill?: boolean;
    /** Grows to the window height below the button instead of the short list cap; use for a short menu that must not scroll. */
    tall?: boolean;
}

/**
 * The dropdown panel of a {@link Popover} or a PopoverSelect: one background, border, corners,
 * padding and shadow for every menu. Put headings, checkboxes, options and rows in it.
 * @param props See {@link PopoverMenuProps}; other props go to the div.
 * @return The panel element.
 */
export const PopoverMenu = React.forwardRef<HTMLDivElement, PopoverMenuProps>(({
    roomy = false, floating = false, fill = false, tall = false, className = '', ...divProps
}, ref) => (
    <div
        {...divProps}
        ref={ref}
        className={`popover__menu${roomy ? ' popover__menu--roomy' : ''}${floating ? ' popover__menu--floating' : ''}${fill ? ' popover__menu--fill' : ''}${tall ? ' popover__menu--tall' : ''}${className ? ` ${className}` : ''}`}
    />
));
PopoverMenu.displayName = 'PopoverMenu';

/**
 * A small uppercase heading over a group of rows in a {@link PopoverMenu}. A divider shows above it
 * unless it is first.
 * @param props The heading text, and `roomy` for the regular-size menu.
 * @return The heading element.
 */
export const PopoverHeading: React.FC<{ children: React.ReactNode; roomy?: boolean }> = ({ children, roomy = false }) => (
    <div className={`popover__heading${roomy ? ' popover__heading--roomy' : ''}`} aria-hidden="true">{children}</div>
);

export interface PopoverOptionProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
    /** Marks the current choice. */
    selected?: boolean;
    /** The larger text and padding of a regular-size PopoverSelect menu. */
    roomy?: boolean;
}

/**
 * A choice in a {@link PopoverMenu}: a button row that highlights on hover and when selected.
 * @param props See {@link PopoverOptionProps}; other props go to the button.
 * @return The button.
 */
export const PopoverOption: React.FC<PopoverOptionProps> = ({ selected = false, roomy = false, className = '', ...buttonProps }) => (
    <button
        type="button"
        {...buttonProps}
        className={`popover__option${roomy ? ' popover__option--roomy' : ''}${selected ? ' popover__option--selected' : ''}${className ? ` ${className}` : ''}`}
    />
);

/**
 * Secondary text at the end of a {@link PopoverOption}.
 * @param props The text and its tooltip.
 * @return The detail element.
 */
export const PopoverOptionDetail: React.FC<{ children: React.ReactNode; title?: string }> = ({ children, title }) => (
    <span className="popover__option-detail" title={title}>{children}</span>
);

/**
 * A row in a {@link PopoverMenu} that holds a control other than a checkbox, such as a labeled slider.
 * It takes the same text size and padding as the list rows.
 * @param props The row's children (a label, a control and optionally a value).
 * @return The row element (a label, so a click on the text reaches the control).
 */
export const PopoverRow: React.FC<{ children: React.ReactNode }> = ({ children }) => (
    <label className="popover__row">{children}</label>
);

/**
 * The value shown at the end of a {@link PopoverRow}, such as "60%".
 * @param props The value text.
 * @return The value element.
 */
export const PopoverRowValue: React.FC<{ children: React.ReactNode }> = ({ children }) => (
    <span className="popover__row-value">{children}</span>
);
