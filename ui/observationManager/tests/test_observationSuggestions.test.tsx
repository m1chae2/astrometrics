/**
 * @file test_observationSuggestions.test.tsx
 * @description Tests of the Observation Manager's suggestion handling with the backend mocked:
 * Dismiss with Undo, Plan Again, the Refresh suggestions button on the Observations tab, the "Suggestions updated" line after a
 * refresh event, and the notice (with "Save as Observation") when the suggestion open in the
 * editor is removed by a refresh.
 */
import React from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { screen, waitFor, act } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { renderWithProviders } from '../../common/tests/testUtils';
import { ObservationManager } from '../ObservationManager';
import { OBSERVATIONS_QUERY_KEY, SUGGESTION_REFRESH_NOTICE_QUERY_KEY } from '../../common/queries/observationQueryKeys';
import { FilterType, FrameType, Observation } from '../../common/types/backendTypes';

const callBackendMock = vi.fn();

vi.mock('../../common/services/backendApi', async (importOriginal) => ({
    ...(await importOriginal<object>()),
    callBackend: (...args: unknown[]) => callBackendMock(...args),
}));
vi.mock('../hooks/useTargetVisibility', () => ({ useTargetVisibility: () => ({ visibleTargets: [], loaded: false, error: null }) }));
vi.mock('../../common/context/AstrometricsContext', () => ({
    useAstrometrics: () => ({ activeJobs: [], processing: [], connected: true, hasSystemState: true }),
    useOptionalAstrometrics: () => undefined,
}));
vi.mock('../LastImageViewer', () => ({ LastImageViewer: () => <div>Last Image stub</div> }));
vi.mock('../../common/hooks/useTargetListLogic', () => ({
    useTargetListLogic: () => ({ items: [], filterText: '', setFilterText: vi.fn(), isLoading: false }),
}));
vi.mock('../../common/utils/appBootReadiness', () => ({ useReportModeReady: vi.fn() }));

const suggestedOne: Observation = {
    id: 's1', target_id: 'M 13', revision: 2, status: 'suggested',
    plan: { exposures: [{ frameType: FrameType.LIGHT, filter: FilterType.L, count: 10, exposureS: 60 }] },
    suggestion: { reason: 'Needs more frames.', confidence: 'estimate' },
};
const completeOne: Observation = {
    id: 'c1', target_id: 'M 51', revision: 7, status: 'complete', night: '2026-10-20',
};

/** What the mocked library lists; tests change it between reads. */
const library = { suggested: [suggestedOne] as Observation[] };

/** Answers the reads and writes of the mocked backend. */
function answerBackend(overrides: Record<string, (params: any) => unknown> = {}) {
    callBackendMock.mockImplementation(async (action: string, params: any) => {
        if (overrides[action]) return overrides[action](params);
        if (action === 'plan:list_observations') {
            if (params.status === 'suggested') return library.suggested;
            return params.status.includes('complete') ? [completeOne] : [];
        }
        if (action === 'plan:edit_observation') return { ...suggestedOne, revision: 3 };
        if (action === 'plan:create_observation') return { id: 'n1', target_id: params.target, revision: 0, status: 'planned', plan: { exposures: params.exposures ?? [] } };
        if (action === 'plan:plan_again') return { id: 'n2', target_id: 'M 51', revision: 0, status: 'planned' };
        if (action === 'plan:refresh_suggestions') return { started: true };
        return null;
    });
}

/** Renders the display in a client the test can reach. */
function renderDisplay() {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    renderWithProviders(<QueryClientProvider client={client}><ObservationManager /></QueryClientProvider>);
    return client;
}

