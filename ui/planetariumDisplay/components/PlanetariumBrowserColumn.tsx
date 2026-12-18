/**
 * @module PlanetariumBrowserColumn
 * @fileoverview The Planetarium's left column: the target list on level 1 and the picked target's star list on
 * level 2. With a star filter chip on, the lists hold the filtered stars instead: library-wide on level 1, and
 * inside the picked target on level 2. The column folds to a thin strip, and the choice is remembered for this viewer.
 */

import React, { useCallback } from 'react';
import { QueryClientContext } from '@tanstack/react-query';
import { RadioListManager } from '../../common/radioList/RadioListManager';
import { CollapsibleColumn } from '../../common/components/CollapsibleColumn';
import { Checkbox } from '../../common/components/Checkbox';
import { Button } from '../../common/components/Button';
import { PopoverSelect } from '../../common/components/PopoverSelect';
import type { SelectableItem } from '../../common/components/SelectableList';
import type { TargetListFilterPanelProps } from '../../common/radioList/TargetListFilterPanel';
import type { SortChoice } from '../../common/hooks/targetListFiltering';
import { usePersistentFlag } from '../../common/hooks/usePersistentFlag';
import { prefetchAstronomyList } from '../../common/queries/useAstronomyListQuery';
import { TARGET_SORT_OPTIONS, type TargetListFilter } from '../hooks/useTargetListFilter';
import type { DrillInColumn } from '../hooks/useDrillInColumn';
import '../../common/styles/segmentedToggle.css';

// Page size of a target's star list; the same as useSpectrumList's, so a
// prefetch fills the page the list will ask for.
const STAR_LIST_PAGE_SIZE = 100;

/** A browsable list as the target browser and the star lists give it. */
interface BrowsableList {
  items: SelectableItem[];
  filterText: string;
  setFilterText: (text: string) => void;
  isLoading: boolean;
  isError: boolean;
  retry: () => void;
}

/** The paging of a target's star list (`useSpectrumList`). */
interface StarListPaging {
  page: number;
  setPage: (page: number) => void;
  hasMore: boolean;
  totalPages?: number;
}

/** Props for PlanetariumBrowserColumn. */
interface Props {
  /** The two levels' state and handlers (`useDrillInColumn`). */
  drill: DrillInColumn;
  /** The target browser (`useTargetBrowserItems`), for its search, loading state and labels. */
  targetBrowser: BrowsableList;
  /** The target rows to show, after the filters. */
  targetFilter: TargetListFilter;
  /** The target rows of level 1, after the Galaxies chip. */
  targetItems: SelectableItem[];
  /** What the target list says when it has no rows. */
  targetEmptyMessage: string;
  /** The shared target filter, or undefined while it loads. */
  filterPanel: TargetListFilterPanelProps | undefined;
  /** True once the site is known, so the horizon box can be used. */
  canFilterByHorizon: boolean;
  /** True when the planning time is Now. */
  isLiveTime: boolean;
  /** Target ids to highlight (targets the observatory computer has frames for). */
  highlightedIds: Set<string> | undefined;
  /** The target picked on level 1. */
  scopedTarget: string;
  /** Picks a target on level 1. */
  onSelectTarget: (id: string) => void;
  /** True when a star filter chip is on: the lists then hold the filtered stars. */
  isStarFilterActive: boolean;
  /** The stars that match the chips (library-wide on level 1, inside the picked target on level 2). */
  filteredStarList: BrowsableList;
  /** The star list on level 2 when no star filter is on. */
  starList: BrowsableList;
  /** The paging of a target's star list; a filtered list has no pages. */
  starListPaging: StarListPaging;
  /** The object selected on the sky map. */
  selectedId: string | undefined;
  /** Picks a star in a star list. */
  onSelectStar: (id: string) => void;
}

/**
 * The left column of the Planetarium.
 *
 * @func PlanetariumBrowserColumn
 * @param {Props} props - Component props.
 * @returns {React.ReactElement} The rendered column.
 */
