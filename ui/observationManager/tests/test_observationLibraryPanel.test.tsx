/**
 * @file test_observationLibraryPanel.test.tsx
 * @description Tests of the Observations panel: tabs with counts, cards, the loading, empty and
 * error states, the set times, the frames taken, and the Add Target search.
 */
import React from 'react';
import { readFileSync } from 'node:fs';
import { afterEach, describe, it, expect, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ObservationLibraryPanel, ObservationLibraryPanelProps } from '../ObservationLibraryPanel';
import {
    ExposureRequest, FilterType, FrameType, Observation, ObjectVisibility, ObservationChip,
} from '../../common/types/backendTypes';

/** What the mocked target list answers; tests change it. */
const targetList = vi.hoisted(() => ({ isError: false, refetchTargets: vi.fn() }));
vi.mock('../../common/hooks/useTargetListLogic', () => ({
    useTargetListLogic: () => ({
        items: [{ id: 'M_81', value: 'M_81', label: 'M 81' }, { id: 'M_82', value: 'M_82', label: 'M 82' }],
        filterText: '',
        setFilterText: vi.fn(),
        isLoading: false,
        ...targetList,
    }),
}));

const exposure = (filter: FilterType, count: number, exposureS: number): ExposureRequest => (
    { frame_type: FrameType.LIGHT, filter, count, exposure_s: exposureS }
);

const planned: Observation = {
    id: 'p1', target_id: 'M 81', status: 'planned',
    plan: { exposures: [exposure(FilterType.L, 20, 60), exposure(FilterType.Ha, 10, 300)] },
};
const suggested: Observation = {
    id: 'p2', target_id: 'M 13', status: 'suggested',
    plan: { exposures: [exposure(FilterType.L, 10, 60)] },
    suggestion: { reason: 'It has 25 min now.', confidence: 'estimate', noise_reduction_per_hour: 0.2 },
};

/** What the mocked visibility read answers; tests change it. */
const visibility = vi.hoisted(() => ({
    visibleTargets: [] as Partial<ObjectVisibility>[],
    loaded: false,
    error: null as string | null,
}));
// The picture table has its own tests; without pictures the plan stands in its place.
vi.mock('../ObservationFrames', () => ({
    ObservationFrames: ({ fallback }: { fallback: React.ReactNode }) => <>{fallback}</>,
}));
vi.mock('../hooks/useTargetVisibility', () => ({ useTargetVisibility: () => visibility }));

/** Renders the panel with defaults that tests override. */
function renderPanel(overrides: Partial<ObservationLibraryPanelProps> = {}) {
    const props: ObservationLibraryPanelProps = {
        lists: { suggested: [suggested], planned: [planned], complete: [] },
        isLoading: false, error: null, onRetry: vi.fn(), selectedObservationId: null,
        onSelectObservation: vi.fn(), onNewObservation: vi.fn(), onAddTarget: vi.fn(),
        ...overrides,
    };
    render(<ObservationLibraryPanel {...props} />);
    return props;
}

