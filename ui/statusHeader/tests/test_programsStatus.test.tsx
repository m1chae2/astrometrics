/**
 * @fileoverview Tests of ProgramsStatus: which programs are there, and where to get a missing one.
 */

import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ProgramsStatus } from '../settings/components/ProgramsStatus';

const callBackendMock = vi.fn();
vi.mock('../../common/services/backendApi', () => ({ callBackend: (...args: unknown[]) => callBackendMock(...args) }));

/** Draws the rows with a query client of their own. */
const draw = () => render(
    <QueryClientProvider client={new QueryClient()}><ProgramsStatus /></QueryClientProvider>,
);

/** One program of the report. */
const program = (name: string, is_found: boolean) => (
    { name, path: '', is_found, purpose: `What ${name} does`, download_url: `https://${name.toLowerCase()}.example/` }
);

describe('ProgramsStatus', () => {
    beforeEach(() => { callBackendMock.mockReset(); });

    it('links to the download page of a missing program only', async () => {
        callBackendMock.mockResolvedValue([program('Siril', false), program('GraXpert', true)]);
        draw();
        const link = await screen.findByRole('link', { name: 'Get Siril' });
        expect(link.getAttribute('href')).toBe('https://siril.example/');
        expect(screen.queryByRole('link', { name: 'Get GraXpert' })).toBeNull();
        expect(screen.getByText('Installed')).toBeTruthy();
        expect(screen.getByText(/looks for Siril when it starts/)).toBeTruthy();
    });

    it('shows no help when everything is there', async () => {
        callBackendMock.mockResolvedValue([program('Siril', true)]);
        draw();
        await screen.findByText('Installed');
        expect(screen.queryByText(/looks for Siril/)).toBeNull();
    });

    it('stays quiet when the backend does not answer', async () => {
        callBackendMock.mockRejectedValue(new Error('offline'));
        const { container } = draw();
        await waitFor(() => expect(callBackendMock.mock.calls.length).toBe(1));
        expect(container.textContent).toBe('');
    });
});
