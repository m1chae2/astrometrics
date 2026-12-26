/**
 * @file test_suggestionRow.test.tsx
 * @description Tests of the Suggestion row on the Data tab: what it shows, and that a target with no
 * suggestion has no row.
 */
import React from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { SuggestionRow } from '../components/SuggestionRow';

const callBackendMock = vi.fn();
vi.mock('../../common/services/backendApi', () => ({
    callBackend: (...args: unknown[]) => callBackendMock(...args),
}));

/** Renders the row for a target in a fresh client. */
const renderRow = (targetId: string | null) => render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <SuggestionRow targetId={targetId} />
    </QueryClientProvider>
);

describe('SuggestionRow', () => {
    beforeEach(() => { callBackendMock.mockReset(); });

    it('shows one line: what an hour gains', async () => {
        callBackendMock.mockResolvedValue([{
            id: 's1', target_id: 'M 31', status: 'suggested',
            suggestion: { reason: 'It has 25 min now.', confidence: 'partly_measured', noise_reduction_per_hour: 0.343 },
        }]);
        renderRow('M 31');
        expect(await screen.findByText('One more hour removes about 34% of the noise.')).toBeInTheDocument();
        expect(callBackendMock).toHaveBeenCalledWith(
            'plan:list_observations', { target: 'M 31', status: 'suggested', limit: 1 }, { silent: true }
        );
    });

    it.each([
        [0.06, 'At best, one more hour removes about 6% of the noise.'],
        [null, 'It has 2 h now. This is the best case.'],
    ])('marks an estimate, and gives the reason when the gain is unknown (%s)', async (gain, line) => {
        callBackendMock.mockResolvedValue([{
            id: 's1', target_id: 'M 31', status: 'suggested',
            suggestion: { reason: 'It has 2 h now. This is the best case.', confidence: 'estimate', noise_reduction_per_hour: gain },
        }]);
        renderRow('M 31');
        expect(await screen.findByText(line)).toBeInTheDocument();
    });

    it('shows nothing without a suggestion or a target', async () => {
        callBackendMock.mockResolvedValue([]);
        const { container } = renderRow('M 31');
        await waitFor(() => expect(callBackendMock).toHaveBeenCalledTimes(1));
        expect(container).toBeEmptyDOMElement();
        expect(renderRow(null).container).toBeEmptyDOMElement();
        expect(callBackendMock).toHaveBeenCalledTimes(1);
    });
});