describe('ObservationLibraryPanel', () => {
    it('shows the three tabs with counts', () => {
        renderPanel();
        expect(screen.getByRole('tab', { name: /Observations \(2\)/ })).toBeInTheDocument();
        expect(screen.getByRole('tab', { name: /Complete \(0\)/ })).toBeInTheDocument();
    });

    it('shows a planned card with only the target name and selects it on click', async () => {
        const props = renderPanel();
        expect(screen.queryByText(/60 s/)).not.toBeInTheDocument();
        expect(screen.queryByText('No exposures yet')).not.toBeInTheDocument();
        await userEvent.click(screen.getByRole('button', { name: 'M 81, planned' }));
        expect(props.onSelectObservation).toHaveBeenCalledWith(planned);
    });

    it('marks the selected card', () => {
        renderPanel({ selectedObservationId: 'p1' });
        const card = screen.getByRole('button', { name: 'M 81, planned' });
        expect(card).toHaveAttribute('data-selected', 'true');
        expect(card).toHaveClass('card--selected');
    });

    it('shows the total exposure time of a plan', () => {
        const long = { ...planned, plan: { ...planned.plan, exposure_s: 5400 } } as Observation;
        renderPanel({ lists: { suggested: [], planned: [long], complete: [] } });
        expect(screen.getByText('1 h 30 min')).toBeInTheDocument();
    });

    it('shows the exposures of the opened row, and no sentence', async () => {
        renderPanel();
        await userEvent.click(screen.getByRole('tab', { name: /Observations/ }));
        await userEvent.click(screen.getByRole('button', { name: 'Show the exposures of M 13' }));
        expect(screen.getByRole('table', { name: 'Exposures of M 13' })).toBeInTheDocument();
        expect(screen.queryByText('It has 25 min now.')).not.toBeInTheDocument();
    });

    it('opens one row at a time, the user\'s own too, with its exposures and their buttons', async () => {
        const onEditRow = vi.fn();
        const onRemoveRow = vi.fn();
        renderPanel({ onEditRow, onRemoveRow });
        await userEvent.click(screen.getByRole('button', { name: 'Show the exposures of M 81' }));
        const table = screen.getByRole('table', { name: 'Exposures of M 81' });
        expect(within(table).getAllByRole('columnheader').map((head) => head.textContent)).toEqual(
            ['Type', 'Filter', 'Count', 'Exposure', 'Delay', '']
        );
        expect(within(table).getByText('20')).toBeInTheDocument();
        expect(within(table).getByText('300 s')).toBeInTheDocument();
        await userEvent.click(screen.getByRole('button', { name: 'Edit row 2 of M 81' }));
        expect(onEditRow).toHaveBeenCalledWith(planned, 1);
        await userEvent.click(screen.getByRole('button', { name: 'Remove row 1 of M 81' }));
        expect(onRemoveRow).toHaveBeenCalledWith(planned, 0);
        await userEvent.click(screen.getByRole('button', { name: 'Show the exposures of M 13' }));
        await waitFor(() => expect(screen.queryByRole('table', { name: 'Exposures of M 81' })).not.toBeInTheDocument());
        expect(screen.getByRole('table', { name: 'Exposures of M 13' })).toBeInTheDocument();
    });

    it('marks what the app suggested, and asks before it deletes one of the user\'s own', async () => {
        const onDelete = vi.fn();
        const onDismissSuggestion = vi.fn();
        renderPanel({ onDelete, onDismissSuggestion });
        expect(screen.getAllByText('Suggested')).toHaveLength(1);
        await userEvent.click(screen.getByRole('button', { name: 'Dismiss M 13' }));
        expect(onDismissSuggestion).toHaveBeenCalledWith(suggested);
        await userEvent.click(screen.getByRole('button', { name: 'Delete M 81' }));
        expect(onDelete).not.toHaveBeenCalled();
        await userEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Delete' }));
        expect(onDelete).toHaveBeenCalledWith(planned);
    });

    it('shows the empty state of a tab', async () => {
        renderPanel();
        await userEvent.click(screen.getByRole('tab', { name: /Complete/ }));
        expect(screen.getByText('No observations with pictures yet.')).toBeInTheDocument();
    });

    it('shows the loading state', () => {
        renderPanel({ isLoading: true });
        expect(screen.getByText('Loading observations')).toBeInTheDocument();
    });

    it('waits for the past nights only on the Complete tab', async () => {
        renderPanel({ isCompleteLoading: true });
        expect(screen.queryByText('Loading observations')).not.toBeInTheDocument();
        await userEvent.click(screen.getByRole('tab', { name: /Complete/ }));
        expect(screen.getByText('Loading observations')).toBeInTheDocument();
    });

    it('shows the error state with Try again', async () => {
        const props = renderPanel({ error: 'boom' });
        expect(screen.getByRole('alert')).toHaveTextContent('Could not load the observations.');
        await userEvent.click(screen.getByRole('button', { name: 'Try again' }));
        expect(props.onRetry).toHaveBeenCalled();
    });

    it('shows a refused create as an alert that can be dismissed', async () => {
        const onDismissActionError = vi.fn();
        renderPanel({ actionError: 'Could not plan X: unknown target', onDismissActionError });
        expect(screen.getByRole('alert')).toHaveTextContent('unknown target');
        await userEvent.click(screen.getByRole('button', { name: 'Dismiss' }));
        expect(onDismissActionError).toHaveBeenCalled();
    });

    it('opens one box from Add Target and picks a library target', async () => {
        const props = renderPanel();
        await userEvent.click(screen.getByRole('button', { name: 'Add Target' }));
        await userEvent.click(screen.getByRole('button', { name: 'M 82' }));
        expect(props.onNewObservation).toHaveBeenCalledWith('M_82');
        expect(screen.queryByRole('searchbox', { name: 'Target name' })).not.toBeInTheDocument();
    });
});

