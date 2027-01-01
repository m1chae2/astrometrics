/**
 * @file test_telescopeComputerSetup.test.tsx
 * @description Tests of the settings row for setting up the telescope computer: hidden while nothing is
 * missing, a button that opens a terminal, and the command with a Copy button where none can open.
 */
import React from 'react';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { TelescopeComputerSetup } from '../settings/components/TelescopeComputerSetup';
import { getComputerSetup, openComputerSetup } from '../../common/services/computerSetupService';

vi.mock('../../common/services/computerSetupService', () => ({
    getComputerSetup: vi.fn(),
    openComputerSetup: vi.fn(),
}));

const ACCESS = "sh /opt/app/telescope_access.sh telescope";

describe('TelescopeComputerSetup', () => {
    afterEach(() => {
        cleanup();
        vi.clearAllMocks();
    });

    it('shows nothing while no step is missing', async () => {
        vi.mocked(getComputerSetup).mockResolvedValue({ command: null, can_open_terminal: false });
        const { container } = render(<TelescopeComputerSetup />);

        await waitFor(() => expect(getComputerSetup).toHaveBeenCalled());
        expect(container.textContent).toBe('');
    });

    it('opens a terminal for the missing step, and looks again when you come back', async () => {
        vi.mocked(getComputerSetup).mockResolvedValue({ command: ACCESS, can_open_terminal: true });
        vi.mocked(openComputerSetup).mockResolvedValue({ command: ACCESS, can_open_terminal: true });
        render(<TelescopeComputerSetup />);

        fireEvent.click(await screen.findByRole('button', { name: 'Open setup terminal' }));
        expect(openComputerSetup).toHaveBeenCalled();
        expect(screen.getByText('Telescope computer setup')).toBeTruthy();
        expect(screen.queryByText(ACCESS)).toBeNull();

        vi.mocked(getComputerSetup).mockResolvedValue({ command: null, can_open_terminal: false });
        fireEvent.focus(window);
        await waitFor(() => expect(screen.queryByText('Telescope computer setup')).toBeNull());
    });

    it('shows the command to copy where no terminal can open', async () => {
        const writeText = vi.fn().mockResolvedValue(undefined);
        Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
        vi.mocked(getComputerSetup).mockResolvedValue({ command: ACCESS, can_open_terminal: false });
        render(<TelescopeComputerSetup />);

        fireEvent.click(await screen.findByRole('button', { name: 'Copy' }));

        expect(writeText).toHaveBeenCalledWith(ACCESS);
        expect(screen.getByText(ACCESS)).toBeTruthy();
        expect(screen.queryByRole('button', { name: 'Open setup terminal' })).toBeNull();
    });
});
