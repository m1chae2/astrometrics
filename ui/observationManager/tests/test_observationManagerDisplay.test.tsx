/**
 * @file test_observationManagerDisplay.test.tsx
 * @description Tests of the whole Observation Manager display with the backend mocked: the layout
 * (queue on top; no Target Status, Mosaic Planner or Calibration Library), the observation
 * lists, Add Target planning a target, adding to tonight only once, edits saving with the revision, and tonight's package.
 */
import { BackendError } from '../../common/services/backendError';
import React from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { renderWithProviders } from '../../common/tests/testUtils';
import { ObservationManager } from '../ObservationManager';
import { FilterType, FrameType, Observation, ObservationSchedule } from '../../common/types/backendTypes';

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
vi.mock('../ImageQualityPanel', () => ({ ImageQualityPanel: () => null }));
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
    plan: { exposures: [{ frame_type: FrameType.LIGHT, filter: FilterType.L, count: 20, exposure_s: 60 }] },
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

/** Picks M 31 in the Add Target search. */
async function pickNewTarget() {
    await userEvent.click(screen.getByRole('button', { name: 'Add Target' }));
    await userEvent.click(screen.getByRole('button', { name: 'M 31' }));
}

describe('ObservationManager display', () => {
    beforeEach(() => { callBackendMock.mockReset(); localStorage.clear(); });

    it('puts the Execution Queue above the columns and drops the removed panels', async () => {
        answerBackend();
        const { container } = renderDisplay();
        const queue = container.querySelector('.observation-manager__queue') as HTMLElement;
        const body = container.querySelector('.observation-manager__body') as HTMLElement;
        expect(queue).toHaveTextContent('Observation Schedule');
        expect(queue.compareDocumentPosition(body) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
        expect(screen.queryByText('Target Status')).not.toBeInTheDocument();
        expect(screen.queryByText('Mosaic Planner')).not.toBeInTheDocument();
        expect(screen.queryByText(/Calibration Library/)).not.toBeInTheDocument();
        expect(screen.queryByText('Visible Targets')).not.toBeInTheDocument();
        expect(screen.getByText('Last Image stub')).toBeInTheDocument();
    });

    it('picks nothing at the first opening when no card is being taken', async () => {
        answerBackend();
        renderDisplay();
        await screen.findByRole('button', { name: /^M 81, planned/ });
        expect(screen.getByText('Select a target')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Add to List' })).toBeDisabled();
    });

    it('lets go of the selection on a press outside the planner and on Escape, and keeps it otherwise', async () => {
        answerBackend();
        renderDisplay();
        const row = await screen.findByRole('button', { name: /^M 81, planned/ });
        const isPicked = () => screen.queryByText('Select a target') === null;
        await userEvent.click(row);
        await userEvent.click(screen.getByText('Image Planner – M 81'));
        await userEvent.click(screen.getByRole('button', { name: /^Dither:/ }));
        await userEvent.click(screen.getByRole('button', { name: 'Every 2 frames' }));
        fireEvent.pointerDown(row);
        expect(isPicked()).toBe(true);
        fireEvent.pointerDown(screen.getByRole('tab', { name: /Complete/ }));
        await waitFor(() => expect(isPicked()).toBe(false));
        await userEvent.click(row);
        await userEvent.keyboard('{Escape}');
        expect(isPicked()).toBe(false);
    });

    it('keeps the empty prompt when there are no observations', async () => {
        answerBackend({ 'plan:list_observations': () => [] });
        renderDisplay();
        await waitFor(() => expect(callBackendMock).toHaveBeenCalledWith('plan:list_observations', expect.anything(), expect.anything()));
        expect(screen.getAllByText('Select a target').length).toBeGreaterThan(0);
    });

    it('lists the observations and opens one in the editor', async () => {
        answerBackend();
        renderDisplay();
        await userEvent.click(await screen.findByRole('button', { name: /^M 81, planned/ }));
        expect(screen.queryByText('Select a target')).not.toBeInTheDocument();
        expect(callBackendMock).toHaveBeenCalledWith('plan:list_observations', { status: ['planned', 'running'] }, expect.anything());
    });

    it('saves a row edit through plan:edit_observation with the expected revision', async () => {
        answerBackend();
        renderDisplay();
        await userEvent.click(await screen.findByRole('button', { name: /^M 81, planned/ }));
        await userEvent.click(screen.getByRole('button', { name: /^Remove row 1 of/ }));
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
        await userEvent.click(screen.getByRole('button', { name: /^Remove row 1 of/ }));
        expect(await screen.findByRole('alert')).toHaveTextContent('revision conflict');
    });

    it('plans the target picked under Add Target', async () => {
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
        await waitFor(() => expect(screen.queryByText('Select a target')).not.toBeInTheDocument());
        expect(callBackendMock).toHaveBeenCalledWith(
            'plan:list_observations', { target: 'M 31', status: ['planned', 'suggested'] }, expect.anything()
        );
        expect(callBackendMock.mock.calls.some(([action]) => action === 'plan:create_observation')).toBe(false);
        await userEvent.click(screen.getByRole('button', { name: /^Delete (?!Observation)/ }));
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
        await waitFor(() => expect(screen.queryByText('Select a target')).not.toBeInTheDocument());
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
        const tonight: ObservationSchedule = {
            id: 'n1', night: '2026-10-25', configuration_id: 'c', status: 'planned', revision: 2, observations: [queued],
        };

        /** Elements that currently show the selected state. */
        const selectedElements = (container: HTMLElement) => container.querySelectorAll('[data-selected="true"]');

        it('adds an observation to tonight from its row', async () => {
            answerBackend({ 'plan:add_to_tonight': () => ({ ...tonight, observations: [queued, planned] }) });
            const { container } = renderDisplay();
            await userEvent.click(await screen.findByRole('button', { name: 'Add M 81 to tonight' }));
            await waitFor(() => expect(callBackendMock).toHaveBeenCalledWith(
                'plan:add_to_tonight', { observation_id: 'p1' }, expect.anything()
            ));
            await waitFor(() => expect(container.querySelectorAll('.imaging-card')).toHaveLength(2));
        });

        /** How many times the backend was asked to add something to tonight. */
        const addCalls = () => callBackendMock.mock.calls.filter(([action]) => action === 'plan:add_to_tonight');

        it('adds only once when Add is clicked twice before the first answer', async () => {
            let release: (value: ObservationSchedule) => void = () => undefined;
            const answer = new Promise<ObservationSchedule>((resolve) => { release = resolve; });
            answerBackend({ 'plan:add_to_tonight': () => answer });
            const { container } = renderDisplay();
            const add = await screen.findByRole('button', { name: 'Add M 81 to tonight' });
            await userEvent.dblClick(add);
            release({ ...tonight, observations: [queued, planned] });
            await waitFor(() => expect(container.querySelectorAll('.imaging-card')).toHaveLength(2));
            expect(addCalls()).toHaveLength(1);
        });

        it('does not add one that is in the package already, though the window has not seen it', async () => {
            let reads = 0;
            answerBackend({
                'plan:current_schedule': () => {
                    reads += 1;
                    return reads === 1 ? tonight : { ...tonight, observations: [queued, planned] };
                },
            });
            const { container } = renderDisplay();
            await screen.findByRole('button', { name: 'Remove M 51' });
            await userEvent.click(screen.getByRole('button', { name: 'Add M 81 to tonight' }));
            await waitFor(() => expect(container.querySelectorAll('.imaging-card')).toHaveLength(2));
            expect(addCalls()).toHaveLength(0);
        });

        it('shows an added card at once, and takes it back with Try again when refused', async () => {
            let refuse: (error: Error) => void = () => undefined;
            const answer = new Promise<ObservationSchedule>((_, reject) => { refuse = reject; });
            answerBackend({ 'plan:add_to_tonight': () => answer });
            const { container } = renderDisplay();
            await userEvent.click(await screen.findByRole('button', { name: 'Add M 81 to tonight' }));
            expect(container.querySelectorAll('.imaging-card')).toHaveLength(1);
            expect(screen.queryByRole('button', { name: 'Add M 81 to tonight' })).not.toBeInTheDocument();
            expect(screen.queryByText('Adding')).not.toBeInTheDocument();
            await waitFor(() => expect(addCalls()).toHaveLength(1));
            refuse(new Error('Request timed out for plan:add_to_tonight'));
            await waitFor(() => expect(container.querySelectorAll('.imaging-card')).toHaveLength(0));
            expect(screen.getByRole('button', { name: 'Add M 81 to tonight' })).toHaveTextContent('Try again');
            expect(screen.queryByRole('alert')).not.toBeInTheDocument();
        });

        it('says Adding only when the answer is slow, and tries once more when the plan had changed', async () => {
            let release: (value: ObservationSchedule) => void = () => undefined;
            const answer = new Promise<ObservationSchedule>((resolve) => { release = resolve; });
            let tries = 0;
            answerBackend({
                'plan:add_to_tonight': () => {
                    tries += 1;
                    if (tries === 1) throw new BackendError({ code: 'conflict', message: 'This package changed since you read it.' });
                    return answer;
                },
            });
            const { container } = renderDisplay();
            await userEvent.click(await screen.findByRole('button', { name: 'Add M 81 to tonight' }));
            await waitFor(() => expect(addCalls()).toHaveLength(2));
            expect(await screen.findByText('Adding', {}, { timeout: 2000 })).toBeInTheDocument();
            release({ ...tonight, observations: [queued, planned] });
            await waitFor(() => expect(screen.queryByText('Adding')).not.toBeInTheDocument());
            expect(container.querySelectorAll('.imaging-card')).toHaveLength(2);
        });

        it('keeps a second change made before the first is answered, and sends them in order', async () => {
            const second = { ...queued, id: 's9', target_id: 'M 13' };
            let release: () => void = () => undefined;
            const held = new Promise<void>((resolve) => { release = resolve; });
            let members = [queued, second];
            let revision = 2;
            answerBackend({
                'plan:current_schedule': () => ({ ...tonight, revision, observations: members }),
                'plan:edit_schedule': async (params: { observation_ids: string[] }) => {
                    if (revision === 2) await held;
                    members = members.filter((item) => params.observation_ids.includes(item.id));
                    revision += 1;
                    return { ...tonight, revision, observations: members };
                },
            });
            const { container } = renderDisplay();
            for (const name of ['M 51', 'M 13']) {
                await userEvent.click(await screen.findByRole('button', { name: `Remove ${name}` }));
                await userEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Remove' }));
            }
            expect(container.querySelectorAll('.imaging-card')).toHaveLength(0);
            release();
            const edits = () => callBackendMock.mock.calls.filter(([action]) => action === 'plan:edit_schedule');
            await waitFor(() => expect(edits()).toHaveLength(2));
            expect(edits()[1][1]).toEqual({ night: '2026-10-25', observation_ids: [], expected_revision: 3 });
        });

        it('shows a picked queue card in the editor and unselects the list', async () => {
            answerBackend({ 'plan:current_schedule': () => tonight });
            const { container } = renderDisplay();
            await userEvent.click(await screen.findByRole('button', { name: /^M 81, planned/ }));
            await userEvent.click(screen.getByRole('group', { name: 'M 51' }));
            const selected = selectedElements(container);
            expect(selected).toHaveLength(1);
            expect(selected[0]).toHaveClass('imaging-card');
            await userEvent.click(screen.getByRole('button', { name: /^Edit row 1 of M 51/ }));
            await userEvent.click(screen.getByRole('button', { name: 'Remove' }));
            await waitFor(() => expect(callBackendMock).toHaveBeenCalledWith(
                'plan:edit_observation', { observation_id: 's1', exposures: [], expected_revision: 4 }, expect.anything()
            ));
        });

        /** The row drops a finished target; the planner must then only show it. */
        it('shows a picked target that finishes as read only, and changes nothing', async () => {
            let member: Observation = queued;
            answerBackend({ 'plan:current_schedule': () => ({ ...tonight, observations: [member] }) });
            const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
            const { container } = renderWithProviders(
                <QueryClientProvider client={client}><ObservationManager /></QueryClientProvider>
            );
            await userEvent.click(await screen.findByRole('group', { name: 'M 51' }));
            expect(screen.getByRole('button', { name: 'Add to List' })).toBeEnabled();
            member = { ...queued, status: 'complete', is_plan_fixed: true };
            await client.invalidateQueries();
            await waitFor(() => expect(container.querySelectorAll('.imaging-card')).toHaveLength(0));
            expect(screen.getByText('Image Planner – M 51')).toBeInTheDocument();
            expect(screen.queryByRole('button', { name: 'Add to List' })).not.toBeInTheDocument();
            expect(screen.queryByRole('button', { name: /row 1 of M 51/ })).not.toBeInTheDocument();
            expect(screen.queryByRole('button', { name: 'Test Image' })).not.toBeInTheDocument();
            expect(callBackendMock.mock.calls.some(([action]) => String(action).startsWith('plan:edit'))).toBe(false);
        });

        it('keeps the finished observations of past nights in the Complete tab', async () => {
            const past = { ...planned, id: 'c1', target_id: 'M 31', status: 'complete', night: '2026-10-03' };
            answerBackend({
                'plan:current_schedule': () => tonight,
                'plan:list_observations': (params: { status: string[] }) => (
                    params.status.includes('complete') ? [past, { ...past, id: 'c2', target_id: 'M 51' }] : []
                ),
            });
            renderDisplay();
            // Also a past night of a target that is in the queue now.
            expect(await screen.findByRole('tab', { name: /Complete.*2/ })).toBeInTheDocument();
        });

        it('lists a target finished tonight under Complete right away', async () => {
            const finished = { ...queued, id: 'done-tonight', target_id: 'M 1', status: 'complete' };
            answerBackend({ 'plan:current_schedule': () => ({ ...tonight, observations: [queued] }) });
            const before = renderDisplay();
            const count = Number((await screen.findByRole('tab', { name: /Complete.*\d/ })).textContent?.match(/\d+/)?.[0]);
            before.unmount();
            answerBackend({ 'plan:current_schedule': () => ({ ...tonight, observations: [queued, finished] }) });
            renderDisplay();
            const tab = await screen.findByRole('tab', { name: new RegExp(`Complete.*${count + 1}`) });
            // It has no card in the schedule any more.
            expect(screen.queryByRole('group', { name: 'M 1' })).not.toBeInTheDocument();
            await userEvent.click(tab);
            expect(screen.getByRole('button', { name: /^M 1, / })).toBeInTheDocument();
        });

        it('lists a queued observation only in the queue, and follows the selection there', async () => {
            let members = [queued];
            answerBackend({
                'plan:current_schedule': () => ({ ...tonight, observations: members }),
                'plan:add_to_tonight': () => {
                    members = [queued, planned];
                    return { ...tonight, observations: members };
                },
            });
            const { container } = renderDisplay();
            await userEvent.click(await screen.findByRole('group', { name: 'M 51' }));
            await waitFor(() => expect(selectedElements(container)).toHaveLength(1));
            expect(selectedElements(container)[0]).toHaveTextContent('M 51');
            expect(screen.getByRole('tab', { name: /Observations.*1/ })).toBeInTheDocument();
            await userEvent.click(screen.getByRole('button', { name: /^M 81, planned/ }));
            await userEvent.click(screen.getByRole('button', { name: 'Add M 81 to tonight' }));
            await waitFor(() => expect(container.querySelectorAll('.imaging-card')).toHaveLength(2));
            expect(screen.queryByRole('button', { name: /^M 81, planned/ })).not.toBeInTheDocument();
            expect(screen.getByRole('tab', { name: /Observations.*0/ })).toBeInTheDocument();
            expect(selectedElements(container)).toHaveLength(1);
            expect(selectedElements(container)[0]).toHaveTextContent('M 81');
        });

        it('picks the card being taken at the start, and a card with the keyboard', async () => {
            const running = { ...queued, id: 's2', target_id: 'M 13', status: 'running' };
            answerBackend({ 'plan:current_schedule': () => ({ ...tonight, observations: [queued, running] }) });
            const { container } = renderDisplay();
            await waitFor(() => expect(selectedElements(container)[0]).toHaveTextContent('M 13'));
            screen.getByRole('group', { name: 'M 51' }).focus();
            await userEvent.keyboard('{Enter}');
            expect(selectedElements(container)).toHaveLength(1);
            expect(selectedElements(container)[0]).toHaveTextContent('M 51');
        });

        it('takes an observation out with the revision last read', async () => {
            answerBackend({
                'plan:current_schedule': () => tonight,
                'plan:edit_schedule': () => ({ ...tonight, observations: [], revision: 3 }),
            });
            const { container } = renderDisplay();
            await userEvent.click(await screen.findByRole('button', { name: 'Remove M 51' }));
            await userEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Remove' }));
            await waitFor(() => expect(callBackendMock).toHaveBeenCalledWith(
                'plan:edit_schedule', { night: '2026-10-25', observation_ids: [], expected_revision: 2 }, expect.anything()
            ));
            await waitFor(() => expect(container.querySelectorAll('.imaging-card')).toHaveLength(0));
        });
    });

    describe('Delete', () => {
        /** Opens the observation and presses the X of its row. */
        async function openAndClickDelete() {
            await userEvent.click(await screen.findByRole('button', { name: /^M 81, planned/ }));
            await userEvent.click(screen.getByRole('button', { name: 'Delete M 81' }));
        }

        it('does nothing when the confirmation is cancelled', async () => {
            answerBackend();
            renderDisplay();
            await openAndClickDelete();
            await userEvent.click(screen.getByRole('button', { name: 'Cancel' }));
            expect(callBackendMock.mock.calls.some(([, params]) => params?.delete)).toBe(false);
            expect(screen.queryByText('Select a target')).not.toBeInTheDocument();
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
            await waitFor(() => expect(screen.getAllByText('Select a target').length).toBeGreaterThan(0));
        });

        it('shows a refused delete as an alert and keeps the selection', async () => {
            answerBackend({ 'plan:edit_observation': () => { throw new Error('revision conflict'); } });
            renderDisplay();
            await openAndClickDelete();
            await userEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Delete' }));
            expect(await screen.findByRole('alert')).toHaveTextContent('revision conflict');
            expect(screen.queryByText('Select a target')).not.toBeInTheDocument();
        });
    });
});

describe('ObservationManager note', () => {
    beforeEach(() => { callBackendMock.mockReset(); localStorage.clear(); });

    /** The calls so far that change the plan, or check or order tonight's schedule. */
    const writes = () => callBackendMock.mock.calls.map(([action]) => action as string).filter((action) => [
        'plan:create_observation', 'plan:edit_observation', 'plan:plan_again', 'plan:add_to_tonight',
        'plan:edit_schedule', 'plan:arrange_schedule',
    ].includes(action));

    /** Opens the row of M 81 and gives its note field. */
    async function openNote() {
        await userEvent.click(await screen.findByRole('button', { name: 'Show the exposures of M 81' }));
        return screen.getByRole('textbox', { name: 'Note for M 81' });
    }

    it('saves only the note from a row, and keeps what is typed in the planner', async () => {
        let stored: Observation = { ...planned };
        answerBackend({
            'plan:list_observations': (params) => (!params.target && params.status.includes('planned') ? [stored] : []),
            'plan:edit_observation': (params) => {
                stored = { ...stored, notes: params.notes, revision: 5 };
                return stored;
            },
        });
        renderDisplay();
        const field = await openNote();
        const count = screen.getAllByRole('spinbutton')[0] as HTMLInputElement;
        fireEvent.change(count, { target: { value: '25' } });
        await userEvent.type(field, 'Why I want this');
        await userEvent.tab();
        await waitFor(() => expect(callBackendMock).toHaveBeenCalledWith(
            'plan:edit_observation', { observation_id: 'p1', notes: 'Why I want this', expected_revision: 4 },
            expect.anything()
        ));
        await waitFor(() => expect(field).toHaveValue('Why I want this'));
        expect(count).toHaveValue(25);
        expect(writes()).toEqual(['plan:edit_observation']);
    });

    it('keeps a refused note in the field and says why', async () => {
        answerBackend({ 'plan:edit_observation': () => { throw new Error('A session is running.'); } });
        renderDisplay();
        const field = await openNote();
        await userEvent.type(field, 'Kept');
        await userEvent.tab();
        expect(await screen.findByRole('alert')).toHaveTextContent('Could not save the observation: A session is running.');
        expect(field).toHaveValue('Kept');
    });

    it('saves a note typed for an observation in the queue, from the planner', async () => {
        const queued: Observation = { ...planned, id: 'q1', target_id: 'M 57' };
        const schedule: ObservationSchedule = {
            id: 's1', night: '2026-12-30', configuration_id: 'c', status: 'planned', revision: 1, observations: [queued],
        };
        answerBackend({
            'plan:current_schedule': () => schedule,
            'plan:edit_observation': (params) => ({ ...queued, notes: params.notes, revision: 5 }),
        });
        renderDisplay();
        await userEvent.click(await screen.findByRole('group', { name: 'M 57' }));
        await userEvent.type(screen.getByRole('textbox', { name: 'Note for M 57' }), 'Ring');
        await userEvent.tab();
        await waitFor(() => expect(callBackendMock).toHaveBeenCalledWith(
            'plan:edit_observation', { observation_id: 'q1', notes: 'Ring', expected_revision: 4 }, expect.anything()
        ));
    });
});