describe('ObservationLibraryPanel suggestions and refresh', () => {
    it('labels plans and suggestions, and offers the X on suggestions only', async () => {
        const onDismissSuggestion = vi.fn();
        renderPanel({ onDismissSuggestion });
        expect(screen.queryByText('Planned')).not.toBeInTheDocument();
        // Only what the app suggested is marked.
        expect(screen.getAllByText('Suggested')).toHaveLength(1);
        const dismissButtons = screen.getAllByRole('button', { name: /^Dismiss/ });
        expect(dismissButtons.map((button) => button.getAttribute('aria-label'))).toEqual(['Dismiss M 13']);
        await userEvent.click(dismissButtons[0]);
        expect(onDismissSuggestion).toHaveBeenCalledWith(suggested);
    });

    it('shows the Undo notice and calls Undo', async () => {
        const onUndo = vi.fn();
        renderPanel({ undoNotice: { text: 'Dismissed the suggestion for M 13.', onUndo, onClose: vi.fn() } });
        expect(screen.getByText('Dismissed the suggestion for M 13.')).toBeInTheDocument();
        await userEvent.click(screen.getByRole('button', { name: 'Undo' }));
        expect(onUndo).toHaveBeenCalled();
    });

    it('offers "Add Observation" on a past row, which shows its night in a column of its own', async () => {
        const onPlanAgain = vi.fn();
        const past = { ...planned, id: 'p3', target_id: 'M 51', night: '2026-10-20', status: 'complete' };
        const partial: Observation = {
            ...past, id: 'p4', night: '2026-10-21', status: 'incomplete',
            chip: { code: 'incomplete', label: 'Incomplete', tone: 'warning' },
        };
        renderPanel({ lists: { suggested: [], planned: [], complete: [partial, past] }, onPlanAgain });
        await userEvent.click(screen.getByRole('tab', { name: /Complete/ }));
        expect(screen.getByRole('button', { name: 'M 51, complete, Oct 20, 2026' })).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'M 51, incomplete, Oct 21, 2026' })).toBeInTheDocument();
        expect(screen.getAllByText('Incomplete')).toHaveLength(1);
        expect(screen.getByText('Oct 20, 2026')).toHaveClass('observation-row__set');
        await userEvent.click(screen.getAllByRole('button', { name: 'Add Observation, M 51' })[1]);
        expect(onPlanAgain).toHaveBeenCalledWith(past);
    });

    it('shows the refresh line in a polite live region', () => {
        renderPanel({ refreshNotice: 'Suggestions updated: 1 added, 2 removed' });
        const line = screen.getByText('Suggestions updated: 1 added, 2 removed');
        expect(line).toHaveAttribute('aria-live', 'polite');
    });

    it('moves focus to the next card when the focused card goes away', async () => {
        const second = { ...suggested, id: 'p4', target_id: 'M 92' };
        const lists = { suggested: [suggested, second], planned: [], complete: [] };
        const props: ObservationLibraryPanelProps = {
            lists, isLoading: false, error: null, onRetry: vi.fn(), selectedObservationId: null,
            onSelectObservation: vi.fn(), onNewObservation: vi.fn(), onAddTarget: vi.fn(), onDismissSuggestion: vi.fn(),
        };
        const { rerender } = render(<ObservationLibraryPanel {...props} />);
        await userEvent.click(screen.getByRole('tab', { name: /Observations/ }));
        await userEvent.click(screen.getByRole('button', { name: 'Dismiss M 13' }));
        rerender(<ObservationLibraryPanel {...props} lists={{ ...lists, suggested: [second] }} />);
        expect(screen.getByRole('button', { name: /^M 92, suggested/ })).toHaveFocus();
    });
});

