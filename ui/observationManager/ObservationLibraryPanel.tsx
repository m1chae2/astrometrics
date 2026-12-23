/**
 * @file ObservationLibraryPanel.tsx
 * @description The observations, in the left column of the Observation Manager.
 * Two tabs with counts: Observations holds the user's plans and, below them, the suggestions, the ones
 * that help most first; Complete holds the past nights. Each card shows the target name, its night, the
 * total exposure time and a label: Planned, Suggested, or Incomplete. A suggestion also has an arrow that
 * opens its reason. Picking a card loads
 * the editor. "New Observation" opens a target search; "Add Target" adds a target that is not in the
 * library yet; "Refresh suggestions", at the top of the Observations tab, asks the library to refresh the
 * suggestions. A suggestion card has an X that dismisses it (with an Undo notice); a complete card has Plan Again. A
 * polite status line reports "Suggestions updated: ..." after a refresh. When the focused card goes away,
 * focus moves to the card that takes its place. A presentational component: the lists, the loading and
 * error state and every action come in as props.
 */
import React, { useEffect, useId, useRef, useState } from 'react';
import { SectionPanel } from '../common/components/SectionPanel';
import { Card } from '../common/components/Card';
import { Tabs, TabPanel } from '../common/components/Tabs';
import { StatusChip } from '../common/components/StatusChip';
import { EmptyState } from '../common/components/EmptyState';
import { Observation } from '../common/types/backendTypes';
import { ObservationLibraryLists } from './hooks/useObservationLibrary';
import { NewObservationSearch } from './NewObservationSearch';
import { Reveal } from '../common/components/Reveal';
import { formatTotalTime } from './ImagingCard';
import { statusDisplay } from './observationModel';
import './observationLibrary.css';
import { Button } from '../common/components/Button';

/** The two tabs, in display order, with the words shown when a tab is empty. */
const TAB_DEFINITIONS = [
    { id: 'open', label: 'Observations', emptyText: 'Nothing planned or suggested yet. Choose New Observation, or Refresh suggestions.' },
    { id: 'complete', label: 'Complete', emptyText: 'No observations with pictures yet.' },
] as const;

type TabId = typeof TAB_DEFINITIONS[number]['id'];

const ID_PREFIX = 'observation-library';

export interface ObservationLibraryPanelProps {
    lists: ObservationLibraryLists;
    isLoading: boolean;
    /** True while only the Complete list still loads. */
    isCompleteLoading?: boolean;
    /** Error text, or null when the load worked. */
    error: string | null;
    onRetry: () => void;
    /** Id of the observation shown in the editor, if any. */
    selectedObservationId: string | null;
    onSelectObservation: (observation: Observation) => void;
    /** Called with a library target id when the user picks a target in the New Observation search. */
    onNewObservation: (targetId: string) => void;
    /** Called when the user chooses Add Target. */
    onAddTarget: () => void;
    /** Text of a refused create (for example an unknown target), or null. Stays until dismissed. */
    actionError?: string | null;
    onDismissActionError?: () => void;
    /** Called when the user chooses Dismiss on a suggestion card. */
    onDismissSuggestion?: (observation: Observation) => void;
    /** Called when the user chooses Plan Again on a complete card. */
    onPlanAgain?: (observation: Observation) => void;
    /** Called when the user chooses Refresh suggestions. */
    onRefreshSuggestions?: () => void;
    /** Plain text shown after Refresh suggestions started (not announced), or null. */
    refreshStartedText?: string | null;
    /** The line after a refresh, such as "Suggestions updated: 1 added" (announced politely), or null. */
    refreshNotice?: string | null;
    /** The notice after a dismissal, with the Undo and Close actions, or null. */
    undoNotice?: { text: string; onUndo: () => void; onClose: () => void } | null;
}

/**
 * Shows the observation lists.
 * @param props See {@link ObservationLibraryPanelProps}.
 * @return The panel element.
 */
