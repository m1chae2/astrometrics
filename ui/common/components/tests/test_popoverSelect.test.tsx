/**
 * @file test_popoverSelect.test.tsx
 * @description Tests that PopoverSelect works for any list of choices: it names itself, shows a
 * placeholder, adds an empty choice only when asked, reports the picked id and shows detail text.
 */

import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import userEvent from '@testing-library/user-event';
import { render, screen, within } from '@testing-library/react';
import { PopoverSelect } from '../PopoverSelect';

const cameras = [
    { id: 'asi533', label: 'ASI533MM', detail: 'mono' },
    { id: 'nikon', label: 'Nikon Z6' },
];

describe('PopoverSelect', () => {
    /** With no empty label and nothing picked, the button shows the placeholder and the menu has only the options. */
    it('shows a placeholder and no empty choice by default', async () => {
        const user = userEvent.setup();
        render(<PopoverSelect label="Camera" options={cameras} selectedId={null} onSelect={() => undefined} />);
        const button = screen.getByRole('button', { name: 'Camera: Choose' });
        await user.click(button);
        const menu = screen.getByRole('group', { name: 'Camera' });
        expect(within(menu).getAllByRole('button').map((entry) => entry.textContent)).toEqual(['ASI533MMmono', 'Nikon Z6']);
    });

    /** A picked option is named on the button, and clicking another option reports its id and closes the menu. */
    it('reports the picked id', async () => {
        const user = userEvent.setup();
        const onSelect = vi.fn();
        render(<PopoverSelect label="Camera" options={cameras} selectedId="asi533" onSelect={onSelect} />);
        await user.click(screen.getByRole('button', { name: 'Camera: ASI533MM' }));
        await user.click(screen.getByRole('button', { name: 'Nikon Z6' }));
        expect(onSelect).toHaveBeenCalledWith('nikon');
        expect(screen.queryByRole('group', { name: 'Camera' })).toBeNull();
    });

    /** The empty label adds a first choice that reports null. */
    it('offers an empty choice that reports null when asked', async () => {
        const user = userEvent.setup();
        const onSelect = vi.fn();
        render(<PopoverSelect label="Camera" options={cameras} selectedId="nikon" onSelect={onSelect} emptyLabel="Any camera" />);
        await user.click(screen.getByRole('button', { name: 'Camera: Nikon Z6' }));
        await user.click(screen.getByRole('button', { name: 'Any camera' }));
        expect(onSelect).toHaveBeenCalledWith(null);
    });
});

describe('PopoverSelect options for tight places', () => {
    /** A disabled picker cannot be opened. */
    it('does not open when disabled', async () => {
        const user = userEvent.setup();
        render(<PopoverSelect label="Camera" options={cameras} selectedId="asi533" onSelect={() => undefined} disabled />);
        const button = screen.getByRole('button', { name: 'Camera: ASI533MM' });
        expect((button as HTMLButtonElement).disabled).toBe(true);
        await user.click(button);
        expect(screen.queryByRole('group', { name: 'Camera' })).toBeNull();
    });

    /** The compact size and the open-upward placement are class names on the outer element. */
    it('marks the compact size and the upward placement', () => {
        const { container } = render(
            <PopoverSelect label="Speed" options={cameras} selectedId="nikon" onSelect={() => undefined} size="compact" placement="above" />,
        );
        const outer = container.firstElementChild as HTMLElement;
        expect(outer.classList.contains('popover-select--compact')).toBe(true);
        expect(outer.classList.contains('popover-select--above')).toBe(true);
    });
});

describe('PopoverSelect menu placement', () => {
    /** The menu is drawn in document.body, not inside the picker, and is placed from the button's rectangle. */
    it('renders the menu in a portal on document.body, fixed under the button', async () => {
        const user = userEvent.setup();
        const { container } = render(<PopoverSelect label="Camera" options={cameras} selectedId="asi533" onSelect={() => undefined} />);
        const button = screen.getByRole('button', { name: 'Camera: ASI533MM' });
        button.getBoundingClientRect = () => ({ left: 40, right: 240, top: 100, bottom: 138, width: 200, height: 38, x: 40, y: 100, toJSON: () => ({}) });
        await user.click(button);
        const menu = screen.getByRole('group', { name: 'Camera' });
        expect(container.contains(menu)).toBe(false);
        expect(menu.parentElement).toBe(document.body);
        expect(menu.style.left).toBe('40px');
        expect(menu.style.top).toBe('146px');
    });

    /** A press outside the button and menu closes the menu. */
    it('closes on a press outside', async () => {
        const user = userEvent.setup();
        render(<PopoverSelect label="Camera" options={cameras} selectedId="asi533" onSelect={() => undefined} />);
        await user.click(screen.getByRole('button', { name: 'Camera: ASI533MM' }));
        await user.click(document.body);
        expect(screen.queryByRole('group', { name: 'Camera' })).toBeNull();
    });
});