describe('ObservationLibraryPanel add to tonight', () => {
    it('adds a plan or a suggestion without opening it', async () => {
        const onAddToTonight = vi.fn();
        const props = renderPanel({ onAddToTonight });
        await userEvent.click(screen.getByRole('button', { name: 'Add M 81 to tonight' }));
        await userEvent.click(screen.getByRole('button', { name: 'Add M 13 to tonight' }));
        expect(onAddToTonight.mock.calls).toEqual([[planned], [suggested]]);
        expect(props.onSelectObservation).not.toHaveBeenCalled();
    });

    it('says No exposures, and still offers Add, for a plan with nothing to take', async () => {
        const empty = { ...planned, plan: { exposures: [] } };
        const onAddToTonight = vi.fn();
        renderPanel({ lists: { suggested: [], planned: [empty], complete: [] }, onAddToTonight });
        expect(screen.getByText('No exposures')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'M 81, planned, no exposures' })).toBeInTheDocument();
        await userEvent.click(screen.getByRole('button', { name: 'Add M 81 to tonight' }));
        expect(onAddToTonight).toHaveBeenCalledWith(empty);
    });

    it('offers no Add on the Complete tab', async () => {
        const past = { ...planned, id: 'p3', status: 'complete', night: '2026-10-20' };
        renderPanel({ lists: { suggested: [], planned: [], complete: [past] }, onAddToTonight: vi.fn() });
        await userEvent.click(screen.getByRole('tab', { name: /Complete/ }));
        expect(screen.queryByRole('button', { name: /to tonight$/ })).not.toBeInTheDocument();
    });
});

describe('ObservationLibraryPanel set times and frames taken', () => {
    /** Sets what the visibility read answers for one test, and puts it back after. */
    afterEach(() => {
        Object.assign(visibility, { visibleTargets: [], loaded: false, error: null });
        vi.useRealTimers();
        vi.unstubAllEnvs();
    });

    it('says when each open target sets, matching names loosely, and keeps it in the name', () => {
        vi.stubEnv('TZ', 'America/Denver');
        vi.useFakeTimers({ toFake: ['Date'] });
        vi.setSystemTime(new Date('2026-12-24T02:00:00Z'));
        const circumpolar = { ...planned, id: 'p5', target_id: 'M 82' };
        Object.assign(visibility, {
            loaded: true,
            visibleTargets: [{ id: 'm_81', set_utc: '05:39:00' }, { id: 'M82', set_utc: 'Circumpolar' }],
        });
        renderPanel({ lists: { suggested: [suggested], planned: [planned, circumpolar], complete: [] } });
        const local = new Date('2026-12-24T05:39:00Z').toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
        expect(screen.getByText(`Sets ${local}`)).toBeInTheDocument();
        expect(screen.getByText('Up all night')).toBeInTheDocument();
        expect(screen.getByText('Below horizon')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: new RegExp(`^M 81, planned, Sets ${local}`) })).toBeInTheDocument();
    });

    it('says when in the night each target can be observed, and nothing for one not listed', () => {
        vi.stubEnv('TZ', 'America/Denver');
        const circumpolar = { ...planned, id: 'p5', target_id: 'M 82' };
        Object.assign(visibility, {
            loaded: true,
            visibleTargets: [
                { id: 'M 81', observable_from: '2026-12-24T04:15:00Z', observable_until: '2026-12-24T13:00:00Z', observable_kind: 'from' },
                { id: 'M 82', observable_from: null, observable_until: null, observable_kind: 'not_tonight' },
            ],
        });
        renderPanel({ lists: { suggested: [suggested], planned: [planned, circumpolar], complete: [] } });
        expect(screen.getByText('From 9:15 PM')).toBeInTheDocument();
        expect(screen.getByText('Not tonight')).toBeInTheDocument();
        expect(screen.queryByText('Below horizon')).not.toBeInTheDocument();
    });

    it.each([['still loading', false, null], ['failed', true, 'boom']])(
        'says nothing about setting while the read is %s', (_state, loaded, error) => {
            Object.assign(visibility, { loaded, error });
            renderPanel();
            expect(screen.queryByText(/Sets |Below horizon|Up all night/)).not.toBeInTheDocument();
        });

    it('says on the Complete tab how many frames were taken and set aside', async () => {
        const captured = {
            frame_count: 121, frames_excluded: 1, exposure_s: 3600, planned_fraction: null,
            started_at: '2026-10-20T01:00:00Z', ended_at: '2026-10-20T02:00:00Z',
        };
        const past = { ...planned, id: 'p3', night: '2026-10-20', status: 'complete', captured };
        const clean = { ...past, id: 'p4', night: '2026-10-21', captured: { ...captured, frames_excluded: 0 } };
        renderPanel({ lists: { suggested: [], planned: [], complete: [past, clean] } });
        await userEvent.click(screen.getByRole('tab', { name: /Complete/ }));
        expect(screen.getByRole('button', { name: 'M 81, complete, Oct 20, 2026, 121 frames, 1 set aside, 1 h' }))
            .toBeInTheDocument();
        // The table of the opened row says how many were taken, so only what was set aside stands under it.
        const arrows = screen.getAllByRole('button', { name: 'Show the exposures of M 81' });
        await userEvent.click(arrows[0]);
        expect(screen.getByText('1 set aside')).toBeInTheDocument();
        await userEvent.click(arrows[1]);
        await waitFor(() => expect(screen.queryByText(/set aside/)).not.toBeInTheDocument());
        expect(screen.queryByText(/frames/)).not.toBeInTheDocument();
    });
});

