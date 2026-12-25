/**
 * @file test_observationManagerDisplay.test.tsx
 * @description Tests of the whole Observation Manager display with the backend mocked: the layout
 * (queue on top; no Target Status, Mosaic Planner or Calibration Library), the observation
 * lists, New Observation planning a target, adding to tonight only once, edits saving with the revision, and tonight's package.
 */
import React from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { renderWithProviders } from '../../common/tests/testUtils';
import { ObservationManager } from '../ObservationManager';
import { FilterType, FrameType, Observation, ObservationPackage } from '../../common/types/backendTypes';

const callBackendMock = vi.fn();

vi.mock('../../common/services/backendApi', async (importOriginal) => ({
    ...(await importOriginal<object>()),
    callBackend: (...args: unknown[]) => callBackendMock(...args),
}));
vi.mock('../hooks/useTargetVisibility', () => ({
    useTargetVisibility: () => ({
        visibleTargets: [],
        loaded: true,
        error: null,
    }),
}));
vi.mock('../../common/context/AstrometricsContext', () => ({
    useAstrometrics: () => ({ activeJobs: [], processing: [], connected: true, hasSystemState: true }),
    useOptionalAstrometrics: () => undefined,
}));
vi.mock('../LastImageViewer', () => ({ LastImageViewer: () => <div>Last Image stub</div> }));
vi.mock('../../common/hooks/useTargetListLogic', () => ({
    useTargetListLogic: () => ({
        items: [{ id: 'M 31', value: 'M 31', label: 'M 31' }],
        filterText: '', setFilterText: vi.fn(), isLoading: false,
    }),
}));
vi.mock('../../common/utils/appBootReadiness', () => ({ useReportModeReady: vi.fn() }));

const planned: Observation = {
    id: 'p1', target_id: 'M 81', revision: 4, status: 'planned',
    plan: { exposures: [{ frameType: FrameType.LIGHT, filter: FilterType.L, count: 20, exposureS: 60 }] },
};

/** Answers the reads and writes of the mocked backend. */
function answerBackend(overrides: Record<string, (params: any) => unknown> = {}) {
    callBackendMock.mockImplementation(async (action: string, params: any) => {
        if (overrides[action]) return overrides[action](params);
        if (action === 'plan:list_observations') return !params.target && params.status.includes('planned') ? [planned] : [];
        if (action === 'plan:create_observation') return { id: 'p9', target_id: params.target, revision: 0, status: 'planned' };
        if (action === 'plan:edit_observation') return { ...planned, revision: 5, plan: { exposures: params.exposures ?? [] } };
        return null;
    });
}

/** Renders the display inside a fresh query client. */
function renderDisplay() {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return renderWithProviders(
        <QueryClientProvider client={client}><ObservationManager /></QueryClientProvider>
    );
}

/** Picks M 31 in the New Observation search. */
async function pickNewTarget() {
    await userEvent.click(screen.getByRole('button', { name: 'New Observation' }));
    await userEvent.click(screen.getByRole('button', { name: 'M 31' }));
}

