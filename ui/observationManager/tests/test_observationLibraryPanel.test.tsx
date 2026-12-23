/**
 * @file test_observationLibraryPanel.test.tsx
 * @description Tests of the Observations panel: tabs with counts, cards, the loading, empty and
 * error states, and the New Observation search.
 */
import React from 'react';
import { describe, it, expect, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ObservationLibraryPanel, ObservationLibraryPanelProps } from '../ObservationLibraryPanel';
import { ExposureRequest, FilterType, FrameType, Observation } from '../../common/types/backendTypes';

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
    suggestion: { reason: 'It has 25 min now.', confidence: 'estimate', noise_reduction_per_hour: 0.2 },
};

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

    it('opens and closes the reason of a suggestion', async () => {
        renderPanel();
        await userEvent.click(screen.getByRole('tab', { name: /Observations/ }));
        expect(screen.queryByText('It has 25 min now.')).not.toBeInTheDocument();

        const arrow = screen.getByRole('button', { name: 'Why M 13 is suggested' });
        expect(arrow).toHaveAttribute('aria-expanded', 'false');
        await userEvent.click(arrow);
        expect(arrow).toHaveAttribute('aria-expanded', 'true');
        expect(screen.getByText('It has 25 min now.')).toBeInTheDocument();
        await userEvent.click(arrow);
        await waitFor(() => expect(screen.queryByText('It has 25 min now.')).not.toBeInTheDocument());
    });

    it('opens the reason when the suggestion is chosen', async () => {
        renderPanel();
        await userEvent.click(screen.getByRole('tab', { name: /Observations/ }));
        await userEvent.click(screen.getByRole('button', { name: 'M 13, suggested, It has 25 min now.' }));
        expect(screen.getByText('It has 25 min now.')).toBeInTheDocument();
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
        expect(screen.queryByRole('searchbox')).not.toBeInTheDocument();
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
        expect(screen.getByText('Planned')).toBeInTheDocument();
        expect(screen.getByText('Suggested')).toBeInTheDocument();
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