describe('ObservationLibraryPanel names', () => {
    it('opens a finished target in Image Processing from its name, and selects nothing', async () => {
        const opened = vi.fn();
        window.addEventListener('astrometrics:modeChange', opened);
        const past = { ...planned, id: 'p5', night: '2026-10-20', status: 'complete' };
        const onSelect = vi.fn();
        renderPanel({ lists: { suggested: [], planned: [planned], complete: [past] }, onSelectObservation: onSelect });
        expect(screen.queryByRole('button', { name: 'Open M 81 in Image Processing' })).not.toBeInTheDocument();
        await userEvent.click(screen.getByRole('tab', { name: /Complete/ }));
        await userEvent.click(screen.getByRole('button', { name: 'Open M 81 in Image Processing' }));
        expect((opened.mock.calls[0][0] as CustomEvent<string>).detail).toBe('Image Processing');
        expect(onSelect).not.toHaveBeenCalled();
        window.removeEventListener('astrometrics:modeChange', opened);
    });
});

describe('ObservationLibraryPanel search and notices', () => {
    it('returns focus to Add Target when the box closes', async () => {
        renderPanel();
        await userEvent.click(screen.getByRole('button', { name: 'Add Target' }));
        await userEvent.click(screen.getByRole('button', { name: 'Cancel' }));
        await waitFor(() => expect(screen.getByRole('button', { name: 'Add Target' })).toHaveFocus());
    });

    it('shows an error with Try again when the target list cannot load', async () => {
        targetList.isError = true;
        renderPanel();
        await userEvent.click(screen.getByRole('button', { name: 'Add Target' }));
        expect(screen.getByRole('alert')).toHaveTextContent('Could not load the target list.');
        await userEvent.click(screen.getByRole('button', { name: 'Try again' }));
        expect(targetList.refetchTargets).toHaveBeenCalled();
        targetList.isError = false;
    });

    it('does not announce the undo notice', () => {
        renderPanel({ undoNotice: { text: 'Dismissed the suggestion for M 13.', onUndo: vi.fn(), onClose: vi.fn() } });
        expect(screen.getByText('Dismissed the suggestion for M 13.').parentElement).not.toHaveAttribute('role');
    });
});