describe('ObservationManager display', () => {
    beforeEach(() => { callBackendMock.mockReset(); localStorage.clear(); });

    it('puts the Execution Queue above the columns and drops the removed panels', async () => {
        answerBackend();
        const { container } = renderDisplay();
        const queue = container.querySelector('.observation-manager__queue') as HTMLElement;
        const body = container.querySelector('.observation-manager__body') as HTMLElement;
        expect(queue).toHaveTextContent('Execution Queue');
        expect(queue.compareDocumentPosition(body) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
        expect(screen.queryByText('Target Status')).not.toBeInTheDocument();
        expect(screen.queryByText('Mosaic Planner')).not.toBeInTheDocument();
        expect(screen.queryByText(/Calibration Library/)).not.toBeInTheDocument();
        expect(screen.queryByText('Visible Targets')).not.toBeInTheDocument();
        expect(screen.getByText('Last Image stub')).toBeInTheDocument();
    });

    it('opens the first observation by default so the editor is never empty', async () => {
        answerBackend();
        renderDisplay();
        await waitFor(() => expect(screen.queryByText('Choose an observation or New Observation')).not.toBeInTheDocument());
        expect(await screen.findByRole('button', { name: /^M 81, planned/ })).toBeInTheDocument();
    });

    it('keeps the empty prompt when there are no observations', async () => {
        answerBackend({ 'plan:list_observations': () => [] });
        renderDisplay();
        await waitFor(() => expect(callBackendMock).toHaveBeenCalledWith('plan:list_observations', expect.anything(), expect.anything()));
        expect(screen.getAllByText('Choose an observation or New Observation').length).toBeGreaterThan(0);
    });

    it('lists the observations and opens one in the editor', async () => {
        answerBackend();
        renderDisplay();
        await userEvent.click(await screen.findByRole('button', { name: /^M 81, planned/ }));
        expect(screen.queryByText('Choose an observation or New Observation')).not.toBeInTheDocument();
        expect(callBackendMock).toHaveBeenCalledWith('plan:list_observations', { status: ['planned', 'running'] }, expect.anything());
    });

    it('saves a row edit through plan:edit_observation with the expected revision', async () => {
        answerBackend();
        renderDisplay();
        await userEvent.click(await screen.findByRole('button', { name: /^M 81, planned/ }));
        await userEvent.click(screen.getByRole('button', { name: 'Remove row 1' }));
        await waitFor(() => expect(callBackendMock).toHaveBeenCalledWith(
            'plan:edit_observation',
            { observation_id: 'p1', exposures: [], expected_revision: 4 },
            expect.anything()
        ));
    });

    it('shows a refused save as an alert', async () => {
        answerBackend({ 'plan:edit_observation': () => { throw new Error('revision conflict'); } });
        renderDisplay();
        await userEvent.click(await screen.findByRole('button', { name: /^M 81, planned/ }));
        await userEvent.click(screen.getByRole('button', { name: 'Remove row 1' }));
        expect(await screen.findByRole('alert')).toHaveTextContent('revision conflict');
    });

    it('plans the target picked under New Observation', async () => {
        answerBackend();
        renderDisplay();
        await screen.findByRole('button', { name: /^M 81, planned/ });
        await pickNewTarget();
        await waitFor(() => expect(callBackendMock).toHaveBeenCalledWith(
            'plan:create_observation', { target: 'M 31' }, expect.anything()
        ));
    });

    it('shows an unknown target refusal as an alert', async () => {
        answerBackend({ 'plan:create_observation': () => { throw new Error('unknown target'); } });
        renderDisplay();
        await screen.findByRole('button', { name: /^M 81, planned/ });
        await pickNewTarget();
        expect(await screen.findByRole('alert')).toHaveTextContent('unknown target');
    });

    it('opens the plan of a picked target and makes no create call', async () => {
        const waiting = { ...planned, id: 'pp', target_id: 'M_31' };
        answerBackend({ 'plan:list_observations': (params) => (params.status.includes('planned') ? [waiting] : []) });
        renderDisplay();
        await screen.findByRole('button', { name: /^M_31, planned/ });
        await pickNewTarget();
        await waitFor(() => expect(screen.queryByText('Choose an observation or New Observation')).not.toBeInTheDocument());
        expect(callBackendMock).toHaveBeenCalledWith(
            'plan:list_observations', { target: 'M 31', status: ['planned', 'suggested'] }, expect.anything()
        );
        expect(callBackendMock.mock.calls.some(([action]) => action === 'plan:create_observation')).toBe(false);
        await userEvent.click(screen.getByRole('button', { name: 'Delete Observation' }));
        await userEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Delete' }));
        await waitFor(() => expect(callBackendMock).toHaveBeenCalledWith(
            'plan:edit_observation', expect.objectContaining({ observation_id: 'pp' }), expect.anything()
        ));
    });

    it('opens the suggestion when the target is not planned', async () => {
        const suggested = { ...planned, id: 'ps', target_id: 'm 31', status: 'suggested' };
        answerBackend({
            'plan:list_observations': (params) => (params.target || params.status === 'suggested' ? [suggested] : []),
        });
        renderDisplay();
        await userEvent.click(await screen.findByRole('tab', { name: /Observations/ }));
        await screen.findByRole('button', { name: /^m 31, suggested/ });
        await pickNewTarget();
        await waitFor(() => expect(screen.queryByText('Choose an observation or New Observation')).not.toBeInTheDocument());
        expect(callBackendMock.mock.calls.some(([action]) => action === 'plan:create_observation')).toBe(false);
    });

    it('plans a target that has no plan', async () => {
        answerBackend();
        renderDisplay();
        await screen.findByRole('button', { name: /^M 81, planned/ });
        await pickNewTarget();
        await waitFor(() => expect(callBackendMock).toHaveBeenCalledWith(
            'plan:create_observation', { target: 'M 31' }, expect.anything()
        ));
    });

    it('plans a target only once when the same target is picked twice before the first answer', async () => {
        let releaseLookup: (value: Observation[]) => void = () => undefined;
        const lookupAnswer = new Promise<Observation[]>((resolve) => { releaseLookup = resolve; });
        answerBackend({
            'plan:list_observations': (params) => {
                if (params.target) return lookupAnswer;
                return params.status.includes('planned') ? [planned] : [];
            },
        });
        renderDisplay();
        await screen.findByRole('button', { name: /^M 81, planned/ });
        await pickNewTarget();
        await pickNewTarget();
        releaseLookup([]);
        await waitFor(() => expect(callBackendMock).toHaveBeenCalledWith(
            'plan:create_observation', { target: 'M 31' }, expect.anything()
        ));
        const createCalls = callBackendMock.mock.calls.filter(([action]) => action === 'plan:create_observation');
        expect(createCalls).toHaveLength(1);
    });

    describe('tonight', () => {
        const queued: Observation = { ...planned, id: 's1', target_id: 'M 51', night: '2026-10-25' };
        const tonight: ObservationPackage = {
            id: 'n1', night: '2026-10-25', configuration_id: 'c', status: 'planned', revision: 2, observations: [queued],
        };

        /** Elements that currently show the selected state. */
        const selectedElements = (container: HTMLElement) => container.querySelectorAll('[data-selected="true"]');

        it('adds the open observation to tonight', async () => {
            answerBackend({ 'plan:add_to_tonight': () => ({ ...tonight, observations: [queued, planned] }) });
            const { container } = renderDisplay();
            await userEvent.click(await screen.findByRole('button', { name: /^M 81, planned/ }));
            await userEvent.click(screen.getByRole('button', { name: 'Add to Tonight' }));
            await waitFor(() => expect(callBackendMock).toHaveBeenCalledWith(
                'plan:add_to_tonight', { observation_id: 'p1' }, expect.anything()
            ));
            await waitFor(() => expect(container.querySelectorAll('.imaging-card')).toHaveLength(2));
        });

        /** How many times the backend was asked to add something to tonight. */
        const addCalls = () => callBackendMock.mock.calls.filter(([action]) => action === 'plan:add_to_tonight');

        it('adds only once when Add is clicked twice before the first answer', async () => {
            let release: (value: ObservationPackage) => void = () => undefined;
            const answer = new Promise<ObservationPackage>((resolve) => { release = resolve; });
            answerBackend({ 'plan:add_to_tonight': () => answer });
            const { container } = renderDisplay();
            const add = await screen.findByRole('button', { name: 'Add M 81 to tonight' });
            await userEvent.dblClick(add);
            await userEvent.click(screen.getByRole('button', { name: 'Add to Tonight' }));
            release({ ...tonight, observations: [queued, planned] });
            await waitFor(() => expect(container.querySelectorAll('.imaging-card')).toHaveLength(2));
            expect(addCalls()).toHaveLength(1);
        });

        it('does not add one that is in the package already, though the window has not seen it', async () => {
            let reads = 0;
            answerBackend({
                'plan:current_package': () => {
                    reads += 1;
                    return reads === 1 ? tonight : { ...tonight, observations: [queued, planned] };
                },
            });
            const { container } = renderDisplay();
            await screen.findByRole('button', { name: 'Edit M 51' });
            await userEvent.click(screen.getByRole('button', { name: 'Add M 81 to tonight' }));
            await waitFor(() => expect(container.querySelectorAll('.imaging-card')).toHaveLength(2));
            expect(addCalls()).toHaveLength(0);
        });

        it('shows a refused addition as an alert', async () => {
            answerBackend({ 'plan:add_to_tonight': () => { throw new Error('gain setting 100 only'); } });
            renderDisplay();
            await userEvent.click(await screen.findByRole('button', { name: /^M 81, planned/ }));
            await userEvent.click(screen.getByRole('button', { name: 'Add to Tonight' }));
            expect(await screen.findByRole('alert')).toHaveTextContent('gain setting 100 only');
        });

        it('shows a picked queue card in the editor and unselects the list', async () => {
            answerBackend({ 'plan:current_package': () => tonight });
            const { container } = renderDisplay();
            await userEvent.click(await screen.findByRole('button', { name: /^M 81, planned/ }));
            await userEvent.click(screen.getByRole('button', { name: 'Edit M 51' }));
            const selected = selectedElements(container);
            expect(selected).toHaveLength(1);
            expect(selected[0]).toHaveClass('imaging-card');
            await userEvent.click(screen.getByRole('button', { name: 'Remove row 1' }));
            await waitFor(() => expect(callBackendMock).toHaveBeenCalledWith(
                'plan:edit_observation', { observation_id: 's1', exposures: [], expected_revision: 4 }, expect.anything()
            ));
        });

        it('takes an observation out with the revision last read', async () => {
            answerBackend({
                'plan:current_package': () => tonight,
                'plan:edit_package': () => ({ ...tonight, observations: [], revision: 3 }),
            });
            const { container } = renderDisplay();
            await userEvent.click(await screen.findByRole('button', { name: 'Remove M 51' }));
            await userEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Remove' }));
            await waitFor(() => expect(callBackendMock).toHaveBeenCalledWith(
                'plan:edit_package', { package_id: 'n1', observation_ids: [], expected_revision: 2 }, expect.anything()
            ));
            await waitFor(() => expect(container.querySelectorAll('.imaging-card')).toHaveLength(0));
        });
    });

    describe('Delete', () => {
        /** Opens the observation and clicks Delete Observation in the Image List header. */
        async function openAndClickDelete() {
            await userEvent.click(await screen.findByRole('button', { name: /^M 81, planned/ }));
            await userEvent.click(screen.getByRole('button', { name: 'Delete Observation' }));
        }

        it('does nothing when the confirmation is cancelled and returns focus to Delete Observation', async () => {
            answerBackend();
            renderDisplay();
            await openAndClickDelete();
            await userEvent.click(screen.getByRole('button', { name: 'Cancel' }));
            expect(callBackendMock.mock.calls.some(([, params]) => params?.delete)).toBe(false);
            await waitFor(() => expect(screen.getByRole('button', { name: 'Delete Observation' })).toHaveFocus());
            expect(screen.queryByText('Choose an observation or New Observation')).not.toBeInTheDocument();
        });

        it('deletes with the expected revision and clears the selection', async () => {
            answerBackend();
            renderDisplay();
            await openAndClickDelete();
            await userEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Delete' }));
            await waitFor(() => expect(callBackendMock).toHaveBeenCalledWith(
                'plan:edit_observation',
                { observation_id: 'p1', delete: true, expected_revision: 4 },
                expect.anything()
            ));
            await waitFor(() => expect(screen.getAllByText('Choose an observation or New Observation').length).toBeGreaterThan(0));
        });

        it('shows a refused delete as an alert and keeps the selection', async () => {
            answerBackend({ 'plan:edit_observation': () => { throw new Error('revision conflict'); } });
            renderDisplay();
            await openAndClickDelete();
            await userEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Delete' }));
            expect(await screen.findByRole('alert')).toHaveTextContent('revision conflict');
            expect(screen.queryByText('Choose an observation or New Observation')).not.toBeInTheDocument();
        });
    });
});
