/**
 * @file ObservationLibraryPanel.tsx
 * @description The observations, in the left column of the Observation Manager.
 * Two tabs with counts: Observations holds the user's plans and, below them, the suggestions, the ones
 * that help most first; Complete holds the past nights. Each card shows the target name, its night, the
 * total exposure time and, for a plan, a label such as Planned or Incomplete. A suggestion has an arrow
 * that opens its reason. A card on the Observations tab has an Add button that puts it on tonight's
 * queue. Picking a card loads the editor. "New Observation" opens a target search; "Add Target" adds a target that is not in the
 * library yet; "Refresh", at the end of the tab row while the Observations tab is shown, asks the library to refresh the
 * suggestions. A card on the Observations tab also says when its target sets, and a card on the Complete tab
 * how many frames were taken. A suggestion card has an X that dismisses it (with an Undo notice); a complete card has Plan Again. A
 * polite status line reports "Suggestions updated: ..." after a refresh. When the focused card goes away,
 * focus moves to the card that takes its place. The lists, the loading and error state and every action
 * come in as props; the panel itself only reads which targets are up now.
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
import { formatTimeLeft, formatTotalTime } from './ImagingCard';
import { capturedFramesText, hasExposures, setTimeText, statusDisplay, targetKey } from './observationModel';
import { useTargetVisibility } from './hooks/useTargetVisibility';
import './observationLibrary.css';
import { Button } from '../common/components/Button';

/** The two tabs, in display order, with the words shown when a tab is empty. */
const TAB_DEFINITIONS = [
    { id: 'open', label: 'Observations', emptyText: 'Nothing planned or suggested yet. Choose New Observation, or Refresh.' },
    { id: 'complete', label: 'Complete', emptyText: 'No observations with pictures yet.' },
] as const;

type TabId = typeof TAB_DEFINITIONS[number]['id'];

const ID_PREFIX = 'observation-library';