describe('A target the night left behind', () => {
    it('shows why as the label of its row', async () => {
        const left: Observation = {
            ...planned, id: 'p3', status: 'incomplete', night: '2026-12-24',
            chip: { code: 'guiding_failed', label: 'Guiding failure', tone: 'warning' },
        };
        renderPanel({ lists: { suggested: [], planned: [], complete: [left] } });
        await userEvent.click(screen.getByRole('tab', { name: /Complete/ }));
        expect(screen.getByText('Guiding failure')).toBeInTheDocument();
        expect(screen.queryByText('Incomplete')).not.toBeInTheDocument();
    });
});

describe('ObservationLibraryPanel search and filters', () => {
    const galaxy = { ...suggested, id: 'g1', target_id: 'M 81', target_kinds: ['galaxy'] };
    const star = { ...planned, id: 's1', target_id: 'Vega', target_kinds: ['star'], is_variable: true };
    const names = () => [...document.querySelectorAll('[data-observation-card] .card__title')]
        .map((title) => title.textContent);

    it('finds a target as its name is typed, without spaces, and offers to clear when nothing matches', async () => {
        renderPanel({ lists: { suggested: [galaxy], planned: [star], complete: [] } });
        const search = screen.getByRole('searchbox', { name: 'Search targets' });
        await userEvent.type(search, 'm8');
        expect(names()).toEqual(['M 81']);
        expect(screen.getByRole('tab', { name: /Observations \(1\)/ })).toBeInTheDocument();
        await userEvent.type(search, 'zz');
        await userEvent.click(screen.getByRole('button', { name: 'Clear filters' }));
        expect(names()).toEqual(['M 81', 'Vega']);
    });

    it('narrows by one kind at a time and by variable, and greys a chip with nothing to show', async () => {
        renderPanel({ lists: { suggested: [galaxy], planned: [star], complete: [] } });
        // A chip with no match is greyed, not removed.
        expect(screen.getByRole('button', { name: 'Nebulae' })).toBeDisabled();
        const galaxies = screen.getByRole('button', { name: 'Galaxies' });
        await userEvent.click(galaxies);
        expect(names()).toEqual(['M 81']);
        await userEvent.click(screen.getByRole('button', { name: 'Variable stars' }));
        expect(screen.getByText('Nothing matches')).toBeInTheDocument();
        await userEvent.click(galaxies);
        expect(names()).toEqual(['Vega']);
    });

    it('narrows by both kinds of star at once, and keeps the other tab\'s count', async () => {
        const both = { ...star, is_variable: true, has_emission_star: true };
        const past = { ...both, id: 'c1', target_id: 'Sheliak', status: 'complete', night: '2026-10-25' };
        renderPanel({ lists: { suggested: [galaxy], planned: [star], complete: [past] } });
        await userEvent.click(screen.getByRole('button', { name: 'Emission stars' }));
        await userEvent.click(screen.getByRole('button', { name: 'Variable stars' }));
        expect(screen.getByText('Nothing matches')).toBeInTheDocument();
        expect(screen.getByRole('tab', { name: /Observations \(0\)/ })).toBeInTheDocument();
        expect(screen.getByRole('tab', { name: /Complete \(1\)/ })).toBeInTheDocument();
    });

    it('shows no chips for a backend that names no kinds', () => {
        renderPanel();
        expect(screen.queryByRole('group', { name: 'Kind of target' })).not.toBeInTheDocument();
    });

    it('orders by name', async () => {
        renderPanel({ lists: { suggested: [galaxy], planned: [star], complete: [] } });
        await userEvent.click(screen.getByRole('button', { name: /^Sort:/ }));
        await userEvent.click(screen.getByRole('button', { name: 'Name' }));
        expect(names()).toEqual(['M 81', 'Vega']);
    });
});

