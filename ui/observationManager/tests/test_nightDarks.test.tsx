/**
 * @file test_nightDarks.test.tsx
 * @description Tests of the calibration frames that a night holds of its own, with no target: the Add
 * Calibration form of the Observation Schedule with its Type menu, the lines of the Calibration card, and
 * what the Observation Manager sends the backend to add, change and remove them. The backend is mocked.
 */
import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { renderWithProviders } from '../../common/tests/testUtils';
import { ExecutionQueue } from '../ExecutionQueue';
import { ObservationManager } from '../ObservationManager';
import { isOfDarkLine, isOwnDarkLine } from '../observationModel';
import { DarkRow, ExposureRequest, FrameType, Observation, ObservationSchedule } from '../../common/types/backendTypes';

const callBackendMock = vi.fn();
let session: unknown = null;

vi.mock('../../common/services/backendApi', async (importOriginal) => ({
    ...(await importOriginal<object>()),
    callBackend: (...args: unknown[]) => callBackendMock(...args),
}));
vi.mock('../hooks/useTargetVisibility', () => ({
    useTargetVisibility: () => ({ visibleTargets: [], loaded: true, error: null }),
}));
vi.mock('../../common/context/AstrometricsContext', () => ({
    useAstrometrics: () => ({ activeJobs: [], processing: [], connected: true, hasSystemState: true, session }),
    useOptionalAstrometrics: () => undefined,
}));
vi.mock('../ImageQualityPanel', () => ({ ImageQualityPanel: () => null }));
vi.mock('../LastImageViewer', () => ({ LastImageViewer: () => null }));
vi.mock('../../common/hooks/useTargetListLogic', () => ({
    useTargetListLogic: () => ({ items: [], filterText: '', setFilterText: vi.fn(), isLoading: false }),
}));
vi.mock('../../common/utils/appBootReadiness', () => ({ useReportModeReady: vi.fn() }));

/** A dark row, a row of light pictures, and the line the backend merges the dark rows into. */
const dark = { frame_type: FrameType.DARK, count: 20, exposure_s: 600 };
const light = { frame_type: FrameType.LIGHT, count: 10, exposure_s: 60 };
const line = { exposure_s: 600, gain: 100, offset: 30, binning: 1, count: 20, frames_taken: 3 };
const own = { ...dark, gain: 100, offset: 30, binning: 1 };

/** Builds an observation of tonight from its rows. */
const observation = (id: string, targetId: string, exposures: object[]): Observation => ({
    id, target_id: targetId, status: 'planned', night: '2026-10-25', revision: 2, plan: { exposures },
} as Observation);

/** The merged lines of a night with flats, darks and bias frames. */
const calibrationLines = [
    { frame_type: 'FLAT', filter: 'Luminance', exposure_s: null, count: 30, frames_taken: 0 },
    { frame_type: 'DARK', filter: 'None', exposure_s: 600, count: 20, frames_taken: 0 },
    { frame_type: 'BIAS', filter: 'None', exposure_s: null, count: 30, frames_taken: 0 },
] as DarkRow[];

/** A night of its own darks, with what else a test gives it. */
const night = (extra: Partial<ObservationSchedule> = {}): ObservationSchedule => ({
    id: 's1', night: '2026-10-25', configuration_id: 'c', status: 'planned', revision: 3,
    observations: [], calibration: [own], night_darks: [line], checklist: [], ...extra,
} as ObservationSchedule);

/** Renders the strip alone. */
function renderQueue(overrides: Partial<React.ComponentProps<typeof ExecutionQueue>> = {}) {
    const props: React.ComponentProps<typeof ExecutionQueue> = {
        tonight: night(), onRemove: vi.fn(), onEdit: vi.fn(), onReorder: vi.fn(), onSchedule: vi.fn(),
        onRemoveDarks: vi.fn(), onSaveDarks: vi.fn(), onRemoveDarkLine: vi.fn(), ...overrides,
    };
    render(<ExecutionQueue {...props} />);
    return props;
}

const darksCard = () => screen.getByRole('group', { name: 'Calibration' });
const addDarks = () => screen.queryByRole('button', { name: 'Add Calibration' });
const openLine = () => userEvent.click(within(darksCard()).getByRole('button', { name: /^Edit row 1 of Calibration/ }));

beforeEach(() => { callBackendMock.mockReset(); session = null; localStorage.clear(); });

