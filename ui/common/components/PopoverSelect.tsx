/**
 * @fileoverview PopoverSelect: the shared single-choice picker. Its menu is drawn in a portal on
 * `document.body` with fixed position, so no panel can hide or clip it. It is a button that opens a small
 * menu of `{id, label, detail?}` entries and reports the id that was picked. It is our own popover,
 * not a native select, so it follows the app's dark theme. Any list can use it. Give it
 * `emptyLabel` to add a first entry that stands for "nothing picked" (it reports null), such as "Live".
 */

import React, { useCallback, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { useAnchoredMenu } from './useAnchoredMenu';
import './popoverSelect.css';

/** One choice the picker can offer. */
export interface PopoverSelectOption {
    /** The value passed to `onSelect` when this entry is picked. */
    id: string;
    /** The main text of the entry. */
    label: string;
    /** Smaller text after the label. Optional. */
    detail?: string;
    /** A tooltip that explains the choice. Optional. It also becomes the button's tooltip while the choice is picked. */
    title?: string;
    /**
     * A small heading the entry is listed under, such as "Nights". Entries in a row with the same
     * group share one heading. Optional; with no groups the menu has no headings.
     */
    group?: string;
}

export interface PopoverSelectProps {
    /** The name of the picker for screen readers and the tooltip, such as "Night" or "Camera". */
    label: string;
    /** The choices to offer, in the order to show them. */
    options: PopoverSelectOption[];
    /** The id of the picked choice, or null when the empty choice is picked. */
    selectedId: string | null;
    /** Called with the picked id, or null when the empty choice is picked. */
    onSelect: (id: string | null) => void;
    /**
     * The text of an extra first choice that means "nothing picked". Leave it out for a list
     * that always has a pick. It is also the button text while `selectedId` is null.
     */
    emptyLabel?: string;
    /** The heading the empty choice is listed under, when the menu has headings. Optional. */
    emptyGroup?: string;
    /** The button text when nothing is picked and there is no empty choice. Defaults to "Choose". */
    placeholder?: string;
    /** Extra class names for the outer element, for layout. */
    className?: string;
    /** True to dim the button and stop it opening the menu. */
    disabled?: boolean;
    /**
     * "regular" (the default) matches `.entry`; "compact" is a small button for toolbars, with a
     * compact menu (small text, tight rows) like the toolbars' other menus.
     */
    size?: 'regular' | 'compact';
    /** Where the menu opens: "below" (the default) or "above" the button, for pickers at the bottom of a panel. */
    placement?: 'below' | 'above';
    /** Makes the button and menu fill the width of the container. */
    fill?: boolean;
    /**
     * "default" is the bordered button. "title" draws the button as a panel heading (no border, the
     * heading's font size and weight), so the picked choice names the panel it sits in.
     */
    variant?: 'default' | 'title';
}

/**
 * Shows the picker: a button with the picked choice and a menu of choices.
 * The button names itself as "<label>: <picked text>". Escape closes the menu and puts
 * focus back on the button. A press outside closes it too. A picked id that is not in `options` is shown as the empty choice.
 *
 * @param props See {@link PopoverSelectProps}.
 * @returns The picker.
 */
export const PopoverSelect: React.FC<PopoverSelectProps> = ({
    label,
    options,
    selectedId,
    onSelect,
    emptyLabel,
    emptyGroup,
    placeholder = 'Choose',
    className = '',
    disabled = false,
    size = 'regular',
    placement = 'below',
    fill = false,
    variant = 'default',
}) => {
    const triggerRef = useRef<HTMLButtonElement>(null);
    const menuRef = useRef<HTMLDivElement>(null);
    const [isOpen, setIsOpen] = useState(false);
        const selectedOption = selectedId === null ? undefined : options.find((option) => option.id === selectedId);
    const selectedText = selectedOption ? selectedOption.label : (emptyLabel ?? placeholder);

    const close = useCallback(() => setIsOpen(false), []);

    const position = useAnchoredMenu(isOpen, triggerRef, menuRef, placement, close);

    const menu = isOpen && (
        <div
            ref={menuRef}
            className={`popover-select__menu${fill ? ' popover-select__menu--fill' : ''}${size === 'compact' ? ' popover-select__menu--compact' : ''}`}
            role="group"
            aria-label={label}
            style={{
                left: position?.left ?? 0,
                top: position?.top ?? 0,
                width: fill && position ? position.anchorWidth : undefined,
                visibility: position ? 'visible' : 'hidden',
            }}
            onKeyDown={(event) => {
                if (event.key === 'Escape') {
                    close();
                    triggerRef.current?.focus();
                }
            }}
        >
            {emptyLabel !== undefined && emptyGroup && (
                <div className="popover-select__group" aria-hidden="true">{emptyGroup}</div>
            )}
            {emptyLabel !== undefined && (
                <button
                    type="button"
                    className={`popover-select__option${selectedId === null ? ' popover-select__option--selected' : ''}`}
                    aria-pressed={selectedId === null}
                    onClick={() => { onSelect(null); close(); }}
                >
                    {emptyLabel}
                </button>
            )}
            {options.map((option, index) => {
                // A heading goes before the first entry of each group.
                const previousGroup = index === 0
                    ? (emptyLabel !== undefined ? emptyGroup : undefined)
                    : options[index - 1].group;
                const heading = option.group && option.group !== previousGroup ? option.group : null;
                return (
                <React.Fragment key={option.id}>
                {heading && <div className="popover-select__group" aria-hidden="true">{heading}</div>}
                <button
                    type="button"
                    className={`popover-select__option${selectedId === option.id ? ' popover-select__option--selected' : ''}`}
                    aria-pressed={selectedId === option.id}
                    title={option.title}
                    onClick={() => { onSelect(option.id); close(); }}
                >
                    <span>{option.label}</span>
                    {option.detail && (
                        <span className="popover-select__detail" title={option.detail}>{option.detail}</span>
                    )}
                </button>
                </React.Fragment>
                );
            })}
        </div>
    );

    return (
        <div className={`popover-select${size === 'compact' ? ' popover-select--compact' : ''}${placement === 'above' ? ' popover-select--above' : ''}${fill ? ' popover-select--fill' : ''}${variant === 'title' ? ' popover-select--title' : ''} ${className}`.trim()}>
            <div className="popover-select__popover-container">
                <button
                    ref={triggerRef}
                    type="button"
                    onClick={() => setIsOpen((previous) => !previous)}
                    className={`popover-select__button${isOpen ? ' popover-select__button--active' : ''}`}
                    aria-haspopup="true"
                    aria-expanded={isOpen}
                    disabled={disabled}
                    aria-label={`${label}: ${selectedText}`}
                    title={selectedOption?.title ?? label}
                >
                    <span>{selectedText}</span>
                    <span className="popover-select__chevron" aria-hidden="true">{isOpen ? '▲' : '▼'}</span>
                </button>
            </div>
            {menu && createPortal(menu, document.body)}
        </div>
    );
};
