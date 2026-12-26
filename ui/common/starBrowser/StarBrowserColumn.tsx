/**
 * @module StarBrowserColumn
 * @fileoverview The left column of the Planetarium and the Astronomy Manager: the target list on level 1 and the picked target's star list on
 * level 2. With a star filter chip on, the lists hold the filtered stars instead: library-wide on level 1, and
 * inside the picked target on level 2. The column folds to a thin strip, and the choice is remembered for this viewer.
 */

import React, { useCallback } from 'react';
import { QueryClientContext } from '@tanstack/react-query';
import { RadioListManager } from '../radioList/RadioListManager';
import { CollapsibleColumn } from '../components/CollapsibleColumn';
import { Checkbox } from '../components/Checkbox';
import { Button } from '../components/Button';
import type { SelectableItem } from '../components/SelectableList';
import { TargetListFilterPanel, type TargetListFilterPanelProps } from '../radioList/TargetListFilterPanel';
import { usePersistentFlag } from '../hooks/usePersistentFlag';
import { prefetchAstronomyList } from '../queries/useAstronomyListQuery';
import type { TargetListFilter } from './useTargetListFilter';
import type { DrillInColumn } from './useDrillInColumn';
import '../styles/segmentedToggle.css';
import './starBrowser.css';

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

/** The paging of a star list. */
interface StarListPaging {
  page: number;
  setPage: (page: number) => void;
  hasMore: boolean;
  totalPages?: number;
}

/** Props for StarBrowserColumn. */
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
  /** True once the site is known, so the horizon box can be used. Leave it out to show no horizon box. */
  canFilterByHorizon?: boolean;
  /** Where the folded state is remembered for this viewer. */
  collapsedStorageKey: string;
  /** Target ids to highlight (targets the observatory computer has frames for). */
  highlightedIds?: Set<string>;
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
  /** The paging of a target's star list. */
  starListPaging: StarListPaging;
  /** The paging of the filtered list. Leave it out when that list comes whole. */
  filteredPaging?: StarListPaging;
  /** The object selected on the sky map. */
  selectedId: string | undefined;
  /** Picks a star in a star list. */
  onSelectStar: (id: string) => void;
}

/**
 * The left column.
 *
 * @func StarBrowserColumn
 * @param {Props} props - Component props.
 * @returns {React.ReactElement} The rendered column.
 */
export const StarBrowserColumn: React.FC<Props> = ({
  drill: {
    isDrilledIn, levelOnePaneRef, levelTwoPaneRef, backButtonRef,
    handleBackToLevelOne, handleLevelOneKeyDown, handleLevelTwoKeyDown,
  },
  targetBrowser, targetFilter, targetItems, targetEmptyMessage, filterPanel,
  canFilterByHorizon, collapsedStorageKey, highlightedIds, scopedTarget, onSelectTarget,
  isStarFilterActive, filteredStarList, starList, starListPaging, filteredPaging, selectedId, onSelectStar,
}) => {
  // The whole left column folds to a thin strip; the choice is remembered for this viewer.
  const [browserCollapsed, setBrowserCollapsed] = usePersistentFlag(collapsedStorageKey, false);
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

  // The Filter Targets panel on level 1 is the one Image Processing shows (catalogs, cameras, A-Z or Newest).
  // Its title row holds the horizon box, and its title folds the column, as it does there.
  const levelOneHeaderContent = canFilterByHorizon === undefined ? undefined : (
    <span className="star-browser__horizon-filter">
      <Checkbox
        size="compact"
        label="Above horizon"
        checked={targetFilter.isAboveHorizonOnly}
        onChange={targetFilter.handleAboveHorizonOnlyChange}
        disabled={!canFilterByHorizon}
      />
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
   * @param {StarListPaging | undefined} paging The list's pages, or undefined when it comes whole.
   * @returns {React.ReactElement} The list.
   */
  // Only the picked star shows the selected style. A star list gets no `pendingId`: the Planetarium picks
  // at once, and the default star that a target's list asks for must not look picked as well.
  const renderStarList = (list: BrowsableList, title: string, headerStart: React.ReactNode, paging: StarListPaging | undefined) => (
    <RadioListManager
      title={title}
      className="star-browser__level-list"
      onCollapsedChange={setBrowserCollapsed}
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
      page={paging?.page}
      onPageChange={paging?.setPage}
      hasMore={paging?.hasMore ?? false}
      totalPages={paging?.totalPages}
    />
  );

  const levelOneList = isStarFilterActive ? (
    renderStarList(filteredStarList, 'Stars', undefined, filteredPaging)
  ) : (
    <RadioListManager
      title="Targets"
      className="star-browser__level-list"
      onCollapsedChange={setBrowserCollapsed}
      items={targetItems}
      selectedId={scopedTarget}
      pendingId={scopedTarget}
      onSelect={onSelectTarget}
      filterText={targetBrowser.filterText}
      onFilterOptionChange={() => {}}
      onFilterTextChange={targetBrowser.setFilterText}
      filterPlaceholder="Search targets..."
      hideHeading={!!filterPanel}
      topPanel={filterPanel ? <TargetListFilterPanel {...filterPanel} /> : undefined}
      topPanelTitle="Filter Targets"
      topPanelHeaderContent={filterPanel ? levelOneHeaderContent : undefined}
      headerContent={filterPanel ? undefined : levelOneHeaderContent}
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
      aria-label={`Back to ${backLabel}`}
    >
      {isStarFilterActive ? '‹' : `‹ ${backLabel}`}
    </Button>
  );
  const levelTwoList = renderStarList(
    isStarFilterActive ? filteredStarList : starList, levelTwoTitle, backButton, isStarFilterActive ? filteredPaging : starListPaging,
  );

  return (
    <CollapsibleColumn
      collapsed={browserCollapsed}
      onCollapsedChange={setBrowserCollapsed}
      stripTitle={browserStripTitle}
      selectedLabel={browserSelectedLabel}
      selectedDetail={browserSelectedStar}
    >
      <div className="astronomy-display__browser">
        {/* The two levels are stacked in one clipped box; showing level 2
            slides level 1 out to the left and level 2 in from the right. The
            level that is off screen is inert, so Tab and screen readers skip it. */}
        <div className="star-browser__drill">
          <div
            className={`star-browser__drill-track${isDrilledIn ? ' star-browser__drill-track--level-two' : ''}`}
            data-testid="star-browser-track"
            data-level={isDrilledIn ? 'stars' : 'list'}
          >
            <div
              ref={levelOnePaneRef}
              className="star-browser__drill-pane star-browser__drill-pane--level-one"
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
              className="star-browser__drill-pane star-browser__drill-pane--level-two"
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