describe('PopoverSelect compact menu', () => {
    /** A compact picker opens the compact menu, with one heading per group. */
    it('uses the compact menu and lists group headings', async () => {
        const user = userEvent.setup();
        render(
            <PopoverSelect
                label="Night"
                size="compact"
                emptyLabel="No Night Selected"
                emptyGroup="Selection"
                options={[
                    { id: 'all', label: 'All Nights', group: 'Selection' },
                    { id: 'n1', label: '2026-11-04', group: 'Nights' },
                    { id: 'n2', label: '2026-11-03', group: 'Nights' },
                ]}
                selectedId={null}
                onSelect={() => undefined}
            />,
        );
        await user.click(screen.getByRole('button', { name: 'Night: No Night Selected' }));
        const menu = screen.getByRole('group', { name: 'Night' });
        expect(menu.className).not.toContain('popover__menu--roomy');
        expect(Array.from(menu.children).map((child) => child.textContent)).toEqual([
            'Selection', 'No Night Selected', 'All Nights', 'Nights', '2026-11-04', '2026-11-03',
        ]);
    });

    /** A regular picker keeps the regular menu and has no headings without groups. */
    it('keeps the regular menu for a regular picker', async () => {
        const user = userEvent.setup();
        render(<PopoverSelect label="Camera" options={[{ id: 'a', label: 'A' }]} selectedId="a" onSelect={() => undefined} />);
        await user.click(screen.getByRole('button', { name: 'Camera: A' }));
        const menu = screen.getByRole('group', { name: 'Camera' });
        expect(menu.className).toContain('popover__menu--roomy');
        expect(menu.querySelector('.popover__heading')).toBeNull();
    });

    /** The search box takes the focus and narrows the list; spaces, underscores and case are ignored. */
    it('narrows a searchable list as the user types', async () => {
        const user = userEvent.setup();
        const targets = [{ id: 'M_13', label: 'M 13' }, { id: 'NGC_7331', label: 'NGC 7331' }];
        render(<PopoverSelect label="Target" options={targets} selectedId={null} onSelect={() => undefined} searchable />);
        await user.click(screen.getByRole('button', { name: 'Target: Choose' }));
        const menu = within(screen.getByRole('group', { name: 'Target' }));
        const search = menu.getByRole('searchbox', { name: 'Search Target' });
        expect(document.activeElement).toBe(search);
        await user.type(search, 'm13');
        expect(menu.getAllByRole('button').map((entry) => entry.textContent)).toEqual(['M 13']);
        await user.clear(search);
        await user.type(search, 'zzz');
        expect(menu.queryAllByRole('button')).toEqual([]);
        expect(menu.getByText('No match')).toBeTruthy();
    });

    /** Enter picks the first match, closes the menu and puts the focus back; the next search starts empty. */
    it('picks the first match with Enter', async () => {
        const user = userEvent.setup();
        const onSelect = vi.fn();
        const targets = [{ id: 'M_13', label: 'M 13' }, { id: 'NGC_7331', label: 'NGC 7331' }];
        render(<PopoverSelect label="Target" options={targets} selectedId={null} onSelect={onSelect} searchable />);
        const button = screen.getByRole('button', { name: 'Target: Choose' });
        await user.click(button);
        await user.keyboard('733{Enter}');
        expect(onSelect).toHaveBeenCalledWith('NGC_7331');
        expect(screen.queryByRole('group', { name: 'Target' })).toBeNull();
        expect(document.activeElement).toBe(button);
        await user.click(button);
        expect((screen.getByRole('searchbox', { name: 'Search Target' }) as HTMLInputElement).value).toBe('');
    });
});
