/**
 * @file test_observationEditor.test.tsx
 * @description Tests of the observation editor: the empty state, the exposure rows, adding and
 * removing rows, Add to Tonight, and an observation whose plan is fixed because it has pictures.
 */
import React from 'react';
import { describe, it, expect, vi } from 'vitest';
import { fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ObservationEditor, ObservationEditorProps } from '../ObservationEditor';
import { captureTestFrame } from '../../common/services/imaging/captureService';
import { FilterType, FrameType, Observation } from '../../common/types/backendTypes';

vi.mock('../LastImageViewer', () => ({ LastImageViewer: () => <div>Last Image stub</div> }));
/** The configured filters `system:filters` returns, as the library names them. */
const configuredFilters = vi.hoisted(() => ({ list: ['Luminance', 'Star Analyzer 200'] as string[] }));
vi.mock('../hooks/useAvailableFilters', () => ({
    useAvailableFilters: () => ({ filters: configuredFilters.list, loading: false, error: null }),
}));
vi.mock('../../common/services/imaging/captureService', () => ({ captureTestFrame: vi.fn() }));

/** What the mocked policy answers; tests change it. */
const availability = vi.hoisted(() => ({ canCommand: true, reason: 'Checking who is running the telescope…' }));
vi.mock('../../common/hooks/useCommandAvailability', () => ({
    useCommandAvailability: () => ({ ...availability, delegations: [], isChecking: false, canCommandCapability: () => availability.canCommand, reasonForCapability: () => availability.reason }),
}));

const sample: Observation = {
    id: 'p1', target_id: 'M 81', status: 'planned',
    plan: {
        exposures: [{ frameType: FrameType.LIGHT, filter: FilterType.Ha, count: 10, exposureS: 300 }],
        dither: { enabled: true, everyNFrames: 3, pixels: 4 },
    },
};

/** Renders the editor with mock callbacks. */
function renderEditor(edited: Observation | null, overrides: Partial<ObservationEditorProps> = {}) {
    const props: ObservationEditorProps = {
        edited,
        onAddExposure: vi.fn(), onUpdateExposure: vi.fn(), onRemoveExposure: vi.fn(),
        onChangeDither: vi.fn(), onAddToTonight: vi.fn(),
        ...overrides,
    };
    render(<ObservationEditor {...props} />);
    return props;
}

