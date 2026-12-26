/**
 * @file AstronomyManager.tsx
 * @description The Astronomy Manager display: find a star as on the Planetarium, with the filter chips
 * across the top and the target list that slides to the picked target's stars, and see each star's
 * spectrum, light curve and analysis.
 */

import React, { useState, useCallback, useEffect } from 'react';
import { StarBrowserColumn } from '../common/starBrowser/StarBrowserColumn';
import { useDrillInColumn } from '../common/starBrowser/useDrillInColumn';
import { useTargetListFilter } from '../common/starBrowser/useTargetListFilter';
import { chooseDefaultStar, useSpectrumList } from '../common/starBrowser/useSpectrumList';
import { useTargetBrowserItems } from '../common/starBrowser/useTargetBrowserItems';
import { useTargetListLogic } from '../common/hooks/useTargetListLogic';
import { useFilteredStarList } from './hooks/useFilteredStarList';
import { useSpectrumData } from './hooks/useSpectrumData';
import { SpectrumViewer } from './components/SpectrumViewer';
import { PhotometryViewer } from './components/PhotometryViewer';
import { StarSummaryCard } from './components/StarSummaryCard';
import { StellarAnalysisDetails } from './components/StellarAnalysisDetails';
import { SectionPanel } from '../common/components/SectionPanel';
import { GenericDisplayLayout } from '../common/components/GenericDisplayLayout';
import { analyzeStarPeriodicity } from '../common/services/astronomyService';
import { selectLightCurveSeries } from '../common/utils/starDisplayFormat';
import { useReportModeReady } from '../common/utils/appBootReadiness';
import { chooseTargetForStar, readHandedOffStar as readHandoffPayload, HandedOffStar } from './utils/handedOffStar';
import './styles/astronomyManager.css';
import { StarFilterBar } from '../common/components/StarFilterBar';
import { PopoverSelect } from '../common/components/PopoverSelect';
import { usePlanetariumCountsQuery } from '../common/queries/usePlanetariumCountsQuery';
import { SPECTRAL_LINE_NAMES } from '../common/types/planetariumTypes';
import { isStarFilterOn, NO_STAR_FILTERS, type StarFilters } from '../common/types/starFilterTypes';
import { useHandoffConsumer } from '../common/utils/displayHandoffStore';
import { ASTRONOMY_SELECT_TARGET_KIND, AstronomySelectTargetPayload } from '../common/utils/navigateTarget';

/** For the parts of the shared target list this screen does not use: it never sets the app's target. */
const ignore = (): void => undefined;

/**
 * AstronomyManager Component
 *
 * Main component for the astronomy display view.
 * Coordinates selection and data fetching for spectral and photometry plots.
 */