describe('ObservationLibraryPanel notes and who made it', () => {
    const byApp = { reason: 'It has 25 min now.', confidence: 'estimate' as const };
    /** A plan that began as a suggestion of the app. */
    const accepted: Observation = { ...planned, id: 'p4', target_id: 'M 101', suggestion: byApp };

    /** The words of the chips on one row, in their order. */
    const chipsOf = (target: string) => {
        const row = screen.getByRole('button', { name: new RegExp(`^${target},`) });
        return Array.from(row.querySelectorAll('.status-chip')).map((chip) => chip.textContent);
    };

    /** Opens one row with its arrow. */
    const openRow = (target: string) => userEvent.click(screen.getByRole('button', { name: `Show the exposures of ${target}` }));
    /** The note field of one target. */
    const noteOf = (target: string) => screen.getByRole('textbox', { name: `Note for ${target}` });

    it('has no note until a row is opened, and then has it under the exposures', async () => {
        renderPanel({ onSaveNote: vi.fn(async () => true) });
        expect(screen.queryByRole('textbox', { name: /^Note for/ })).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /^Note/ })).not.toBeInTheDocument();
        await openRow('M 13');
        expect(noteOf('M 13')).toHaveValue('It has 25 min now.');
        const table = screen.getByRole('table', { name: 'Exposures of M 13' });
        expect(table.compareDocumentPosition(noteOf('M 13')) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    });

    it('is reached by Tab after the table\'s buttons, and saves when another row is opened', async () => {
        const onSaveNote = vi.fn(async () => true);
        renderPanel({ onSaveNote, onEditRow: vi.fn(), onRemoveRow: vi.fn() });
        await openRow('M 81');
        screen.getByRole('button', { name: 'Remove row 2 of M 81' }).focus();
        await userEvent.tab();
        expect(noteOf('M 81')).toHaveFocus();
        await userEvent.keyboard('Faint arm');
        await openRow('M 13');
        expect(onSaveNote).toHaveBeenCalledTimes(1);
        expect(onSaveNote).toHaveBeenCalledWith(planned, 'Faint arm');
    });

    it('has the note on the Complete tab too', async () => {
        const past: Observation = { ...planned, status: 'complete', is_plan_fixed: true, night: '2026-10-25', notes: 'Old' };
        renderPanel({ lists: { suggested: [], planned: [], complete: [past] }, onSaveNote: vi.fn(async () => true) });
        await userEvent.click(screen.getByRole('tab', { name: /Complete/ }));
        await openRow('M 81');
        expect(noteOf('M 81')).toHaveValue('Old');
    });

    it('labels what the app made Suggested whatever its status, and never the user\'s own', () => {
        renderPanel({ lists: { suggested: [suggested], planned: [planned, accepted], complete: [] } });
        expect(chipsOf('M 101')).toEqual(['Suggested']);
        expect(chipsOf('M 13')).toEqual(['Suggested']);
        expect(chipsOf('M 81')).toEqual([]);
    });

    it('shows Suggested first and the other label beside it, also on the Complete tab', async () => {
        const chip: ObservationChip = { code: 'calibration_missing', label: 'No 600 s darks', tone: 'warning' };
        const incomplete: ObservationChip = { code: 'incomplete', label: 'Incomplete', tone: 'warning' };
        const past: Observation = {
            ...accepted, id: 'p5', target_id: 'M 57', status: 'incomplete', chip: incomplete, night: '2026-10-25',
        };
        renderPanel({ lists: { suggested: [], planned: [{ ...accepted, chip }], complete: [past] } });
        expect(chipsOf('M 101')).toEqual(['Suggested', 'No 600 s darks']);
        await userEvent.click(screen.getByRole('tab', { name: /Complete/ }));
        expect(chipsOf('M 57')).toEqual(['Suggested', 'Incomplete']);
    });

    it('puts what the app made first under "Suggested first", and keeps the X for suggestions only', () => {
        renderPanel({
            lists: { suggested: [], planned: [planned, accepted], complete: [] },
            onDismissSuggestion: vi.fn(), onDelete: vi.fn(),
        });
        const rows = screen.getAllByRole('button', { name: /^M (81|101),/ }).map((row) => row.getAttribute('aria-label'));
        expect(rows[0]).toMatch(/^M 101, suggested, planned/);
        expect(rows[1]).toMatch(/^M 81, planned/);
        // Accepted, so it is deleted like a plan and not dismissed like a suggestion.
        expect(screen.getByRole('button', { name: 'Delete M 101' })).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Dismiss M 101' })).not.toBeInTheDocument();
    });

    it('keeps the Complete tab newest night first, whoever planned a night', async () => {
        const night = (id: string, targetId: string, date: string): Observation => (
            { ...planned, id, target_id: targetId, status: 'complete', is_plan_fixed: true, night: date }
        );
        const mine = night('p6', 'M 82', '2026-10-27');
        const older: Observation = { ...night('p7', 'M 57', '2026-10-25'), suggestion: byApp };
        renderPanel({ lists: { suggested: [], planned: [], complete: [mine, older] } });
        await userEvent.click(screen.getByRole('tab', { name: /Complete/ }));
        const rows = screen.getAllByRole('button', { name: /^M (82|57),/ }).map((row) => row.getAttribute('aria-label'));
        expect(rows[0]).toMatch(/^M 82,/);
        expect(rows[1]).toMatch(/^M 57, suggested/);
        expect(chipsOf('M 57')).toEqual(['Suggested']);
        expect(screen.getByRole('button', { name: /^Sort:/ })).toHaveTextContent('Newest first');
    });
});