export const PlanetariumBrowserColumn: React.FC<Props> = ({
  drill: {
    isDrilledIn, levelOnePaneRef, levelTwoPaneRef, backButtonRef,
    handleBackToLevelOne, handleLevelOneKeyDown, handleLevelTwoKeyDown,
  },
  targetBrowser, targetFilter, targetItems, targetEmptyMessage, filterPanel,
  canFilterByHorizon, isLiveTime, highlightedIds, scopedTarget, onSelectTarget,
  isStarFilterActive, filteredStarList, starList, starListPaging, selectedId, onSelectStar,
}) => {
  // The whole left column folds to a thin strip, like the Astronomy Manager's; the choice is remembered for this viewer.
  const [browserCollapsed, setBrowserCollapsed] = usePersistentFlag('astrometrics:planetarium:targetListCollapsed', false);
  const browserStripTitle = isStarFilterActive && !isDrilledIn ? 'Stars' : 'Targets';
  const browserSelectedLabel = targetBrowser.items.find((item) => item.id === scopedTarget)?.label;
  // The star picked in the star list, shown on the strip after the target.
  const shownStarList = isStarFilterActive ? filteredStarList : starList;
  const browserSelectedStar = shownStarList.items.find((item) => item.value === selectedId)?.label;

  /**
   * Starts loading a target's first page of stars while the pointer rests on
   * (or the keyboard focus reaches) its row, so the star list is ready when
   * the column slides to it.
   *
   * @param {React.SyntheticEvent<HTMLDivElement>} event - A pointer-over or focus event inside level 1.
   */
  const queryClient = React.useContext(QueryClientContext);
  const lastPrefetchedTargetRef = React.useRef<string>('');
  const handleLevelOnePrefetch = useCallback((event: React.SyntheticEvent<HTMLDivElement>) => {
    if (isStarFilterActive || !queryClient || !(event.target instanceof Element)) return;
    const row = event.target.closest('label');
    const targetId = row?.querySelector<HTMLInputElement>('input[type="radio"]')?.value;
    if (!targetId || targetId === lastPrefetchedTargetRef.current) return;
    lastPrefetchedTargetRef.current = targetId;
    void prefetchAstronomyList(queryClient, { targetId, search: '', limit: STAR_LIST_PAGE_SIZE, offset: 0 });
  }, [isStarFilterActive, queryClient]);

  // The header row of level 1: the "Show" picker (a catalog, or the targets one camera imaged) is the panel's
  // title, then the "Sort" picker and the horizon box. The pickers read and set the shared target filter, the
  // same choices Image Processing's Filter Targets panel shows; only the look differs.
  const showTitlePicker = filterPanel ? (
    <PopoverSelect
      label="Show"
      variant="title"
      options={targetFilter.showOptions}
      selectedId={targetFilter.showSelectedId}
      onSelect={targetFilter.handleShowSelect}
    />
  ) : undefined;
  const levelOneHeaderContent = (
    <span className="planetarium-display__header-controls">
      {filterPanel && (
        <PopoverSelect
          label="Sort"
          size="compact"
          options={TARGET_SORT_OPTIONS}
          selectedId={filterPanel.sort}
          onSelect={(sortId) => { if (sortId) filterPanel.onSortChange(sortId as SortChoice); }}
        />
      )}
      <span className="planetarium-display__horizon-filter">
        <Checkbox
          size="compact"
          label="Above horizon"
          checked={targetFilter.isAboveHorizonOnly}
          onChange={targetFilter.handleAboveHorizonOnlyChange}
          disabled={!canFilterByHorizon}
          title={isLiveTime
            ? 'Show only the targets that are above the horizon now'
            : 'Show only the targets that are above the horizon at the planning time'}
        />
      </span>
      <Button variant="ghost" size="small" title="Hide target column" aria-label="Hide target column" aria-expanded={true} onClick={() => setBrowserCollapsed(true)}>
        &laquo;
      </Button>
    </span>
  );

  // The two levels: level 1 is the target list (or, with a star filter on, the stars that match it in the
  // whole library); level 2 is the star list of the picked target (with a filter on, the matching stars in it).
  const pickedTargetLabel = targetBrowser.items.find((item) => item.id === scopedTarget)?.label ?? (scopedTarget || 'Stars');
  const levelTwoTitle = isStarFilterActive ? `Stars in ${pickedTargetLabel}` : pickedTargetLabel;
  // With a star chip on, level 1 is the star list; its title is the only heading, so Back is a bare arrow.
  const backLabel = isStarFilterActive ? 'Stars' : 'Targets';

  /**
   * Builds a star list: the target's stars or the stars that match the chips.
   *
   * @param {BrowsableList} list The rows and their state.
   * @param {string} title The list's title.
   * @param {React.ReactNode} headerStart The Back button, on level 2 only.
   * @param {boolean} hasPages Whether the list has pages.
   * @returns {React.ReactElement} The list.
   */
  // Only the picked star shows the selected style. A star list gets no `pendingId`: the Planetarium picks
  // at once, and the default star that a target's list asks for must not look picked as well.
  const renderStarList = (list: BrowsableList, title: string, headerStart: React.ReactNode, hasPages: boolean) => (
    <RadioListManager
      title={title}
      className="planetarium-display__level-list"
      onCollapsedChange={setBrowserCollapsed}
      hideLabel="Hide star list"
      headerStart={headerStart}
      items={list.items}
      selectedId={selectedId}
      onSelect={onSelectStar}
      onFilterOptionChange={() => {}}
      filterText={list.filterText}
      onFilterTextChange={list.setFilterText}
      filterPlaceholder="Search stars..."
      legend={
        <>
          <span><span className="selectable-list__badge selectable-list__badge--spectra">S</span> spectrum</span>
          <span><span className="selectable-list__badge selectable-list__badge--photometry">P</span> photometry</span>
        </>
      }
      isLoading={list.isLoading}
      loadingMessage="Loading stars"
      emptyMessage="No stars found for this selection."
      isError={list.isError}
      errorMessage="Could not load the stars."
      onRetry={list.retry}
      page={hasPages ? starListPaging.page : undefined}
      onPageChange={hasPages ? starListPaging.setPage : undefined}
      hasMore={hasPages ? starListPaging.hasMore : false}
      totalPages={hasPages ? starListPaging.totalPages : undefined}
    />
  );

  const levelOneList = isStarFilterActive ? (
    renderStarList(filteredStarList, 'Stars', undefined, false)
  ) : (
    <RadioListManager
      title="Targets"
      className="planetarium-display__level-list"
      onCollapsedChange={setBrowserCollapsed}
      hideLabel="Hide target list"
      items={targetItems}
      selectedId={scopedTarget}
      pendingId={scopedTarget}
      onSelect={onSelectTarget}
      filterText={targetBrowser.filterText}
      onFilterOptionChange={() => {}}
      onFilterTextChange={targetBrowser.setFilterText}
      filterPlaceholder="Search targets..."
      hideHeading={!!filterPanel}
      headerStart={showTitlePicker}
      headerContent={levelOneHeaderContent}
      highlightedIds={highlightedIds}
      isLoading={targetBrowser.isLoading}
      loadingMessage="Loading targets"
      emptyMessage={targetEmptyMessage}
      isError={targetBrowser.isError}
      errorMessage="Could not load the targets."
      onRetry={targetBrowser.retry}
    />
  );

  const backButton = (
    <Button
      ref={backButtonRef}
      variant="ghost"
      size="small"
      onClick={handleBackToLevelOne}
      title={`Back to the ${backLabel.toLowerCase()} (Escape)`}
      aria-label={`Back to ${backLabel}`}
    >
      {isStarFilterActive ? '‹' : `‹ ${backLabel}`}
    </Button>
  );
  const levelTwoList = renderStarList(isStarFilterActive ? filteredStarList : starList, levelTwoTitle, backButton, !isStarFilterActive);

  return (
    <CollapsibleColumn
      collapsed={browserCollapsed}
      onCollapsedChange={setBrowserCollapsed}
      stripTitle={browserStripTitle}
      selectedLabel={browserSelectedLabel}
      selectedDetail={browserSelectedStar}
      showLabel="Show target list"
    >
      <div className="astronomy-display__browser">
        {/* The two levels are stacked in one clipped box; showing level 2
            slides level 1 out to the left and level 2 in from the right. The
            level that is off screen is inert, so Tab and screen readers skip it. */}
        <div className="planetarium-display__drill">
          <div
            className={`planetarium-display__drill-track${isDrilledIn ? ' planetarium-display__drill-track--level-two' : ''}`}
            data-testid="planetarium-drill-track"
            data-level={isDrilledIn ? 'stars' : 'list'}
          >
            <div
              ref={levelOnePaneRef}
              className="planetarium-display__drill-pane planetarium-display__drill-pane--level-one"
              inert={isDrilledIn}
              onKeyDownCapture={isStarFilterActive ? undefined : handleLevelOneKeyDown}
              onPointerOver={handleLevelOnePrefetch}
              onFocus={handleLevelOnePrefetch}
            >
              {levelOneList}
            </div>
            <div
              ref={levelTwoPaneRef}
              tabIndex={-1}
              aria-label={`Stars of ${levelTwoTitle}`}
              className="planetarium-display__drill-pane planetarium-display__drill-pane--level-two"
              inert={!isDrilledIn}
              onKeyDown={handleLevelTwoKeyDown}
            >
              {levelTwoList}
            </div>
          </div>
        </div>
      </div>
    </CollapsibleColumn>
  );
};