export const AstronomyManager: React.FC = () => {
  const [selectedSpectrum, setSelectedSpectrum] = useState<string>('');
  // The star waiting to load. A star handed off from another display (see
  // `useHandoffConsumer` below) is set here on mount, so it loads straight away.
  const [pendingId, setPendingId] = useState<string>('');
  // The star another screen asked for, until its record has loaded and its target has been chosen.
  const handedOffStarRef = React.useRef<{ starId: string; targetId?: string } | null>(null);

  // The target picked in the left column; its stars are on the column's second level.
  const [scopedTarget, setScopedTarget] = useState<string>('');
  // The filter chips across the top. Every chip that is on narrows the stars.
  const [starFilters, setStarFilters] = useState<StarFilters>(NO_STAR_FILTERS);
  const isStarFilterActive = isStarFilterOn(starFilters);

  const drill = useDrillInColumn('target');
  const { isDrilledIn, setModeDrilledIn, openLevelTwo, isArrowKeyPick } = drill;

  const targetBrowser = useTargetBrowserItems();
  useReportModeReady('Astronomy Manager', !targetBrowser.isLoading);
  // The shared target filter (catalogs, cameras, A-Z or Newest), as on the Planetarium.
  const targetList = useTargetListLogic(0, '', scopedTarget, ignore, undefined, undefined, false, true);
  const targetFilter = useTargetListFilter({
    filterPanel: targetList.filterPanel,
    filteredEntries: targetList.items,
    browserItems: targetBrowser.items,
    horizonCheck: null,
    targets: targetList.targets,
    cameraIndex: targetList.cameraIndex,
  });
  const { targetListItems } = targetFilter;

  /** Shows the stars of one target, on the column's second level. */
  const showTarget = useCallback((targetId: string) => {
    setStarFilters(NO_STAR_FILTERS);
    setScopedTarget(targetId);
    setModeDrilledIn('target', true);
  }, [setModeDrilledIn]);

  // Auto-select the first target once the list loads, unless a target or a star is already on the way.
  useEffect(() => {
    const firstTarget = targetListItems[0]?.id;
    if (firstTarget && !scopedTarget && !pendingId && !selectedSpectrum && !handedOffStarRef.current) {
      setScopedTarget(firstTarget);
    }
  }, [scopedTarget, pendingId, selectedSpectrum, targetListItems]);

  // The chips and their counts cover the picked target while its star list is open, else the library,
  // narrowed to the targets the list shows while a filter or a search is on.
  const filterTarget = isDrilledIn && scopedTarget ? scopedTarget : undefined;
  const isTargetListFiltered = targetFilter.isShowFilterOn || targetBrowser.filterText.trim() !== '';
  const listedTargetIds = React.useMemo(
    () => (isTargetListFiltered ? targetListItems.map((item) => item.id) : undefined),
    [isTargetListFiltered, targetListItems],
  );
  const countsQuery = usePlanetariumCountsQuery(filterTarget, listedTargetIds);
  const countsScopeLabel = filterTarget
    ? (targetBrowser.items.find((item) => item.id === filterTarget)?.label ?? filterTarget)
    : undefined;

  const starsByTarget = useSpectrumList(scopedTarget || undefined, undefined, pendingId, selectedSpectrum, setPendingId);
  const filteredStars = useFilteredStarList(starFilters, filterTarget, listedTargetIds);

  // The lines found in the library, most stars first.
  const lineOptions = React.useMemo(() => SPECTRAL_LINE_NAMES
    .map((line) => ({ line, count: countsQuery.data?.lines?.[line] ?? 0 }))
    .filter(({ line, count }) => count > 0 || line === starFilters.line)
    .sort((first, second) => second.count - first.count)
    .map(({ line, count }) => ({ id: line, label: `${line} \u00b7 ${count.toLocaleString('en-US')}` })),
  [countsQuery.data, starFilters.line]);

  /** Picks a target in the list. A pick by arrow key stays on the list, so it can be browsed. */
  const handleSelectTarget = (targetId: string) => {
    // The same target again, after a star from elsewhere: the plots go back to one of its own.
    if (targetId === scopedTarget && !starsByTarget.items.some((item) => item.value === selectedSpectrum)) {
      const ownStar = chooseDefaultStar(starsByTarget.items);
      if (ownStar) setPendingId(ownStar);
    }
    setScopedTarget(targetId);
    if (!isArrowKeyPick()) openLevelTwo('target');
  };

  useEffect(() => {
    const targetParam = new URLSearchParams(window.location.search).get('target');
    if (targetParam) showTarget(targetParam);
  }, [showTarget]);

  // Picks up a target another part of the app asked for, such as an AI agent's
  // "navigate to the Astronomy Manager with this target". The request waits in the hand-off
  // store, so it also arrives when this display was not yet mounted, or was
  // hidden or paused, at the moment it was sent.
  useHandoffConsumer<AstronomySelectTargetPayload | string>(
    'Astronomy Manager',
    ASTRONOMY_SELECT_TARGET_KIND,
    (payload) => {
      const targetId = typeof payload === 'string' ? payload : payload?.targetId;
      if (targetId) showTarget(targetId);
    }
  );

  // Picks up a star handed off from another display, such as the Planetarium's
  // "Astronomy Manager" button, in the same way.
  useHandoffConsumer<HandedOffStar>('Astronomy Manager', 'astronomySelectStar', (payload) => {
    const { starId, targetId } = readHandoffPayload(payload);
    if (!starId) return;
    // The list follows the star once its record has loaded (see below), with no chip hiding it.
    handedOffStarRef.current = { starId, targetId };
    setStarFilters(NO_STAR_FILTERS);
    setPendingId(starId);
  });

  /** Callback triggered when a new spectrum is successfully loaded into the viewer. */
  const handleLoaded = useCallback((id: string) => {
    setSelectedSpectrum(id);
    setPendingId('');
  }, []);

  const { astronomyData, loading, error, replaceAstronomyData } = useSpectrumData(
    pendingId,
    handleLoaded
  );

  // When a star was opened from another screen, show it under its own target.
  // Waits for the star's record, which holds its targets.
  useEffect(() => {
    const handedOff = handedOffStarRef.current;
    if (!handedOff || !astronomyData || astronomyData.id !== handedOff.starId) return;
    handedOffStarRef.current = null;
    const targetIds: string[] = Array.isArray(astronomyData.targetIds) ? astronomyData.targetIds : [];
    const chosen = chooseTargetForStar(targetIds, scopedTarget, handedOff.targetId);
    if (!chosen) {
      setModeDrilledIn('target', false);
      return;
    }
    // The new target would otherwise pick its own default star over the one that was asked for.
    starsByTarget.rememberPickedStar(chosen, handedOff.starId);
    setScopedTarget(chosen);
    setModeDrilledIn('target', true);
  }, [astronomyData, scopedTarget, starsByTarget, setModeDrilledIn]);

  const [isAnalyzing, setIsAnalyzing] = useState<boolean>(false);
  const [analysisError, setAnalysisError] = useState<string | null>(null);

  // A failed period search belongs to the star it ran on, so it is cleared
  // when a different star is shown.
  useEffect(() => {
    setAnalysisError(null);
  }, [astronomyData?.id]);

  /** Runs the period and transit search on the shown star and shows the result. */
  const handleAnalyze = useCallback(async () => {
    const starId = astronomyData?.id;
    if (!starId) return;
    setIsAnalyzing(true);
    setAnalysisError(null);
    try {
      const analyzedStar = await analyzeStarPeriodicity(starId);
      if (analyzedStar) replaceAstronomyData(analyzedStar);
    } catch (analysisFailure) {
      setAnalysisError(analysisFailure instanceof Error ? analysisFailure.message : String(analysisFailure));
    } finally {
      setIsAnalyzing(false);
    }
  }, [astronomyData?.id, replaceAstronomyData]);

  // A loaded star with nothing to plot gets a one-line note in place of a
  // large empty plot, so the other plot can use the room.
  const isStarLoaded = !!astronomyData && !loading && !error;
  const hasSpectrum =
    (astronomyData?.spectroscopy?.wavelengthsAngstrom?.length ?? 0) > 0 ||
    (astronomyData?.wavelength?.length ?? 0) > 0;
  const hasPhotometry = selectLightCurveSeries(astronomyData?.photometry).values.length > 0;

  // A target is marked in the list only while the shown star is one of its own.
  const starTargetIds: string[] | undefined = astronomyData?.targetIds;
  const markedTarget = !isDrilledIn && starTargetIds && !starTargetIds.includes(scopedTarget) ? '' : scopedTarget;

  const leftPanel = (
    <StarBrowserColumn
      drill={drill}
      targetBrowser={targetBrowser}
      targetFilter={targetFilter}
      targetItems={targetListItems}
      targetEmptyMessage={targetFilter.emptyMessage}
      filterPanel={targetFilter.countedFilterPanel}
      collapsedStorageKey="astrometrics:astronomyManager:targetListCollapsed"
      scopedTarget={markedTarget}
      onSelectTarget={handleSelectTarget}
      isStarFilterActive={isStarFilterActive}
      filteredStarList={filteredStars}
      filteredPaging={filteredStars}
      starList={starsByTarget}
      starListPaging={starsByTarget}
      selectedId={selectedSpectrum}
      onSelectStar={isStarFilterActive ? setPendingId : starsByTarget.selectStar}
    />
  );

  const rightPanel = (
    <div className="astronomy-display__right-column">
      <SectionPanel title="Stellar Analysis">
        <StellarAnalysisDetails
          astronomyData={astronomyData}
          onAnalyze={handleAnalyze}
          isAnalyzing={isAnalyzing}
          analysisError={analysisError}
        />
      </SectionPanel>
    </div>
  );

  const centerPanel = (
    <div className="astronomy-display__center">
    <StarFilterBar
      filters={starFilters}
      onChange={setStarFilters}
      counts={countsQuery.data}
      scopeLabel={countsScopeLabel}
      isLoading={countsQuery.isLoading}
      hideGalaxies
    >
      <PopoverSelect
        label="Lines"
        options={lineOptions}
        selectedId={starFilters.line}
        emptyLabel="All lines"
        onSelect={(line) => setStarFilters({ ...starFilters, line })}
        size="compact"
      />
    </StarFilterBar>
    <div className="astronomy-display__plots">
      <StarSummaryCard astronomyData={astronomyData} starId={selectedSpectrum || pendingId} selectedTargetId={scopedTarget} />
      {isStarLoaded && !hasSpectrum ? (
        <SectionPanel title="Spectrum" className="astronomy-display__panel--collapsed">
          <div className="astronomy-display__collapsed-note">No spectrum has been recorded for this star.</div>
        </SectionPanel>
      ) : (
        <SectionPanel title="Spectrum">
          <SpectrumViewer
            astronomyData={astronomyData}
            loading={loading}
            error={error}
            active={!!selectedSpectrum}
          />
        </SectionPanel>
      )}

      {isStarLoaded && !hasPhotometry ? (
        <SectionPanel title="Photometry" className="astronomy-display__panel--collapsed">
          <div className="astronomy-display__collapsed-note">No photometry has been recorded for this star.</div>
        </SectionPanel>
      ) : (
        <SectionPanel title="Photometry">
          <PhotometryViewer
            astronomyData={astronomyData}
            loading={loading}
            error={error}
          />
        </SectionPanel>
      )}
    </div>
    </div>
  );

  // The shell holds the three columns.
  return (
    <div className="astronomy-shell">
      <GenericDisplayLayout
        className="astronomy-display"
        leftPanel={leftPanel}
        centerPanel={centerPanel}
        rightPanel={rightPanel}
      />
    </div>
  );
};
