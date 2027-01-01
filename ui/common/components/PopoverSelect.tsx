/**
 * @fileoverview PopoverSelect: the shared single-choice picker. Its menu is drawn in a portal on
 * `document.body` with fixed position, so no panel can hide or clip it. It is a button that opens a small
 * menu of `{id, label, detail?}` entries and reports the id that was picked. It is our own popover,
 * not a native select, so it follows the app's dark theme. Any list can use it. Give it
 * `emptyLabel` to add a first entry that stands for "nothing picked" (it reports null), such as "Live".
 * Give it `searchable` for a long list: the menu then starts with a box that narrows the list as you type.
 */

import React, { useCallback, useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { useAnchoredMenu } from './useAnchoredMenu';
import { PopoverHeading, PopoverMenu, PopoverOption, PopoverOptionDetail } from './Popover';
import { TextInput } from './TextInput';
import './popoverSelect.css';

/** One choice the picker can offer. */
export interface PopoverSelectOption {
    /** The value passed to `onSelect` when this entry is picked. */
    id: string;
    /** The main text of the entry. */
    label: string;
    /** Smaller text after the label. Optional. */
    detail?: string;
    /**
     * A small heading the entry is listed under, such as "Nights". Entries in a row with the same
     * group share one heading. Optional; with no groups the menu has no headings.
     */
    group?: string;
}

export interface PopoverSelectProps {
    /** The name of the picker for screen readers, such as "Night" or "Camera". */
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
    /** At most as wide as its container: a long choice takes a second line. */
    wrap?: boolean;
    /**
     * Puts a search box at the top of the menu, for a long list. Typing keeps the choices whose text
     * contains what was typed; spaces, underscores and letter case are ignored. Enter picks the first one.
     */
    searchable?: boolean;
    /** Called when the menu opens or closes, for a caller that holds its choices still while it is open. */
    onOpenChange?: (isOpen: boolean) => void;
}

/**
 * Makes text comparable for the search box: no underscores or spaces, lower case.
 * @param text A label or what was typed.
 * @returns The comparable text.
 */
const searchKey = (text: string): string => text.replace(/[_\s]/g, '').toLowerCase();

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
    wrap = false,
    searchable = false,
    onOpenChange,
}) => {
    const triggerRef = useRef<HTMLButtonElement>(null);
    const menuRef = useRef<HTMLDivElement>(null);
    const [isOpen, setIsOpen] = useState(false);
    const searchRef = useRef<HTMLInputElement>(null);
    const [searchText, setSearchText] = useState('');
    const selectedOption = selectedId === null ? undefined : options.find((option) => option.id === selectedId);
    const selectedText = selectedOption ? selectedOption.label : (emptyLabel ?? placeholder);

    const close = useCallback(() => setIsOpen(false), []);
    useEffect(() => {
        onOpenChange?.(isOpen);
    }, [isOpen, onOpenChange]);
    // The search starts empty each time the menu closes.
    useEffect(() => {
        if (!isOpen) setSearchText('');
    }, [isOpen]);

    const position = useAnchoredMenu(isOpen, triggerRef, menuRef, placement, close);

    // The menu is hidden until it is placed, and a hidden box cannot take the focus.
    const isPlaced = position !== null;
    useEffect(() => {
        if (isPlaced) searchRef.current?.focus();
    }, [isPlaced]);

    /**
     * Reports a pick and closes the menu. After a search, the focus goes back to the button.
     * @param id The picked id, or null for the empty choice.
     */
    const pick = (id: string | null): void => {
        onSelect(id);
        close();
        if (searchable) triggerRef.current?.focus();
    };

    const shownOptions = searchText
        ? options.filter((option) => searchKey(option.label).includes(searchKey(searchText)))
        : options;
    const roomy = size !== 'compact';
    const choices = (
        <>
            {emptyLabel !== undefined && emptyGroup && <PopoverHeading roomy={roomy}>{emptyGroup}</PopoverHeading>}
            {emptyLabel !== undefined && (
                <PopoverOption
                    roomy={roomy}
                    selected={selectedId === null}
                    aria-pressed={selectedId === null}
                    onClick={() => pick(null)}
                >
                    {emptyLabel}
                </PopoverOption>
            )}
            {shownOptions.map((option, index) => {
                // A heading goes before the first entry of each group.
                const previousGroup = index === 0
                    ? (emptyLabel !== undefined ? emptyGroup : undefined)
                    : shownOptions[index - 1].group;
                const heading = option.group && option.group !== previousGroup ? option.group : null;
                return (
                    <React.Fragment key={option.id}>
                        {heading && <PopoverHeading roomy={roomy}>{heading}</PopoverHeading>}
                        <PopoverOption
                            roomy={roomy}
                            selected={selectedId === option.id}
                            aria-pressed={selectedId === option.id}
                            onClick={() => pick(option.id)}
                        >
                            <span>{option.label}</span>
                            {option.detail && <PopoverOptionDetail>{option.detail}</PopoverOptionDetail>}
                        </PopoverOption>
                    </React.Fragment>
                );
            })}
        </>
    );
    const menu = isOpen && (
        <PopoverMenu
            ref={menuRef}
            floating
            roomy={roomy}
            fill={fill}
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
            {searchable && (
                <TextInput
                    ref={searchRef}
                    type="search"
                    size="small"
                    aria-label={`Search ${label}`}
                    placeholder="Search"
                    value={searchText}
                    onChange={(event) => setSearchText(event.target.value)}
                    onKeyDown={(event) => {
                        if (event.key === 'Enter' && shownOptions[0]) {
                            event.preventDefault();
                            pick(shownOptions[0].id);
                        }
                    }}
                />
            )}
            {/* With a search box, the choices scroll under it. */}
            {searchable ? (
                <div className="popover-select__list">
                    {choices}
                    {shownOptions.length === 0 && <div className="popover-select__none">No match</div>}
                </div>
            ) : choices}
        </PopoverMenu>
    );

    return (
        <div className={`popover-select${size === 'compact' ? ' popover-select--compact' : ''}${placement === 'above' ? ' popover-select--above' : ''}${fill ? ' popover-select--fill' : ''}${wrap ? ' popover-select--wrap' : ''} ${className}`.trim()}>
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
                >
                    <span>{selectedText}</span>
                    <span className="popover-select__chevron" aria-hidden="true">{isOpen ? '▲' : '▼'}</span>
                </button>
            </div>
            {menu && createPortal(menu, document.body)}
        </div>
    );
};