describe('the darks of the night in the Observation Schedule', () => {
    it('adds darks from the form with an exposure and a count, with no target', async () => {
        const props = renderQueue({ tonight: null });
        await userEvent.click(addDarks()!);
        const form = screen.getByRole('group', { name: 'Add calibration' });
        fireEvent.change(within(form).getByRole('spinbutton', { name: 'Exposure (s)' }), { target: { value: '300' } });
        fireEvent.change(within(form).getByRole('spinbutton', { name: 'Count' }), { target: { value: '12' } });
        await userEvent.click(within(form).getByRole('button', { name: 'Add' }));
        expect(props.onSaveDarks).toHaveBeenCalledWith({ frameType: FrameType.DARK, exposureS: 300, filter: 'None', count: 12 }, null);
        expect(screen.queryByRole('group', { name: 'Add calibration' })).not.toBeInTheDocument();
    });

    it('starts the form with the longest exposure of tonight, and takes no empty count', async () => {
        renderQueue({ tonight: night({ observations: [observation('a', 'M 81', [light])] }) });
        await userEvent.click(addDarks()!);
        expect(screen.getByRole('spinbutton', { name: 'Exposure (s)' })).toHaveValue(60);
        fireEvent.change(screen.getByRole('spinbutton', { name: 'Count' }), { target: { value: '0' } });
        expect(screen.getByRole('button', { name: 'Add' })).toBeDisabled();
        fireEvent.keyDown(screen.getByRole('spinbutton', { name: 'Count' }), { key: 'Escape' });
        expect(addDarks()).toBeEnabled();
    });

    it('cannot add while a session holds the controls', () => {
        session = { controls_locked: true, state: 'running', can: {} };
        renderQueue();
        expect(addDarks()).toBeDisabled();
        expect(within(darksCard()).queryByRole('button', { name: /^Edit/ })).not.toBeInTheDocument();
    });

    it('is not offered for a plan from a backend that knows no such darks', () => {
        renderQueue({ tonight: night({ calibration: undefined }) });
        expect(addDarks()).not.toBeInTheDocument();
        expect(within(darksCard()).queryByRole('button', { name: /^Edit/ })).not.toBeInTheDocument();
    });

    it('reads as a night with no targets, with its time and its card', () => {
        session = { can: { start: true }, state: 'idle', night_left_s: 12000, night_ends_at: null };
        renderQueue();
        expect(screen.getByRole('button', { name: 'Auto schedule' })).toBeEnabled();
        expect(screen.getByRole('button', { name: 'Start' })).toBeEnabled();
        expect(screen.getByText(/planned$/)).toBeInTheDocument();
        expect(within(darksCard()).getByRole('progressbar')).toHaveAttribute('aria-valuetext', '3 of 20');
        expect(screen.queryByText(/Nothing/)).not.toBeInTheDocument();
    });

    it('reads as a night with no targets with an observation of darks alone', () => {
        renderQueue({ tonight: night({ observations: [observation('d', 'NGC 2903', [dark])], calibration: [] }) });
        expect(screen.getByRole('button', { name: 'Auto schedule' })).toBeInTheDocument();
    });

    it('changes and removes its line in the form', async () => {
        const props = renderQueue();
        await openLine();
        const form = screen.getByRole('group', { name: 'Change calibration' });
        expect(within(form).getByRole('spinbutton', { name: 'Count' })).toHaveValue(20);
        expect(within(darksCard()).getByRole('button', { name: /^Edit row 1/ })).toHaveAttribute('aria-pressed', 'true');
        fireEvent.change(within(form).getByRole('spinbutton', { name: 'Count' }), { target: { value: '30' } });
        await userEvent.click(within(form).getByRole('button', { name: 'Save' }));
        expect(props.onSaveDarks).toHaveBeenCalledWith({ frameType: FrameType.DARK, exposureS: 600, filter: 'None', count: 30 }, line);

        await openLine();
        await userEvent.click(screen.getByRole('button', { name: 'Remove' }));
        expect(props.onRemoveDarkLine).toHaveBeenCalledWith(line);
    });

    it('adds flats through a picked filter, and bias frames, from the Type menu', async () => {
        callBackendMock.mockImplementation(async (action: string) => (
            action === 'system:filters' ? ['Luminance', 'Star Analyzer 200'] : null
        ));
        const props = renderQueue({ tonight: null });
        await userEvent.click(addDarks()!);
        await userEvent.click(screen.getByRole('button', { name: 'Type: Darks' }));
        await userEvent.click(screen.getByRole('button', { name: 'Flats' }));
        expect(screen.queryByRole('spinbutton', { name: 'Exposure (s)' })).not.toBeInTheDocument();
        expect(screen.getByRole('spinbutton', { name: 'Count' })).toHaveValue(30);
        await userEvent.click(await screen.findByRole('button', { name: 'Filter: L' }));
        await userEvent.click(screen.getByRole('button', { name: 'SPEC' }));
        await userEvent.click(screen.getByRole('button', { name: 'Add' }));
        expect(props.onSaveDarks).toHaveBeenLastCalledWith(
            { frameType: FrameType.FLAT, exposureS: 60, filter: 'Star Analyzer 200', count: 30 }, null,
        );

        await userEvent.click(addDarks()!);
        await userEvent.click(screen.getByRole('button', { name: 'Type: Darks' }));
        await userEvent.click(screen.getByRole('button', { name: 'Bias' }));
        expect(screen.queryByRole('spinbutton', { name: 'Exposure (s)' })).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /^Filter/ })).not.toBeInTheDocument();
        await userEvent.click(screen.getByRole('button', { name: 'Add' }));
        expect(props.onSaveDarks).toHaveBeenLastCalledWith(
            expect.objectContaining({ frameType: FrameType.BIAS, count: 30 }), null,
        );
    });

    it('writes one line for each type', () => {
        renderQueue({ tonight: night({ night_darks: calibrationLines }) });
        const card = within(darksCard());
        for (const text of ['30 × L Flat', '20 × 600 s Dark', '30 × Bias']) {
            expect(card.getByText(text)).toBeInTheDocument();
        }
    });

    it.each([
        'Put the light on the telescope, then press Resume.',
        'Too bright. Dim the light, then press Resume.',
        'Too dim. Brighten the light, then press Resume.',
        'Cover the telescope, then press Resume.',
    ])('says on the card what to do while it waits: %s', (message) => {
        session = { controls_locked: true, state: 'paused', target_name: 'Calibration', message, can: {} };
        renderQueue({ tonight: night({ night_darks: calibrationLines }) });
        expect(within(darksCard()).getByText(message.slice(0, -1))).toBeInTheDocument();
    });

    it('reads paused, with no sentence, after a pause of yours', () => {
        session = {
            controls_locked: true, state: 'paused', step: 'waiting', target_name: 'Calibration', message: null,
            can: {},
        };
        renderQueue({ tonight: night({ night_darks: calibrationLines }) });
        const card = within(darksCard());
        expect(card.getByText('Paused')).toBeInTheDocument();
        expect(card.queryByText('After the targets')).not.toBeInTheDocument();
        expect(card.queryByText(/then press Resume/)).not.toBeInTheDocument();
    });

    it('tells a flat line by its filter and a bias line by its type alone', () => {
        const [flats, , bias] = calibrationLines;
        const flat = { frame_type: FrameType.FLAT, filter: 'Luminance', exposure_s: null, count: 30 };
        expect(isOfDarkLine(flat as unknown as ExposureRequest, flats)).toBe(true);
        expect(isOfDarkLine({ ...flat, filter: 'Star Analyzer 200' } as unknown as ExposureRequest, flats)).toBe(false);
        expect(isOfDarkLine(flat as unknown as ExposureRequest, bias)).toBe(false);
        expect(isOfDarkLine({ frame_type: FrameType.BIAS, exposure_s: 0.001, count: 5 } as unknown as ExposureRequest, bias)).toBe(true);
    });

    it('tells the rows of a line, and whose line it is', () => {
        expect(isOfDarkLine(dark, line)).toBe(true);
        expect(isOfDarkLine({ ...dark, gain: 0 }, line)).toBe(false);
        expect(isOfDarkLine({ ...dark, exposure_s: 300 }, line)).toBe(false);
        const more = observation('d', 'NGC 2903', [{ ...own, count: 40 }]);
        expect(isOwnDarkLine(line, [], [own])).toBe(true);
        expect(isOwnDarkLine(line, [more], [own])).toBe(false);
        expect(isOwnDarkLine(line, [more], [])).toBe(false);
    });
});

