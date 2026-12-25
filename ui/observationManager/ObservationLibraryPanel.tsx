/**
 * @file ObservationLibraryPanel.tsx
 * @description The observations, in the left column of the Observation Manager.
 * Two tabs with counts: Observations holds the user's plans and, below them, the suggestions, the ones
 * that help most first; Complete holds the past nights. Each card shows the target name, its night, the
 * total exposure time and, for a plan, a label such as Planned or Incomplete. A suggestion has an arrow
 * that opens its reason. Only what is not in tonight's queue is listed: the Add button of a card on the
 * Observations tab moves it there. Picking a card loads the editor. "New Observation" opens a target search; "Add Target" adds a target that is not in the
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
import {
    capturedFramesText, hasExposures, isPlanFixed, setTimeText, statusDisplay, targetKey,
} from './observationModel';
import type { ObservableFields } from '../common/utils/observableText';
import { ExposureTable } from './ExposureTable';
import { ListFilterBar } from './ListFilterBar';
import { filterList, ListedObservation, NO_FILTERS, TARGET_KINDS } from './listFilters';
import { OutlookFacts } from './OutlookFacts';
import { ConfirmDialog } from '../common/components/ConfirmDialog';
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
    /** The picked observation as it is being edited, so its opened row shows each change at once. */
    draft?: Observation | null;
    /** Loads an exposure row into the Image Planner. */
    onEditRow?: (observation: Observation, index: number) => void;
    /** The exposure row loaded into the Image Planner, or null. */
    editingRow?: { id: string; index: number } | null;
    /** Removes an exposure row. */
    onRemoveRow?: (observation: Observation, index: number) => void;
    /** Deletes one of the user's own observations, after it was confirmed here. */
    onDelete?: (observation: Observation) => void;
    /** Called when the user chooses Plan Again on a complete card. */
    onPlanAgain?: (observation: Observation) => void;
    /** Called when the user chooses Add on a card of the Observations tab. Omit to hide the button. */
    onAddToTonight?: (observation: Observation) => void;
    /** True while a session runs or is paused: nothing can be added to tonight. */
    isTonightLocked?: boolean;
    /** Observations being added to tonight, and those whose last add failed. */
    addStates?: ReadonlyMap<string, 'adding' | 'failed'>;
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
    isTonightLocked = false, addStates, draft = null, editingRow = null, onEditRow, onRemoveRow, onDelete,
}) => {
    /** The one row that is open. Picking a row opens it. */
    const [openId, setOpenId] = useState<string | null>(selectedObservationId);
    useEffect(() => { setOpenId(selectedObservationId); }, [selectedObservationId]);
    /** The observation whose deletion is being asked about, or null. */
    const [deleting, setDeleting] = useState<Observation | null>(null);
    const [selectedTab, setSelectedTab] = useState<TabId>('open');
    const [isSearchOpen, setIsSearchOpen] = useState(false);
    /** What narrows and orders the lists, kept while the app is open: a hidden display stays mounted. */
    const [filters, setFilters] = useState(NO_FILTERS);
    const listRegionRef = useRef<HTMLDivElement>(null);
    /** The New Observation button, so focus can return to it when the search closes. */
    const newObservationButtonRef = useRef<HTMLButtonElement>(null);
    /** The card that last had focus: its id and its place in its list. Cleared when focus moves on. */
    const focusedCardRef = useRef<{ id: string; index: number } | null>(null);
    // The user's own plans come first, then the suggestions that help most.
    const allLists: Record<TabId, ListedObservation[]> = {
        open: [...lists.planned, ...lists.suggested],
        complete: lists.complete,
    };
    // Read here, not by the display, so the half-minute read redraws only this panel.
    const { visibleTargets, loaded: isVisibilityLoaded, error: visibilityError } = useTargetVisibility();
    const targetsByKey = new Map(visibleTargets.map((target) => [targetKey(target.id), target]));
    // A backend that says when each target can be observed lists every target, so a missing one is not known.
    const listsAllTargets = visibleTargets.some((target) => (target as ObservableFields).observable_kind !== undefined);
    const now = new Date();
    /** Where a target is tonight, or undefined while that is not known. */
    const timesOf = (targetId: string) => targetsByKey.get(targetKey(targetId));
    const shownLists: Record<TabId, ListedObservation[]> = {
        open: filterList(allLists.open, filters, timesOf),
        // A past night is a record: "Tonight" says nothing about it.
        complete: filterList(allLists.complete, { ...filters, isTonightOnly: false }, timesOf),
    };
    const everyItem = [...allLists.open, ...allLists.complete];
    const kinds = TARGET_KINDS.map((kind) => kind.id)
        .filter((kind) => everyItem.some((item) => item.target_kinds?.includes(kind)));
    const hasVariable = everyItem.some((item) => item.is_variable);

    /** When the target can be observed, or null while that is not known. */
    const setTextFor = (targetId: string): string | null => {
        if (!isVisibilityLoaded || visibilityError) return null;
        const target = targetsByKey.get(targetKey(targetId));
        return !target && listsAllTargets ? null : setTimeText(target, now);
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
        // The past nights load on their own, and a 0 while they do would read as none.
        count: definition.id === 'complete' && isCompleteLoading ? undefined : shownLists[definition.id].length,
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
            <ConfirmDialog
                open={deleting !== null}
                title="Delete Observation"
                message={`Delete the observation of ${deleting?.target_id ?? ''}? This cannot be undone.`}
                confirmLabel="Delete"
                onCancel={() => setDeleting(null)}
                onConfirm={() => { if (deleting) onDelete?.(deleting); setDeleting(null); }}
            />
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
                <ListFilterBar
                    filters={filters}
                    onChange={setFilters}
                    showsTonight={selectedTab === 'open'}
                    kinds={kinds}
                    hasVariable={hasVariable}
                />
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
                                    allLists[definition.id].length === 0 ? <EmptyState message={definition.emptyText} /> : (
                                        <div className="observation-library__none">
                                            <span>Nothing matches</span>
                                            <Button size="small" fit onClick={() => setFilters({ ...NO_FILTERS, order: filters.order })}>
                                                Clear filters
                                            </Button>
                                        </div>
                                    )
                                )}
                                {!isTabLoading && !error && shownLists[definition.id].map((observation, index) => (
                                    <ObservationRow
                                        key={observation.id}
                                        observation={draft?.id === observation.id ? draft : observation}
                                        tabId={definition.id}
                                        isOpen={openId === observation.id}
                                        onToggle={() => {
                                            if (openId === observation.id) {
                                                setOpenId(null);
                                            } else {
                                                setOpenId(observation.id);
                                                onSelectObservation(observation);
                                            }
                                        }}
                                        onDelete={onDelete ? () => setDeleting(observation) : undefined}
                                        onEditRow={onEditRow ? (index) => onEditRow(observation, index) : undefined}
                                        editingIndex={editingRow?.id === observation.id ? editingRow.index : null}
                                        onRemoveRow={onRemoveRow ? (index) => onRemoveRow(observation, index) : undefined}
                                        setText={definition.id === 'open' ? setTextFor(observation.target_id) : null}
                                        selected={observation.id === selectedObservationId}
                                        onSelect={() => { setOpenId(observation.id); onSelectObservation(observation); }}
                                        onDismiss={onDismissSuggestion ? () => onDismissSuggestion(observation) : undefined}
                                        onPlanAgain={onPlanAgain ? () => onPlanAgain(observation) : undefined}
                                        isTonightLocked={isTonightLocked}
                                        addState={addStates?.get(observation.id)}
                                        showsNight={definition.id === 'complete' || allLists.open.filter(
                                            (other) => targetKey(other.target_id) === targetKey(observation.target_id)
                                        ).length > 1}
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
    /** Whether the row shows its exposures. */
    isOpen: boolean;
    /** Opens or closes the row. */
    onToggle: () => void;
    /** Asks to delete one of the user's own observations. */
    onDelete?: () => void;
    onEditRow?: (index: number) => void;
    editingIndex: number | null;
    onRemoveRow?: (index: number) => void;
    /** Shows an X that dismisses the suggestion (suggestions only) when given. */
    onDismiss?: () => void;
    /** Shows a Plan Again button (complete ones only) when given. */
    onPlanAgain?: () => void;
    /** True while nothing can be added to tonight. */
    isTonightLocked: boolean;
    /** How an add to tonight stands. */
    addState?: 'adding' | 'failed';
    /** Whether the night is shown, to tell two observations of one target apart. */
    showsNight: boolean;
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
 * target sets, in a column of its own, and an Add button moves the observation to tonight's queue;
 * "No exposures" shows one that has nothing to take. On the Complete tab the
 * card also says how many frames were taken. A past observation has a Plan Again button beside it. The
 * buttons lie over the card and are not part of it, because the card itself is a button.
 * @param props See {@link ObservationRowProps}.
 * @return The card element.
 */
const ObservationRow: React.FC<ObservationRowProps> = ({
    observation, tabId, setText, selected, onSelect, onDismiss, onPlanAgain, onAddToTonight,
    onFocusCard, onBlurCard, isTonightLocked, addState, showsNight, isOpen, onToggle, onDelete, onEditRow, onRemoveRow, editingIndex,
}) => {
    const detailsId = useId();
    const suggestion = observation.status === 'suggested' ? observation.suggestion : null;
    const shownStatus = statusDisplay(observation);
    // An open one shows the time left, as a queue card does, else the plan's exposures; a past night
    // shows what was taken.
    const leftSeconds = tabId === 'open' ? observation.remaining?.time_s : undefined;
    const exposureSeconds = tabId === 'open' ? observation.plan?.exposure_s : observation.captured?.exposure_s;
    let totalTime = exposureSeconds ? formatTotalTime(exposureSeconds) : null;
    if (leftSeconds !== undefined) totalTime = formatTimeLeft(leftSeconds);
    // On the Complete tab only the exception gets a label. A suggestion is marked by its arrow and X.
    // A planned one needs no chip.
    // Missing calibration frames matter only for one that is still to be taken.
    const missing = tabId === 'open' && !suggestion ? observation.calibration_label : null;
    const hasLabel = tabId === 'open'
        ? !suggestion && (!!missing || shownStatus.word !== 'Planned')
        : observation.status === 'incomplete';
    const isEmptyPlan = tabId === 'open' && !hasExposures(observation);
    const canAdd = tabId === 'open' && !!onAddToTonight;
    const framesText = tabId === 'complete' && observation.captured ? capturedFramesText(observation.captured) : null;
    const shownTime = isEmptyPlan ? 'No exposures' : totalTime;
    const spokenState = [setText, framesText, isEmptyPlan ? 'no exposures' : totalTime];
    const night = showsNight ? observation.night : null;
    const title = night ? `${observation.target_id}, ${night}` : observation.target_id;
    const accessibleName = suggestion
        ? [title, 'suggested', ...spokenState].filter(Boolean).join(', ')
        : [title, shownStatus.word.toLowerCase(), ...spokenState].filter(Boolean).join(', ');
    // The words of the queue cards, short enough for the chip's column.
    const missingWord = missing?.replace('darks or flats', 'darks/flats');
    const statusWord = shownStatus.word.replace('Waiting for download', 'Not downloaded');
    /** Forgets the focused card only when focus goes to another element. */
    const handleBlur = (event: React.FocusEvent) => {
        if (event.relatedTarget) onBlurCard();
    };
    const isFixedPlan = isPlanFixed(observation);
    /** The arrow of every row, and the button that removes one that is still to be taken. */
    const tools = (
        <span className={`observation-row__tools${tabId === 'complete' ? ' observation-row__tools--complete' : ''}`}>
            <Button
                variant="ghost"
                size="square"
                aria-label={`Show the exposures of ${observation.target_id}`}
                aria-expanded={isOpen}
                aria-controls={isOpen ? detailsId : undefined}
                onClick={onToggle}
            >
                <span aria-hidden="true" className={`observation-row__arrow${isOpen ? ' observation-row__arrow--open' : ''}`}>▾</span>
            </Button>
            {tabId === 'open' && (suggestion ? onDismiss : onDelete) && !isFixedPlan && (
                <Button
                    variant="ghost"
                    size="square"
                    aria-label={`${suggestion ? 'Dismiss' : 'Delete'} ${observation.target_id}`}
                    onClick={suggestion ? onDismiss : onDelete}
                >
                    <span aria-hidden="true">✕</span>
                </Button>
            )}
        </span>
    );
    return (
        <div className="observation-row-wrap" data-observation-card={tabId} onFocus={onFocusCard} onBlur={handleBlur}>
            <Card
                title={night ? (
                    <>
                        {observation.target_id} <span className="observation-row__night">{night}</span>
                    </>
                ) : observation.target_id}
                headerContent={tabId === 'open' ? (
                    // Every slot is there, empty or not, so the columns line up between rows.
                    <span className="observation-row__slots">
                        <span className="observation-row__time observation-row__set">{setText}</span>
                        <span className="observation-row__time observation-row__total">{shownTime}</span>
                        <span className="observation-row__label">
                            {suggestion && <StatusChip status="info" label="Suggested" hideIcon />}
                            {missingWord && <StatusChip status="warning" label={missingWord} />}
                            {hasLabel && !missing && <StatusChip status={shownStatus.status} label={statusWord} />}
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
                onClick={onSelect}
                ariaLabel={accessibleName}
                className={[
                    'observation-row',
                    `observation-row--${tabId}`,
                ].filter(Boolean).join(' ')}
            >
                <Reveal isOpen={isOpen} id={detailsId}>
                    <div className="observation-row__details">
                        {hasExposures(observation) ? (
                            <ExposureTable
                                rows={observation.plan!.exposures!}
                                target={observation.target_id}
                                onEdit={tabId === 'open' && !isFixedPlan ? onEditRow : undefined}
                                pickedIndex={editingIndex}
                                onRemove={tabId === 'open' && !isFixedPlan ? onRemoveRow : undefined}
                            />
                        ) : (
                            <span>No exposures</span>
                        )}
                        {isOpen && hasExposures(observation) && (
                            <OutlookFacts observationId={observation.id} exposures={observation.plan!.exposures!} />
                        )}
                    </div>
                </Reveal>
            </Card>
            {tabId === 'open' && (
                <div className="observation-row__actions">
                    {canAdd && (
                        <Button
                            variant="secondary"
                            size="small"
                            fit
                            className="observation-row__add"
                            disabled={isTonightLocked || addState === 'adding'}
                            aria-label={`Add ${observation.target_id} to tonight`}
                            onClick={() => onAddToTonight?.()}
                        >
                            {addState ? { adding: 'Adding', failed: 'Try again' }[addState] : 'Add'}
                        </Button>
                    )}
                    {tools}
                </div>
            )}
            {tabId === 'complete' && tools}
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
