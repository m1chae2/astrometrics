/**
 * @file test_observationEditor.test.tsx
 * @description Tests of the observation editor: the empty state, the exposure rows, adding and
 * removing rows, and an observation whose plan is fixed because it has pictures.
 */
import React from 'react';
import { describe, it, expect, vi } from 'vitest';
import { fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ObservationEditor, ObservationEditorProps } from '../ObservationEditor';
import { captureTestFrame } from '../../common/services/imaging/captureService';
import { FilterType, FrameType, Observation } from '../../common/types/backendTypes';

vi.mock('../LastImageViewer', () => ({
    LastImageViewer: ({ actions }: { actions?: React.ReactNode }) => <div>Last Image stub{actions}</div>,
}));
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
        onChangeDither: vi.fn(),
        ...overrides,
    };
    render(<ObservationEditor {...props} />);
    return props;
}

describe('ObservationEditor', () => {
    it('shows the empty state in the planner when nothing is chosen', () => {
        renderEditor(null);
        expect(screen.getAllByText('Select a target')).toHaveLength(1);
        expect(screen.queryByRole('button', { name: 'Add to Tonight' })).not.toBeInTheDocument();
    });

    it('names the target it works on in its title', () => {
        renderEditor(sample);
        expect(screen.getByText(`Image Planner – ${sample.target_id}`)).toBeInTheDocument();
    });

    it('saves the loaded row, or leaves it with Cancel', async () => {
        const onEditingIndexChange = vi.fn();
        const props = renderEditor(sample, { editingIndex: 0, onEditingIndexChange });
        expect(screen.queryByRole('button', { name: 'Add to List' })).not.toBeInTheDocument();
        await userEvent.click(screen.getByRole('button', { name: 'Save' }));
        expect(props.onUpdateExposure).toHaveBeenCalledWith(0, expect.objectContaining({ count: 10 }));
        await userEvent.click(screen.getByRole('button', { name: 'Cancel' }));
        expect(onEditingIndexChange).toHaveBeenLastCalledWith(null);
    });

    it('takes the loaded row out with Remove, and leaves it with Escape', async () => {
        const onEditingIndexChange = vi.fn();
        const props = renderEditor(sample, { editingIndex: 0, onEditingIndexChange });
        await userEvent.click(screen.getByRole('button', { name: 'Remove' }));
        expect(props.onRemoveExposure).toHaveBeenCalledWith(0);
        expect(onEditingIndexChange).toHaveBeenLastCalledWith(null);
        onEditingIndexChange.mockClear();
        await userEvent.keyboard('{Escape}');
        expect(onEditingIndexChange).toHaveBeenCalledWith(null);
    });

    it('adds a row through the Image Planner', async () => {
        const props = renderEditor(sample);
        await userEvent.click(screen.getByRole('button', { name: 'Add to List' }));
        expect(props.onAddExposure).toHaveBeenCalledWith(expect.objectContaining({ frameType: FrameType.LIGHT, count: 1, exposureS: 60 }));
    });

    it('sets the dither with one choice, and shows its size only while on', async () => {
        const props = renderEditor(sample);
        expect(screen.queryByRole('tab')).not.toBeInTheDocument();
        expect(screen.getByRole('spinbutton', { name: 'Dither scale in pixels' })).toHaveValue(4);
        await userEvent.click(screen.getByRole('button', { name: /^Dither:/ }));
        await userEvent.click(screen.getByRole('button', { name: 'Off' }));
        expect(props.onChangeDither).toHaveBeenCalledWith({ enabled: false, everyNFrames: 3, pixels: 4 });
    });

    it('takes the test image with the values of the row being edited', async () => {
        availability.canCommand = true;
        vi.mocked(captureTestFrame).mockResolvedValue('job-1');
        renderEditor(sample, { editingIndex: 0 });
        await userEvent.click(screen.getByRole('button', { name: 'Test Image' }));
        expect(captureTestFrame).toHaveBeenLastCalledWith(expect.objectContaining({ exposureS: 300 }));
    });

    it('keeps what is typed in a row being edited when the display is drawn again', async () => {
        const props: ObservationEditorProps = {
            edited: sample, onAddExposure: vi.fn(), onUpdateExposure: vi.fn(), onRemoveExposure: vi.fn(),
            onChangeDither: vi.fn(), editingIndex: 0,
        };
        const { rerender } = render(<ObservationEditor {...props} />);
        const count = screen.getAllByRole('spinbutton')[1] as HTMLInputElement;
        expect(count.value).toBe('10');
        fireEvent.change(count, { target: { value: '25' } });
        rerender(<ObservationEditor {...props} edited={structuredClone(sample)} />);
        expect((screen.getAllByRole('spinbutton')[1] as HTMLInputElement).value).toBe('25');
    });

    it('says why an observation was left out', () => {
        renderEditor({ ...sample, status: 'incomplete', reason: 'Left out tonight: it was too low.' });
        expect(screen.getByText('Left out tonight: it was too low.')).toBeInTheDocument();
    });

    it('adds the missing darks with a checkbox, and takes them out again', async () => {
        const light = { frameType: FrameType.LIGHT, filter: FilterType.L, exposureS: 300, count: 5 };
        const dark = { frameType: FrameType.DARK, exposureS: 300, count: 20 };
        const onSetExposures = vi.fn();
        const { unmount } = render(<ObservationEditor
            edited={{ ...sample, plan: { exposures: [light] }, missing_calibration: [dark] }}
            onAddExposure={vi.fn()} onUpdateExposure={vi.fn()} onRemoveExposure={vi.fn()} onChangeDither={vi.fn()}
            onSetExposures={onSetExposures}
        />);
        await userEvent.click(screen.getByRole('checkbox', { name: 'Add missing darks' }));
        expect(onSetExposures).toHaveBeenLastCalledWith([light, dark]);
        unmount();
        renderEditor({ ...sample, plan: { exposures: [light, dark] } }, { onSetExposures });
        await userEvent.click(screen.getByRole('checkbox', { name: 'Add missing darks' }));
        expect(onSetExposures).toHaveBeenLastCalledWith([light]);
    });

    it('offers no darks checkbox when nothing is missing', () => {
        renderEditor(sample, { onSetExposures: vi.fn() });
        expect(screen.queryByRole('checkbox', { name: 'Add missing darks' })).not.toBeInTheDocument();
    });

    it('offers no Add to Tonight: Add in the list is the one way', () => {
        renderEditor(sample);
        expect(screen.queryByRole('button', { name: 'Add to Tonight' })).not.toBeInTheDocument();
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
        renderEditor(taken, { onPlanAgain });
        expect(screen.queryByText(/cannot change/)).not.toBeInTheDocument();
        expect(screen.getByRole('table', { name: 'Exposures of M 81' })).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /^(Edit|Remove) row/ })).not.toBeInTheDocument();
        for (const name of ['Add to List', 'Save']) {
            expect(screen.queryByRole('button', { name })).not.toBeInTheDocument();
        }
        await userEvent.click(screen.getByRole('button', { name: 'Plan Again' }));
        expect(onPlanAgain).toHaveBeenCalledWith(taken);
    });

    it('shows only the rows of the observation being taken', () => {
        renderEditor({ ...sample, status: 'running' }, { isTonight: true, onPlanAgain: vi.fn() });
        expect(screen.getByRole('table', { name: 'Exposures of M 81' })).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Plan Again' })).not.toBeInTheDocument();
        expect(screen.queryByText(/cannot change/)).not.toBeInTheDocument();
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