/** Renders the whole display over a backend that answers with a plan. */
function renderDisplay(tonight: ObservationSchedule | null, filters: string[] = []) {
    callBackendMock.mockImplementation(async (action: string, params: any) => {
        if (action === 'system:filters') return filters;
        if (action === 'plan:current_schedule') return tonight;
        if (action === 'plan:list_observations') return [];
        if (action === 'plan:edit_observation') {
            return { id: params.observation_id, revision: 3, plan: { exposures: params.exposures } };
        }
        if (action === 'plan:edit_schedule') return tonight ?? night();
        return null;
    });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    renderWithProviders(<QueryClientProvider client={client}><ObservationManager /></QueryClientProvider>);
}

/** The parameters of the calls of one method. */
const callsOf = (method: string) => callBackendMock.mock.calls.filter(([action]) => action === method)
    .map(([, params]) => params);

/** Confirms the removal of every dark. */
async function removeAll() {
    await userEvent.click(await screen.findByRole('button', { name: 'Remove Calibration' }));
    await userEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Remove' }));
}

/** Fills the Add Darks form and saves it. */
async function add(exposureS: number, count: number) {
    await userEvent.click(await screen.findByRole('button', { name: 'Add Calibration' }));
    fireEvent.change(screen.getByRole('spinbutton', { name: 'Exposure (s)' }), { target: { value: String(exposureS) } });
    fireEvent.change(screen.getByRole('spinbutton', { name: 'Count' }), { target: { value: String(count) } });
    await userEvent.click(within(screen.getByRole('group', { name: 'Add calibration' })).getByRole('button', { name: 'Add' }));
}

