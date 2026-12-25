/**
 * @file test_observationLibraryPanel.test.tsx
 * @description Tests of the Observations panel: tabs with counts, cards, the loading, empty and
 * error states, the set times, the frames taken, and the New Observation search.
 */
import React from 'react';
import { afterEach, describe, it, expect, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ObservationLibraryPanel, ObservationLibraryPanelProps } from '../ObservationLibraryPanel';
import { ExposureRequest, FilterType, FrameType, Observation, ObjectVisibility } from '../../common/types/backendTypes';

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
    { frameType: FrameType.LIGHT, filter, count, exposureS }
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
vi.mock('../hooks/useTargetVisibility', () => ({ useTargetVisibility: () => visibility }));
vi.mock('../OutlookFacts', () => ({ OutlookFacts: () => <div>Outlook stub</div> }));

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

    it('shows what the exposures add in the opened row, and no sentence', async () => {
        renderPanel();
        await userEvent.click(screen.getByRole('tab', { name: /Observations/ }));
        const arrow = screen.getByRole('button', { name: 'Show the exposures of M 13' });
        await userEvent.click(arrow);
        expect(screen.getByText('Outlook stub')).toBeInTheDocument();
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

    it('opens the target search from New Observation and plans the pick', async () => {
        const props = renderPanel();
        await userEvent.click(screen.getByRole('button', { name: 'New Observation' }));
        expect(screen.getByRole('searchbox', { name: 'Search library targets' })).toBeInTheDocument();
        await userEvent.click(screen.getByRole('button', { name: 'M 82' }));
        expect(props.onNewObservation).toHaveBeenCalledWith('M_82');
        expect(screen.queryByRole('searchbox', { name: 'Search library targets' })).not.toBeInTheDocument();
    });

    it('calls onAddTarget from Add Target', async () => {
        const props = renderPanel();
        await userEvent.click(screen.getByRole('button', { name: 'Add Target' }));
        expect(props.onAddTarget).toHaveBeenCalled();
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

    it('offers Plan Again on a past card, which shows its night and whether exposures are missing', async () => {
        const onPlanAgain = vi.fn();
        const past = { ...planned, id: 'p3', target_id: 'M 51', night: '2026-10-20', status: 'complete' };
        const partial = { ...past, id: 'p4', night: '2026-10-21', status: 'incomplete' };
        renderPanel({ lists: { suggested: [], planned: [], complete: [partial, past] }, onPlanAgain });
        await userEvent.click(screen.getByRole('tab', { name: /Complete/ }));
        expect(screen.getByRole('button', { name: 'M 51, 2026-10-20, complete' })).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'M 51, 2026-10-21, incomplete' })).toBeInTheDocument();
        expect(screen.getAllByText('Incomplete')).toHaveLength(1);
        await userEvent.click(screen.getAllByRole('button', { name: 'Plan M 51 again' })[1]);
        expect(onPlanAgain).toHaveBeenCalledWith(past);
    });

    it('shows the refresh line in a polite live region', () => {
        renderPanel({ refreshNotice: 'Suggestions updated: 1 added, 2 removed' });
        const line = screen.getByText('Suggestions updated: 1 added, 2 removed');
        expect(line).toHaveAttribute('aria-live', 'polite');
    });

    it('calls onRefreshSuggestions from the button on the Observations tab', async () => {
        const onRefreshSuggestions = vi.fn();
        renderPanel({ onRefreshSuggestions, refreshStartedText: 'Refresh started. Changes will appear here.' });
        expect(screen.getByText('Refresh started. Changes will appear here.')).toBeInTheDocument();
        await userEvent.click(screen.getByRole('button', { name: 'Refresh suggestions' }));
        expect(onRefreshSuggestions).toHaveBeenCalledTimes(1);
        await userEvent.click(screen.getByRole('tab', { name: /Complete/ }));
        expect(screen.queryByRole('button', { name: 'Refresh suggestions' })).not.toBeInTheDocument();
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
        expect(screen.getByText('121 frames, 1 set aside')).toBeInTheDocument();
        expect(screen.getByText('121 frames')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'M 81, 2026-10-20, complete, 121 frames, 1 set aside, 1 h' }))
            .toBeInTheDocument();
    });
});

describe('ObservationLibraryPanel search and notices', () => {
    it('returns focus to New Observation when the search closes', async () => {
        renderPanel();
        await userEvent.click(screen.getByRole('button', { name: 'New Observation' }));
        await userEvent.click(screen.getByRole('button', { name: 'Cancel' }));
        await waitFor(() => expect(screen.getByRole('button', { name: 'New Observation' })).toHaveFocus());
    });

    it('shows an error with Try again when the target list cannot load', async () => {
        targetList.isError = true;
        renderPanel();
        await userEvent.click(screen.getByRole('button', { name: 'New Observation' }));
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
            ...planned, id: 'p3', status: 'incomplete', night: '2026-12-24', left_out_label: 'Guiding failure',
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

    it('narrows by one kind at a time and by variable, and shows chips only for what there is', async () => {
        renderPanel({ lists: { suggested: [galaxy], planned: [star], complete: [] } });
        expect(screen.queryByRole('button', { name: 'Nebulae' })).not.toBeInTheDocument();
        const galaxies = screen.getByRole('button', { name: 'Galaxies' });
        await userEvent.click(galaxies);
        expect(names()).toEqual(['M 81']);
        await userEvent.click(screen.getByRole('button', { name: 'Variable' }));
        expect(screen.getByText('Nothing matches')).toBeInTheDocument();
        await userEvent.click(galaxies);
        expect(names()).toEqual(['Vega']);
    });

    it('shows no chips for a backend that names no kinds', () => {
        renderPanel();
        expect(screen.queryByRole('group', { name: 'Kind of target' })).not.toBeInTheDocument();
    });

    it('hides with Tonight only what cannot be observed, and orders by name', async () => {
        Object.assign(visibility, {
            loaded: true,
            visibleTargets: [{ id: 'M 81', observable_kind: 'not_tonight' }],
        });
        renderPanel({ lists: { suggested: [galaxy], planned: [star], complete: [] } });
        await userEvent.click(screen.getByRole('checkbox', { name: 'Tonight' }));
        expect(names()).toEqual(['Vega']);
        await userEvent.click(screen.getByRole('checkbox', { name: 'Tonight' }));
        await userEvent.click(screen.getByRole('button', { name: /^Sort:/ }));
        await userEvent.click(screen.getByRole('button', { name: 'Name' }));
        expect(names()).toEqual(['M 81', 'Vega']);
        Object.assign(visibility, { visibleTargets: [], loaded: false });
    });
});
