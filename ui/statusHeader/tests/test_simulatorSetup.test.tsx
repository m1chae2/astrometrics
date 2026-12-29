/**
 * @fileoverview Tests of SimulatorSetupControl: nothing is installed before the user confirms, and every state of the
 * setup says what to do next.
 */

import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { setUpSimulator } from '../../common/services/observatoryService';
import { SimulatorSetupControl } from '../settings/components/SimulatorSetupControl';

vi.mock('../../common/services/observatoryService', () => ({ setUpSimulator: vi.fn(), getObservatorySource: vi.fn() }));

/** Draws the control for one state of the setup, on a computer without the simulator. */
const draw = (state: string, text = '', overrides: Record<string, unknown> = {}) => render(
    <QueryClientProvider client={new QueryClient()}>
        <SimulatorSetupControl state={{ missing_programs: ['WSL'], failed: false, setup: { state, text }, ...overrides } as never} />
    </QueryClientProvider>,
);

describe('SimulatorSetupControl', () => {
    beforeEach(() => { vi.mocked(setUpSimulator).mockReset(); });

    it('asks first, and does nothing when the user cancels', () => {
        draw('offered');
        fireEvent.click(screen.getByRole('button', { name: 'SET UP SIMULATOR' }));
        expect(screen.getByText(/takes about 9 GB/)).toBeTruthy();
        fireEvent.click(screen.getByRole('button', { name: /cancel/i }));
        expect(setUpSimulator).not.toHaveBeenCalled();
    });

    it('starts the setup when the user confirms', async () => {
        draw('offered');
        fireEvent.click(screen.getByRole('button', { name: 'SET UP SIMULATOR' }));
        fireEvent.click(screen.getByRole('button', { name: 'Set up' }));
        await waitFor(() => expect(setUpSimulator).toHaveBeenCalledTimes(1));
    });

    it.each([['unavailable', {}], ['offered', { missing_programs: [] }]])('shows nothing when %s', (state, overrides) => {
        const { container } = draw(state, '', overrides);
        expect(container.textContent).toBe('');
    });

    it('offers it again when the simulator failed to start', () => {
        draw('offered', '', { missing_programs: [], failed: true });
        expect(screen.getByRole('button', { name: 'SET UP SIMULATOR' })).toBeTruthy();
    });

    it('shows the step that runs, and cannot be started twice', () => {
        draw('running', 'Downloading Ubuntu');
        expect(screen.getByText(/Downloading Ubuntu/)).toBeTruthy();
        expect((screen.getByRole('button') as HTMLButtonElement).disabled).toBe(true);
    });

    it.each([
        ['restart', '', /Restart Windows/],
        ['failed', 'No network.', /did not finish. No network./],
        ['done', '', /Choose SIMULATED/],
    ])('says what to do when %s', (state, text, words) => {
        draw(state, text);
        expect(screen.getByText(words)).toBeTruthy();
    });
});