describe('what the display sends for darks', () => {
    it('adds darks to a night that has no plan yet', async () => {
        renderDisplay(null);
        await screen.findByText('Nothing planned for tonight');
        await add(600, 20);
        await waitFor(() => expect(callsOf('plan:edit_schedule')).toEqual([{ calibration: [dark] }]));
    });

    it('adds them to the darks that tonight holds, against its revision', async () => {
        renderDisplay(night());
        await add(300, 5);
        await waitFor(() => expect(callsOf('plan:edit_schedule')).toEqual([{
            night: '2026-10-25', expected_revision: 3,
            calibration: [own, { frame_type: FrameType.DARK, exposure_s: 300, count: 5 }],
        }]));
    });

    it('takes out every calibration row, and an observation that held nothing else', async () => {
        const holder = observation('d', 'NGC 2903', [dark]);
        const flat = { frame_type: FrameType.FLAT, filter: 'Luminance', count: 30, exposure_s: 0.5 };
        const bias = { frame_type: FrameType.BIAS, count: 30, exposure_s: 0.001 };
        const target = observation('b', 'M 13', [light, dark, flat, bias]);
        renderDisplay(night({ observations: [holder, target] }));
        await removeAll();
        await waitFor(() => expect(callsOf('plan:edit_schedule')).toEqual([{
            night: '2026-10-25', expected_revision: 3, observation_ids: ['b'], calibration: [],
        }]));
        expect(callsOf('plan:edit_observation')).toEqual([
            { observation_id: 'd', exposures: [], expected_revision: 2 },
            { observation_id: 'b', exposures: [light], expected_revision: 2 },
        ]);
    });

    it('does the same for a backend that knows no darks of the night', async () => {
        const holder = observation('d', 'NGC 2903', [dark]);
        renderDisplay(night({ observations: [holder], calibration: undefined }));
        await removeAll();
        await waitFor(() => expect(callsOf('plan:edit_schedule')).toEqual([{
            night: '2026-10-25', expected_revision: 3, observation_ids: [],
        }]));
    });

    it('adds flats with no exposure, for it is found automatically', async () => {
        const flat = { frame_type: FrameType.FLAT, exposure_s: null, count: 30, filter: 'Luminance' };
        callBackendMock.mockReset();
        renderDisplay(night(), ['Luminance']);
        await userEvent.click(await screen.findByRole('button', { name: 'Add Calibration' }));
        await userEvent.click(screen.getByRole('button', { name: 'Type: Darks' }));
        await userEvent.click(screen.getByRole('button', { name: 'Flats' }));
        // The Image Planner has a filter menu of its own.
        const form = screen.getByRole('group', { name: 'Add calibration' });
        await within(form).findByRole('button', { name: 'Filter: L' });
        await userEvent.click(within(form).getByRole('button', { name: 'Add' }));
        await waitFor(() => expect(callsOf('plan:edit_schedule')).toEqual([{
            night: '2026-10-25', expected_revision: 3, calibration: [own, flat],
        }]));
    });

    it('changes a line of its own and keeps its settings', async () => {
        renderDisplay(night());
        await userEvent.click(await screen.findByRole('button', { name: /^Edit row 1 of Calibration/ }));
        fireEvent.change(screen.getByRole('spinbutton', { name: 'Count' }), { target: { value: '30' } });
        await userEvent.click(screen.getByRole('button', { name: 'Save' }));
        await waitFor(() => expect(callsOf('plan:edit_schedule')).toEqual([{
            night: '2026-10-25', expected_revision: 3, calibration: [{ ...own, count: 30 }],
        }]));
    });
});