describe('ObservationEditor', () => {
    it('shows the empty state in both editor panels when nothing is chosen', () => {
        renderEditor(null);
        expect(screen.getAllByText('Choose an observation or New Observation')).toHaveLength(2);
        expect(screen.queryByRole('button', { name: 'Add to Tonight' })).not.toBeInTheDocument();
    });

    it('shows the exposure rows of the passed observation', () => {
        renderEditor(sample);
        const table = screen.getByRole('table');
        expect(within(table).getByText('300 s')).toBeInTheDocument();
        expect(within(table).getByText('Ha')).toBeInTheDocument();
    });

    it('adds a row through the Image Planner', async () => {
        const props = renderEditor(sample);
        await userEvent.click(screen.getByRole('button', { name: 'Add to List' }));
        expect(props.onAddExposure).toHaveBeenCalledWith(expect.objectContaining({ frameType: FrameType.LIGHT, count: 1, exposureS: 60 }));
    });

    it('removes a row', async () => {
        const props = renderEditor(sample);
        await userEvent.click(screen.getByRole('button', { name: 'Remove row 1' }));
        expect(props.onRemoveExposure).toHaveBeenCalledWith(0);
    });

    it('edits the dither on the Dither tab', async () => {
        const props = renderEditor(sample);
        await userEvent.click(screen.getByRole('tab', { name: 'Dither' }));
        await userEvent.click(screen.getByRole('checkbox', { name: 'Dither between frames' }));
        expect(props.onChangeDither).toHaveBeenCalledWith({ enabled: false, everyNFrames: 3, pixels: 4 });
    });

    it('keeps what is typed in a row being edited when the display is drawn again', async () => {
        const props: ObservationEditorProps = {
            edited: sample, onAddExposure: vi.fn(), onUpdateExposure: vi.fn(), onRemoveExposure: vi.fn(),
            onChangeDither: vi.fn(), onAddToTonight: vi.fn(),
        };
        const { rerender } = render(<ObservationEditor {...props} />);
        await userEvent.click(screen.getByRole('button', { name: /edit/i }));
        const count = screen.getAllByRole('spinbutton')[0] as HTMLInputElement;
        expect(count.value).toBe('10');
        fireEvent.change(count, { target: { value: '25' } });
        rerender(<ObservationEditor {...props} edited={structuredClone(sample)} />);
        expect((screen.getAllByRole('spinbutton')[0] as HTMLInputElement).value).toBe('25');
    });

    it('greys Add to Tonight when the observation is there already', () => {
        renderEditor(sample, { isTonight: true });
        expect(screen.getByRole('button', { name: 'Add to Tonight' })).toBeDisabled();
    });

    it('adds the observation to tonight', async () => {
        const props = renderEditor(sample);
        await userEvent.click(screen.getByRole('button', { name: 'Add to Tonight' }));
        expect(props.onAddToTonight).toHaveBeenCalledWith(sample);
    });

    it('shows Luminance as L and puts Delete Observation in the Image List header', () => {
        renderEditor(
            { ...sample, plan: { exposures: [{ frameType: FrameType.LIGHT, filter: 'Luminance' as FilterType, exposureS: 60, count: 2 }] } },
            { onDelete: vi.fn() },
        );
        expect(within(screen.getByRole('table')).getByText('L')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Delete Observation' })).toBeInTheDocument();
        expect(screen.queryByText('No exposure rows yet. Add one with the Image Planner above.')).not.toBeInTheDocument();
    });

    it('says how to add a row when there is none', () => {
        renderEditor({ ...sample, plan: { exposures: [] } });
        expect(screen.getByText('No exposure rows yet. Add one with the Image Planner above.')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Add to Tonight' })).toBeEnabled();
    });

    it('says how many frames a past observation has, and how many were set aside', () => {
        const captured = {
            frame_count: 121, frames_excluded: 1, exposure_s: 3600, planned_fraction: 1,
            started_at: '2026-10-20T01:00:00Z', ended_at: '2026-10-20T02:00:00Z',
        };
        renderEditor({ ...sample, status: 'complete', captured });
        expect(screen.getByText('121 frames, 1 set aside')).toBeInTheDocument();
    });

    it('offers the configured filters by short name, SPEC included', async () => {
        const props = renderEditor(sample);
        await userEvent.click(screen.getByRole('button', { name: /^Filter:/ }));
        const menu = screen.getByRole('group', { name: 'Filter' });
        expect(within(menu).getAllByRole('button').map((option) => option.textContent)).toEqual(['L', 'SPEC']);
        await userEvent.click(within(menu).getByRole('button', { name: 'SPEC' }));
        await userEvent.click(screen.getByRole('button', { name: 'Add to List' }));
        expect(props.onAddExposure).toHaveBeenCalledWith(expect.objectContaining({ filter: 'Star Analyzer 200' }));
    });

    it('says where to set filters when none are configured', () => {
        configuredFilters.list = [];
        renderEditor(sample);
        expect(screen.getByText('No filters set. Add them in Settings, Observatory, Filters.')).toBeInTheDocument();
        configuredFilters.list = ['Luminance', 'Star Analyzer 200'];
    });

    it('offers Plan Again and no changes when the observation has pictures', async () => {
        const taken: Observation = {
            ...sample,
            status: 'complete',
            captured: {
                frame_count: 10, frames_excluded: 0, exposure_s: 3000, planned_fraction: 1,
                started_at: '2026-10-25T21:00:00Z', ended_at: '2026-10-25T22:00:00Z',
            },
        };
        const onPlanAgain = vi.fn();
        renderEditor(taken, { onDelete: vi.fn(), onPlanAgain });
        expect(screen.getByText(/its plan cannot change/)).toBeInTheDocument();
        expect(screen.getByText('300 s')).toBeInTheDocument();
        for (const name of ['Add to List', 'Remove row 1', 'Edit row 1', 'Delete Observation']) {
            expect(screen.queryByRole('button', { name })).not.toBeInTheDocument();
        }
        await userEvent.click(screen.getByRole('button', { name: 'Plan Again' }));
        expect(onPlanAgain).toHaveBeenCalledWith(taken);
    });

    it('shows a refused save as an alert', () => {
        renderEditor(sample, { errorMessage: 'Could not save the observation: revision conflict' });
        expect(screen.getByRole('alert')).toHaveTextContent('revision conflict');
    });

    it('sends a test image when the app is in command', async () => {
        availability.canCommand = true;
        vi.mocked(captureTestFrame).mockResolvedValue('job-1');
        renderEditor(sample);
        await userEvent.click(screen.getByRole('button', { name: 'Test Image' }));
        expect(captureTestFrame).toHaveBeenCalled();
    });

    it('greys Test Image while another program controls the equipment and explains why', async () => {
        availability.canCommand = false;
        availability.reason = 'Equipment commands are off. Another program controls the equipment.';
        vi.mocked(captureTestFrame).mockClear();
        renderEditor(sample);
        const button = screen.getByRole('button', { name: 'Test Image' });
        expect(button).toBeDisabled();
        expect(button).toHaveAttribute('aria-disabled', 'true');
        await userEvent.click(button);
        expect(captureTestFrame).not.toHaveBeenCalled();
        await userEvent.click(screen.getByRole('button', { name: 'Why unavailable?' }));
        expect(screen.getByRole('note')).toHaveTextContent('Another program controls the equipment');
        availability.canCommand = true;
    });
});