export const ObservationLibraryPanel: React.FC<ObservationLibraryPanelProps> = ({
    lists, isLoading, isCompleteLoading = false, error, onRetry, selectedObservationId, onSelectObservation, onNewObservation, onAddTarget,
    actionError = null, onDismissActionError, onDismissSuggestion, onPlanAgain, onRefreshSuggestions,
    refreshStartedText = null, refreshNotice = null, undoNotice = null,
}) => {
    const [selectedTab, setSelectedTab] = useState<TabId>('open');
    const [isSearchOpen, setIsSearchOpen] = useState(false);
    const listRegionRef = useRef<HTMLDivElement>(null);
    /** The New Observation button, so focus can return to it when the search closes. */
    const newObservationButtonRef = useRef<HTMLButtonElement>(null);
    /** The card that last had focus: its id and its place in its list. Cleared when focus moves on. */
    const focusedCardRef = useRef<{ id: string; index: number } | null>(null);
    // The user's own plans come first, then the suggestions that help most.
    const shownLists: Record<TabId, Observation[]> = {
        open: [...lists.planned, ...lists.suggested],
        complete: lists.complete,
    };
    const visibleIds = shownLists[selectedTab].map((candidate) => candidate.id);
    const visibleIdsKey = visibleIds.join('|');

    // When the focused card leaves the list (dismissed, removed by a refresh) and focus
    // fell to the page, move focus to the card now at its place, else the last card, else the tab.
    useEffect(() => {
        const focused = focusedCardRef.current;
        if (!focused || visibleIds.includes(focused.id)) return;
        focusedCardRef.current = null;
        const activeElement = document.activeElement;
        // Focus is somewhere real: leave it there.
        if (activeElement && activeElement !== document.body) return;
        const cards = listRegionRef.current?.querySelectorAll<HTMLElement>(`[data-observation-card="${selectedTab}"] .card`);
        const next = cards && cards.length > 0 ? cards[Math.min(focused.index, cards.length - 1)] : null;
        if (next) {
            next.focus();
        } else {
            document.getElementById(`${ID_PREFIX}-tab-${selectedTab}`)?.focus();
        }
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [visibleIdsKey, selectedTab]);

    const tabs = TAB_DEFINITIONS.map((definition) => ({
        id: definition.id,
        label: definition.label,
        count: shownLists[definition.id].length,
    }));

    /** Plans the picked target and closes the search. */
    const handlePick = (targetId: string) => {
        closeSearch();
        onNewObservation(targetId);
    };

    /** Closes the search and puts focus back on the New Observation button. */
    function closeSearch() {
        setIsSearchOpen(false);
        window.setTimeout(() => newObservationButtonRef.current?.focus(), 0);
    }

    return (
        <SectionPanel
            title="Observations"
            className="observation-library"
            headerContent={
                <span className="observation-library__actions">
                    <Button variant="primary" size="small" fit ref={newObservationButtonRef} onClick={() => setIsSearchOpen(true)}>
                        New Observation
                    </Button>
                    <Button
                        size="small"
                        fit
                        onClick={onAddTarget}
                    >
                        Add Target
                    </Button>
                </span>
            }
        >
            <div className="observation-library__body" aria-busy={isLoading}>
                {actionError && (
                    <div className="observation-library__error" role="alert">
                        <span>{actionError}</span>
                        <Button size="small" onClick={onDismissActionError}>Dismiss</Button>
                    </div>
                )}
                {undoNotice && (
                    <div className="observation-library__undo">
                        <span>{undoNotice.text}</span>
                        <Button size="small" onClick={undoNotice.onUndo}>Undo</Button>
                        <Button size="small" onClick={undoNotice.onClose} aria-label="Close notice">Close</Button>
                    </div>
                )}
                {refreshStartedText && <div className="observation-library__status">{refreshStartedText}</div>}
                <div className="observation-library__status" role="status" aria-live="polite">{refreshNotice}</div>
                {isSearchOpen && <NewObservationSearch onPick={handlePick} onClose={closeSearch} />}
                <Tabs
                    tabs={tabs}
                    selectedId={selectedTab}
                    onChange={(tabId) => setSelectedTab(tabId as TabId)}
                    ariaLabel="Observation status"
                    idPrefix={ID_PREFIX}
                />
                {TAB_DEFINITIONS.map((definition) => {
                    const isTabLoading = isLoading || (definition.id === 'complete' && isCompleteLoading);
                    return (
                        <TabPanel key={definition.id} idPrefix={ID_PREFIX} tabId={definition.id} selected={selectedTab === definition.id}>
                            {definition.id === 'open' && (
                                <div className="observation-library__tab-actions">
                                    <Button size="small" onClick={onRefreshSuggestions}>
                                        Refresh suggestions
                                    </Button>
                                </div>
                            )}
                            <div className="observation-library__list" ref={selectedTab === definition.id ? listRegionRef : undefined}>
                                {isTabLoading && <EmptyState variant="loading" message="Loading observations" />}
                                {!isTabLoading && error && (
                                    <div className="observation-library__error" role="alert">
                                        <span>Could not load the observations.</span>
                                        <Button size="small" onClick={onRetry}>Try again</Button>
                                    </div>
                                )}
                                {!isTabLoading && !error && shownLists[definition.id].length === 0 && (
                                    <EmptyState message={definition.emptyText} />
                                )}
                                {!isTabLoading && !error && shownLists[definition.id].map((observation, index) => (
                                    <ObservationRow
                                        key={observation.id}
                                        observation={observation}
                                        tabId={definition.id}
                                        selected={observation.id === selectedObservationId}
                                        onSelect={() => onSelectObservation(observation)}
                                        onDismiss={onDismissSuggestion ? () => onDismissSuggestion(observation) : undefined}
                                        onPlanAgain={onPlanAgain ? () => onPlanAgain(observation) : undefined}
                                        onFocusCard={() => { focusedCardRef.current = { id: observation.id, index }; }}
                                        onBlurCard={() => { focusedCardRef.current = null; }}
                                    />
                                ))}
                            </div>
                        </TabPanel>
                    );
                })}
            </div>
        </SectionPanel>
    );
};

interface ObservationRowProps {
    observation: Observation;
    /** The tab the observation is listed under. */
    tabId: TabId;
    selected: boolean;
    onSelect: () => void;
    /** Shows an X that dismisses the suggestion (suggestions only) when given. */
    onDismiss?: () => void;
    /** Shows a Plan Again button (complete ones only) when given. */
    onPlanAgain?: () => void;
    /** Called when focus enters the card or its button. */
    onFocusCard: () => void;
    /** Called when focus moves to another element (not when the card is removed). */
    onBlurCard: () => void;
}

/**
 * One card: the target name, the night and the total exposure time on a single line, and a label: Suggested, Planned, or
 * Incomplete for a past observation that is missing exposures. A suggestion has an arrow that opens the reason below
 * (choosing the card opens it too) and an X that dismisses it. A past observation has a Plan Again
 * button beside it. The buttons lie over the card and are not part of it, because the card itself is a
 * button.
 * @param props See {@link ObservationRowProps}.
 * @return The card element.
 */
const ObservationRow: React.FC<ObservationRowProps> = ({
    observation, tabId, selected, onSelect, onDismiss, onPlanAgain, onFocusCard, onBlurCard,
}) => {
    const [isReasonOpen, setIsReasonOpen] = useState(false);
    const reasonId = useId();
    const suggestion = observation.status === 'suggested' ? observation.suggestion : null;
    const shownStatus = statusDisplay(observation);
    // The exposures of the plan; a past night shows what was taken.
    const exposureSeconds = tabId === 'open' ? observation.plan?.exposure_s : observation.captured?.exposure_s;
    const totalTime = exposureSeconds ? formatTotalTime(exposureSeconds) : null;
    // On the Complete tab only the exception gets a label.
    const hasLabel = tabId === 'open' || observation.status === 'incomplete';
    const title = observation.night ? `${observation.target_id}, ${observation.night}` : observation.target_id;
    const accessibleName = suggestion
        ? [title, 'suggested', totalTime, suggestion.reason].filter(Boolean).join(', ')
        : [title, shownStatus.word.toLowerCase(), totalTime].filter(Boolean).join(', ');
    /** Forgets the focused card only when focus goes to another element. */
    const handleBlur = (event: React.FocusEvent) => {
        if (event.relatedTarget) onBlurCard();
    };
    /** Shows the observation in the editor and, for a suggestion, its reason. */
    const handleSelect = () => {
        if (suggestion) setIsReasonOpen(true);
        onSelect();
    };
    return (
        <div className="observation-row-wrap" data-observation-card={tabId} onFocus={onFocusCard} onBlur={handleBlur}>
            <Card
                title={title}
                headerContent={(totalTime || hasLabel) && (
                    <span className="observation-row__meta">
                        {totalTime && <span className="observation-row__time">{totalTime}</span>}
                        {hasLabel && <StatusChip status={shownStatus.status} label={shownStatus.word} />}
                    </span>
                )}
                selected={selected}
                onClick={handleSelect}
                ariaLabel={accessibleName}
                className={suggestion ? 'observation-row observation-row--suggestion' : 'observation-row'}
            >
                {suggestion && (
                    <Reveal isOpen={isReasonOpen} id={reasonId}>
                        <div className="observation-row__explanation">{suggestion.reason}</div>
                    </Reveal>
                )}
            </Card>
            {suggestion && (
                <div className="observation-row__actions">
                    <Button
                        variant="ghost"
                        size="square"
                        aria-label={`Why ${observation.target_id} is suggested`}
                        aria-expanded={isReasonOpen}
                        aria-controls={isReasonOpen ? reasonId : undefined}
                        onClick={() => setIsReasonOpen((isOpen) => !isOpen)}
                    >
                        <span aria-hidden="true" className={`observation-row__arrow${isReasonOpen ? ' observation-row__arrow--open' : ''}`}>▾</span>
                    </Button>
                    {onDismiss && (
                        <Button
                            variant="ghost"
                            size="square"
                            aria-label={`Dismiss ${observation.target_id}`}
                            onClick={onDismiss}
                        >
                            <span aria-hidden="true">✕</span>
                        </Button>
                    )}
                </div>
            )}
            {tabId === 'complete' && onPlanAgain && (
                <Button
                    size="small"
                    aria-label={`Plan ${observation.target_id} again`}
                    onClick={onPlanAgain}
                >
                    Plan Again
                </Button>
            )}
        </div>
    );
};