describe('Observation Manager suggestions', () => {
    beforeEach(() => {
        callBackendMock.mockReset();
        localStorage.clear();
        library.suggested = [suggestedOne];
    });

    it('dismisses a suggestion and undoes it', async () => {
        answerBackend();
        renderDisplay();
        await userEvent.click(await screen.findByRole('tab', { name: /Observations/ }));
        await userEvent.click(await screen.findByRole('button', { name: 'Dismiss M 13' }));
        await waitFor(() => expect(callBackendMock).toHaveBeenCalledWith(
            'plan:edit_observation', { observation_id: 's1', status: 'dismissed', expected_revision: 2 }, expect.anything()
        ));
        await userEvent.click(await screen.findByRole('button', { name: 'Undo' }));
        await waitFor(() => expect(callBackendMock).toHaveBeenCalledWith(
            'plan:edit_observation', { observation_id: 's1', status: 'suggested', expected_revision: 3 }, expect.anything()
        ));
        await waitFor(() => expect(screen.queryByRole('button', { name: 'Undo' })).not.toBeInTheDocument());
    });

    it('plans a complete observation again', async () => {
        answerBackend();
        renderDisplay();
        await userEvent.click(await screen.findByRole('tab', { name: /Complete/ }));
        await userEvent.click(await screen.findByRole('button', { name: 'Plan M 51 again' }));
        await waitFor(() => expect(callBackendMock).toHaveBeenCalledWith(
            'plan:plan_again', { observation_id: 'c1' }, expect.anything()
        ));
    });

    it('starts a refresh from the Observations tab and says it started', async () => {
        answerBackend();
        renderDisplay();
        await userEvent.click(await screen.findByRole('tab', { name: /Observations/ }));
        await userEvent.click(await screen.findByRole('button', { name: 'Refresh suggestions' }));
        await waitFor(() => expect(callBackendMock).toHaveBeenCalledWith('plan:refresh_suggestions', {}, expect.anything()));
        expect(await screen.findByText(/Refresh started/)).toBeInTheDocument();
    });

    it('shows a refused refresh as an alert', async () => {
        answerBackend({ 'plan:refresh_suggestions': () => ({ started: false }) });
        renderDisplay();
        await userEvent.click(await screen.findByRole('tab', { name: /Observations/ }));
        await userEvent.click(await screen.findByRole('button', { name: 'Refresh suggestions' }));
        expect(await screen.findByRole('alert')).toHaveTextContent('Could not start a refresh');
    });

    it('shows "Suggestions updated" after a refresh event', async () => {
        answerBackend();
        const client = renderDisplay();
        await screen.findByRole('tab', { name: /Observations/ });
        act(() => {
            client.setQueryData(SUGGESTION_REFRESH_NOTICE_QUERY_KEY, { added: 1, deleted: 2, receivedAt: 1 });
        });
        expect(await screen.findByText('Suggestions updated: 1 added, 2 removed')).toBeInTheDocument();
    });

    it('keeps the form with an alert when the open suggestion is removed, and saves it', async () => {
        answerBackend();
        const client = renderDisplay();
        await userEvent.click(await screen.findByRole('tab', { name: /Observations/ }));
        await userEvent.click(await screen.findByRole('button', { name: /^M 13, suggested/ }));
        expect(screen.queryByText(/removed this suggestion/)).not.toBeInTheDocument();

        library.suggested = [];
        await act(async () => {
            client.setQueryData(SUGGESTION_REFRESH_NOTICE_QUERY_KEY, { deleted: 1, deletedObservationIds: [suggestedOne.id], receivedAt: 2 });
            await client.invalidateQueries({ queryKey: OBSERVATIONS_QUERY_KEY });
        });

        const alert = await screen.findByText(/removed this suggestion/);
        expect(alert.closest('[role="alert"]')).not.toBeNull();
        expect(screen.queryByText('Choose an observation or New Observation')).not.toBeInTheDocument();

        await userEvent.click(screen.getByRole('button', { name: 'Save as Observation' }));
        await waitFor(() => expect(callBackendMock).toHaveBeenCalledWith(
            'plan:create_observation',
            expect.objectContaining({ target: 'M 13', exposures: suggestedOne.plan?.exposures }),
            expect.anything()
        ));
        await waitFor(() => expect(screen.queryByText(/removed this suggestion/)).not.toBeInTheDocument());
    });
});