describe('ObservationLibraryPanel columns', () => {
    const css = readFileSync('ui/observationManager/observationLibrary.css', 'utf8');
    /** The rules of a narrow list, from its container query to its end. */
    const narrow = css.slice(css.indexOf('@container observation-list'), css.indexOf('.observation-row__time {\n    color'));
    /** The body of the first rule in a stylesheet text with exactly this selector. */
    const rule = (sheet: string, selector: string) => {
        const escaped = selector.replace(/[.*+?^${}()|[\]\\>]/g, '\\$&');
        return new RegExp(`(?:^|\\n)\\s*${escaped}\\s*\\{([^}]*)\\}`).exec(sheet)?.[1] ?? '';
    };

    it('writes the set time and the total in places of their own, in every row', () => {
        visibility.loaded = true;
        visibility.visibleTargets = [
            { id: 'Vega', observable_kind: 'not_tonight' } as Partial<ObjectVisibility>,
        ];
        const empty = { id: 'v1', target_id: 'Vega', status: 'planned', plan: { exposures: [] } } as Observation;
        renderPanel({ lists: { suggested: [], planned: [empty], complete: [] } });
        const slots = screen.getByRole('button', { name: /^Vega/ }).querySelector('.observation-row__slots')!;
        expect(Array.from(slots.children, (slot) => [slot.className, slot.textContent])).toEqual([
            ['observation-row__time observation-row__set', 'Not tonight'],
            ['observation-row__time observation-row__total', 'No exposures'],
            ['observation-row__label', ''],
        ]);
        visibility.loaded = false;
        visibility.visibleTargets = [];
    });

    it('gives the total column room for its longest words, and clips a time rather than let it spill', () => {
        // "No exposures" is 84 px wide in the app's font at the compact size.
        expect(Number(/--observation-total-width:\s*(\d+)px/.exec(css)![1])).toBeGreaterThanOrEqual(90);
        const time = rule(css, '.observation-row__slots > .observation-row__time');
        expect(time).toMatch(/overflow:\s*hidden/);
        expect(time).toMatch(/min-width:\s*0/);
    });

    it('puts the two in separate columns of a narrow list', () => {
        expect(rule(narrow, '.observation-row .card__header'))
            .toMatch(/grid-template-columns:\s*max-content minmax\(0, 1fr\) var\(--observation-end-columns\)/);
        expect(rule(narrow, '.observation-row__total')).toMatch(/grid-area:\s*2 \/ 1;/);
        const set = rule(narrow, '.observation-row__slots > .observation-row__set');
        expect(set).toMatch(/grid-area:\s*2 \/ 2 \/ 3 \/ 4/);
        expect(set).toMatch(/white-space:\s*normal/);
    });
});