/** Used when the caller names no observations on tonight's queue. */
const NO_IDS: ReadonlySet<string> = new Set();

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
    /** Called when the user chooses Add on a card of the Observations tab. Omit to hide the button. */
    onAddToTonight?: (observation: Observation) => void;
    /** Ids of the observations already on tonight's queue. */
    tonightIds?: ReadonlySet<string>;
    /** Seconds left of each observation on tonight's queue, as its card shows them. */
    tonightLeftS?: ReadonlyMap<string, number>;
    /** True while a session runs or is paused: nothing can be added to tonight. */
    isTonightLocked?: boolean;
    /** Called when the user chooses Refresh. */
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
    refreshStartedText = null, refreshNotice = null, undoNotice = null, onAddToTonight,
    tonightIds = NO_IDS, tonightLeftS, isTonightLocked = false,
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
    // Read here, not by the display, so the half-minute read redraws only this panel.
    const { visibleTargets, altitudeLimits, loaded: isVisibilityLoaded, error: visibilityError } = useTargetVisibility();
    const targetsByKey = new Map(visibleTargets.map((target) => [targetKey(target.id), target]));
    // A backend that says when each target can be observed lists every target, so a missing one is not known.
    const listsAllTargets = visibleTargets.some((target) => target.observable_from !== undefined);
    const now = new Date();

    /** When the target can be observed, or null while that is not known. */
    const setTextFor = (targetId: string): string | null => {
        if (!isVisibilityLoaded || visibilityError) return null;
        const target = targetsByKey.get(targetKey(targetId));
        return !target && listsAllTargets ? null : setTimeText(target, altitudeLimits, now);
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
                <div className="observation-library__tab-row">
                    <Tabs
                        tabs={tabs}
                        selectedId={selectedTab}
                        onChange={(tabId) => setSelectedTab(tabId as TabId)}
                        ariaLabel="Observation status"
                        idPrefix={ID_PREFIX}
                        size="compact"
                        className="observation-library__tabs"
                    />
                    <div className="observation-library__tab-actions">
                        {selectedTab === 'open' && (
                            <Button size="small" fit aria-label="Refresh suggestions" onClick={onRefreshSuggestions}>
                                Refresh
                            </Button>
                        )}
                    </div>
                </div>
                {TAB_DEFINITIONS.map((definition) => {
                    const isTabLoading = isLoading || (definition.id === 'complete' && isCompleteLoading);
                    return (
                        <TabPanel key={definition.id} idPrefix={ID_PREFIX} tabId={definition.id} selected={selectedTab === definition.id}>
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
                                        setText={definition.id === 'open' ? setTextFor(observation.target_id) : null}
                                        selected={observation.id === selectedObservationId}
                                        onSelect={() => onSelectObservation(observation)}
                                        onDismiss={onDismissSuggestion ? () => onDismissSuggestion(observation) : undefined}
                                        onPlanAgain={onPlanAgain ? () => onPlanAgain(observation) : undefined}
                                        isTonight={tonightIds.has(observation.id)}
                                        tonightLeftS={tonightLeftS?.get(observation.id)}
                                        isTonightLocked={isTonightLocked}
                                        onAddToTonight={onAddToTonight ? () => onAddToTonight(observation) : undefined}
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
    /** When the target can be observed (Observations tab only), or null while that is not known. */
    setText: string | null;
    selected: boolean;
    onSelect: () => void;
    /** Shows an X that dismisses the suggestion (suggestions only) when given. */
    onDismiss?: () => void;
    /** Shows a Plan Again button (complete ones only) when given. */
    onPlanAgain?: () => void;
    /** True when the observation is on tonight's queue. */
    isTonight: boolean;
    /** Seconds left, as tonight's card shows them, for an observation on tonight's queue. */
    tonightLeftS?: number;
    /** True while nothing can be added to tonight. */
    isTonightLocked: boolean;
    /** Puts the observation on tonight's queue (Observations tab only) when given. */
    onAddToTonight?: () => void;
    /** Called when focus enters the card or its button. */
    onFocusCard: () => void;
    /** Called when focus moves to another element (not when the card is removed). */
    onBlurCard: () => void;
}

/**
 * One card: the target name, the night, the total exposure time and a label: Planned, or Incomplete for a
 * past observation that is missing exposures. A suggestion has no label; its arrow opens the reason below
 * (choosing the card opens it too) and its X dismisses it. On the Observations tab the card says when the
 * target sets, in a column of its own, and an Add button puts the observation on tonight's queue; "Tonight"
 * shows one that is there already, and "No exposures" one that has nothing to take. On the Complete tab the
 * card also says how many frames were taken. A past observation has a Plan Again button beside it. The
 * buttons lie over the card and are not part of it, because the card itself is a button.
 * @param props See {@link ObservationRowProps}.
 * @return The card element.
 */
const ObservationRow: React.FC<ObservationRowProps> = ({
    observation, tabId, setText, selected, onSelect, onDismiss, onPlanAgain, isTonight, onAddToTonight,
    onFocusCard, onBlurCard, tonightLeftS, isTonightLocked,
}) => {
    const [isReasonOpen, setIsReasonOpen] = useState(false);
    const reasonId = useId();
    const suggestion = observation.status === 'suggested' ? observation.suggestion : null;
    const shownStatus = statusDisplay(observation);
    // An open one shows the time left, as tonight's cards do, else the plan's exposures; a past night
    // shows what was taken.
    const leftSeconds = tabId === 'open' ? tonightLeftS ?? observation.remaining?.time_s : undefined;
    const exposureSeconds = tabId === 'open' ? observation.plan?.exposure_s : observation.captured?.exposure_s;
    let totalTime = exposureSeconds ? formatTotalTime(exposureSeconds) : null;
    if (leftSeconds !== undefined) totalTime = formatTimeLeft(leftSeconds);
    // On the Complete tab only the exception gets a label. A suggestion is marked by its arrow and X.
    // "Tonight" already says that an observation is planned.
    const isOnTonight = tabId === 'open' && isTonight;
    const hasLabel = tabId === 'open'
        ? !suggestion && !(isOnTonight && observation.status === 'planned')
        : observation.status === 'incomplete';
    // With no label, arrow or X beside it, "Tonight" fills the end column, up to the right edge.
    const isTonightAlone = !hasLabel && !suggestion;
    const isEmptyPlan = tabId === 'open' && !hasExposures(observation);
    const canAdd = tabId === 'open' && !!onAddToTonight && !isOnTonight;
    const framesText = tabId === 'complete' && observation.captured ? capturedFramesText(observation.captured) : null;
    const shownTime = isEmptyPlan ? 'No exposures' : totalTime;
    const spokenState = [setText, framesText, isEmptyPlan ? 'no exposures' : totalTime, isOnTonight && 'in tonight'];
    // Tonight's rows say "Tonight", so their date would only cut the name short.
    const title = observation.night && !isOnTonight ? `${observation.target_id}, ${observation.night}` : observation.target_id;
    const accessibleName = suggestion
        ? [title, 'suggested', ...spokenState, suggestion.reason].filter(Boolean).join(', ')
        : [title, shownStatus.word.toLowerCase(), ...spokenState].filter(Boolean).join(', ');
    // "Waiting for download" is too long for their column, so it gets a line of its own.
    const isLongLabel = shownStatus.word.length > 'Incomplete'.length;
    const rowRef = useRef<HTMLDivElement>(null);
    /** True from a press of Add until focus moves on, so the card can take over when Add goes away. */
    const addPressedRef = useRef(false);

    // The Add button leaves once the observation is on tonight's queue: keep keyboard focus on its card.
    useEffect(() => {
        if (!isOnTonight || !addPressedRef.current) return;
        addPressedRef.current = false;
        if (!document.activeElement || document.activeElement === document.body) {
            rowRef.current?.querySelector<HTMLElement>('.card')?.focus();
        }
    }, [isOnTonight]);
    /** Forgets the focused card only when focus goes to another element. */
    const handleBlur = (event: React.FocusEvent) => {
        if (event.relatedTarget) {
            addPressedRef.current = false;
            onBlurCard();
        }
    };
    /** Shows the observation in the editor and, for a suggestion, its reason. */
    const handleSelect = () => {
        if (suggestion) setIsReasonOpen(true);
        onSelect();
    };
    return (
        <div ref={rowRef} className="observation-row-wrap" data-observation-card={tabId} onFocus={onFocusCard} onBlur={handleBlur}>
            <Card
                title={title}
                headerContent={tabId === 'open' ? (
                    // Every slot is there, empty or not, so the columns line up between rows.
                    <span className="observation-row__slots">
                        <span className="observation-row__time observation-row__set">{setText}</span>
                        <span className="observation-row__time observation-row__total">{shownTime}</span>
                        <span className={`observation-row__time observation-row__tonight${isTonightAlone ? ' observation-row__tonight--alone' : ''}`}>
                            {isOnTonight && 'Tonight'}
                        </span>
                        <span className={`observation-row__label${isLongLabel ? ' observation-row__label--long' : ''}`}>
                            {hasLabel && <StatusChip status={shownStatus.status} label={shownStatus.word} />}
                        </span>
                    </span>
                ) : (framesText || shownTime || hasLabel) && (
                    <span className="observation-row__meta">
                        {framesText && <span className="observation-row__time">{framesText}</span>}
                        {shownTime && <span className="observation-row__time">{shownTime}</span>}
                        {hasLabel && <StatusChip status={shownStatus.status} label={shownStatus.word} />}
                    </span>
                )}
                selected={selected}
                onClick={handleSelect}
                ariaLabel={accessibleName}
                className={[
                    'observation-row',
                    `observation-row--${tabId}`,
                ].filter(Boolean).join(' ')}
            >
                {suggestion && (
                    <Reveal isOpen={isReasonOpen} id={reasonId}>
                        <div className="observation-row__explanation">{suggestion.reason}</div>
                    </Reveal>
                )}
            </Card>
            {(suggestion || canAdd) && (
                <div className="observation-row__actions">
                    {canAdd && (
                        <Button
                            variant="secondary"
                            size="small"
                            fit
                            className="observation-row__add"
                            disabled={isTonightLocked}
                            aria-label={`Add ${observation.target_id} to tonight`}
                            onClick={() => {
                                addPressedRef.current = true;
                                onAddToTonight?.();
                            }}
                        >
                            Add
                        </Button>
                    )}
                    {suggestion && (
                        <span className="observation-row__suggestion-actions">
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
                        </span>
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
