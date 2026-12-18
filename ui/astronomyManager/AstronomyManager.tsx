/**
 * @file AstronomyManager.tsx
 * @description The Astronomy Manager display: browse stars by target, by spectral class or by
 * feature (the tabs above the list), and see each star's spectrum, light curve and analysis.
 */

import React, { useState, useCallback, useEffect } from 'react';
import { RadioListManager } from '../common/radioList/RadioListManager';
import { useSpectrumList } from './hooks/useSpectrumList';
import { useTargetBrowserItems } from './hooks/useTargetBrowserItems';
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
import { Tabs } from '../common/components/Tabs';
import { Button } from '../common/components/Button';
import { usePlanetariumCountsQuery } from '../common/queries/usePlanetariumCountsQuery';
import { SPECTRAL_LINE_NAMES } from '../common/types/planetariumTypes';
import { NO_STAR_FILTERS, type StarFilters } from '../common/types/starFilterTypes';
import type { SelectableItem } from '../common/components/SelectableList';
import { CollapsibleColumn } from '../common/components/CollapsibleColumn';
import { usePersistentFlag } from '../common/hooks/usePersistentFlag';
import { useHandoffConsumer } from '../common/utils/displayHandoffStore';
import { ASTRONOMY_SELECT_TARGET_KIND, AstronomySelectTargetPayload } from '../common/utils/navigateTarget';

/** The three ways to browse: by target, by spectral class or by what the spectra show. */
type BrowseTab = 'targets' | 'classification' | 'features';

/** The tabs above the browse list. */
const BROWSE_TABS = [
  { id: 'targets', label: 'Targets' },
  { id: 'classification', label: 'Classification' },
  { id: 'features', label: 'Features' },
];

/** The spectral classes of the Classification tab, hottest first; `letter` is the class letter the library uses. */
const CLASS_ROWS = [
  { letter: 'O', label: 'O — Blue supergiants' }, { letter: 'B', label: 'B — Blue giants' },
  { letter: 'A', label: 'A — White stars' }, { letter: 'F', label: 'F — Yellow-white stars' },
  { letter: 'G', label: 'G — Yellow dwarfs' }, { letter: 'K', label: 'K — Orange dwarfs' },
  { letter: 'M', label: 'M — Red dwarfs' }, { letter: 'C', label: 'C — Carbon stars' },
  { letter: 'W', label: 'WR — Wolf–Rayet stars' },
];

/** Names a count such as "1 star" or "12 stars". */
const starCountText = (count: number): string => `${count.toLocaleString('en-US')} ${count === 1 ? 'star' : 'stars'}`;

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

  // The tab picks how the stars are browsed. Each tab keeps its own pick, so switching tabs keeps
  // the star list of the tab that is shown.
  const [browseTab, setBrowseTab] = useState<BrowseTab>('targets');
  const [selectedTarget, setSelectedTarget] = useState<string>('');
  const [selectedClass, setSelectedClass] = useState<string>('');
  const [selectedFeature, setSelectedFeature] = useState<string>('');
  // The search text of the Classification and Features lists (the Targets list keeps its own).
  const [classSearch, setClassSearch] = useState<string>('');
  const [featureSearch, setFeatureSearch] = useState<string>('');

  const targetBrowser = useTargetBrowserItems();
  useReportModeReady('Astronomy Manager', !targetBrowser.isLoading);

  // Auto-select the first target once the list loads, unless one is
  // already chosen (including via the ?target= hand-off below).
  useEffect(() => {
    const firstTarget = targetBrowser.items[0]?.id;
    if (firstTarget && !selectedTarget) setSelectedTarget(firstTarget);
  }, [selectedTarget, targetBrowser.items]);

  const activeTargetId = selectedTarget || undefined;
  // The Classification and Features lists count the whole library.
  const countsQuery = usePlanetariumCountsQuery(undefined);

  const classItems: SelectableItem[] = React.useMemo(() => CLASS_ROWS
    .map(({ letter, label }) => ({ letter, label, count: countsQuery.data?.classes?.[letter] ?? 0 }))
    .filter(({ count }) => count > 0)
    .map(({ letter, label, count }) => ({
      id: letter, value: letter, label, subtitle: starCountText(count), tooltip: `Stars measured as class ${label}`,
    })), [countsQuery.data]);

  const featureItems: SelectableItem[] = React.useMemo(() => {
    const counts = countsQuery.data;
    const lineRows = SPECTRAL_LINE_NAMES
      .map((line) => ({ line, count: counts?.lines?.[line] ?? 0 }))
      .sort((first, second) => second.count - first.count);
    const rows = [
      { id: 'emission', label: 'Emission-line stars', count: counts?.emission ?? 0, tooltip: 'Stars whose spectrum shows their own emission lines' },
      { id: 'variable', label: 'Variable stars', count: counts?.variable ?? 0, tooltip: 'Stars whose period or dip search found something' },
      ...lineRows.map(({ line, count }) => ({ id: `line:${line}`, label: line, count, tooltip: `Stars whose spectrum shows the ${line} line` })),
    ];
    return rows.filter((row) => row.count > 0)
      .map((row) => ({ id: row.id, value: row.id, label: row.label, subtitle: starCountText(row.count), tooltip: row.tooltip }));
  }, [countsQuery.data]);

  // The filters of the star list on the Classification and Features tabs, sent as `stars:query_filtered`.
  const tabFilters: StarFilters = React.useMemo(() => {
    if (browseTab === 'classification' && selectedClass) return { ...NO_STAR_FILTERS, spectralClass: selectedClass };
    if (browseTab === 'features' && selectedFeature) {
      return {
        ...NO_STAR_FILTERS,
        emission: selectedFeature === 'emission',
        variable: selectedFeature === 'variable',
        line: selectedFeature.startsWith('line:') ? selectedFeature.slice('line:'.length) : null,
      };
    }
    return NO_STAR_FILTERS;
  }, [browseTab, selectedClass, selectedFeature]);

  const starsByTarget = useSpectrumList(browseTab === 'targets' ? activeTargetId : undefined, undefined, pendingId, selectedSpectrum, setPendingId);
  const filteredStars = useFilteredStarList(tabFilters, undefined);
  const matchesSearch = (search: string) => (item: SelectableItem) => item.label.toLowerCase().includes(search.trim().toLowerCase());
  const shownClassItems = classItems.filter(matchesSearch(classSearch));
  const shownFeatureItems = featureItems.filter(matchesSearch(featureSearch));
  const starList = browseTab === 'targets' ? starsByTarget : filteredStars;

  let starListTitle = 'Select a target';
  let starListEmptyMessage = 'No stars found for this selection.';
  if (browseTab === 'targets') {
    if (activeTargetId) starListTitle = `Stars in ${activeTargetId}`;
  } else if (browseTab === 'classification') {
    starListTitle = selectedClass ? `Stars of class ${CLASS_ROWS.find((row) => row.letter === selectedClass)?.label ?? selectedClass}` : 'Stars';
    if (!selectedClass) starListEmptyMessage = 'Pick a class above.';
  } else {
    const feature = featureItems.find((item) => item.id === selectedFeature);
    starListTitle = feature ? `Stars: ${feature.label}` : 'Stars';
    if (!selectedFeature) starListEmptyMessage = 'Pick a feature above.';
  }

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const targetParam = params.get('target');
    if (targetParam) {
      setSelectedTarget(targetParam);
      setBrowseTab('targets');
    }
  }, []);

  // Picks up a target another part of the app asked for, such as an AI agent's
  // "navigate to the Astronomy Manager with this target". The target browser
  // switches to "By target" and selects it. The request waits in the hand-off
  // store, so it also arrives when this display was not yet mounted, or was
  // hidden or paused, at the moment it was sent.
  useHandoffConsumer<AstronomySelectTargetPayload | string>(
    'Astronomy Manager',
    ASTRONOMY_SELECT_TARGET_KIND,
    (payload) => {
      const targetId = typeof payload === 'string' ? payload : payload?.targetId;
      if (!targetId) return;
      setSelectedTarget(targetId);
      setBrowseTab('targets');
    }
  );

  // Picks up a star handed off from another display, such as the Planetarium's
  // "Open in Astronomy Manager" action. The request waits in the hand-off
  // store, so it also arrives when this display was not yet mounted, or was
  // hidden or paused, at the moment it was sent.
  useHandoffConsumer<HandedOffStar>('Astronomy Manager', 'astronomySelectStar', (payload) => {
    const { starId, targetId } = readHandoffPayload(payload);
    if (!starId) return;
    // The Targets list follows the star once its record has loaded (see below).
    handedOffStarRef.current = { starId, targetId };
    setBrowseTab('targets');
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

  // When a star was opened from another screen, show it under its own target rather than under
  // the first target of the list. Waits for the star's record, which holds its targets.
  useEffect(() => {
    const handedOff = handedOffStarRef.current;
    if (!handedOff || !astronomyData || astronomyData.id !== handedOff.starId) return;
    handedOffStarRef.current = null;
    const targetIds: string[] = Array.isArray(astronomyData.targetIds) ? astronomyData.targetIds : [];
    const chosen = chooseTargetForStar(targetIds, selectedTarget, handedOff.targetId);
    // The new target would otherwise pick its own default star over the one that was asked for.
    if (chosen) starsByTarget.rememberPickedStar(chosen, handedOff.starId);
    if (chosen && chosen !== selectedTarget) {
      setSelectedTarget(chosen);
    }
  }, [astronomyData, selectedTarget, starsByTarget]);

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

  // The whole left column folds to a thin strip, like Image Processing's; the choice is remembered for this viewer.
  const [browserCollapsed, setBrowserCollapsed] = usePersistentFlag('astrometrics:astronomyManager:targetListCollapsed', false);
  const browserSelectedLabel = targetBrowser.items.find((item) => item.id === selectedTarget)?.label;
  // The star picked in the star list, shown on the strip after the target.
  const browserSelectedStar = starList.items.find((item) => item.value === selectedSpectrum)?.label;

  const leftPanel = (
    <CollapsibleColumn
      collapsed={browserCollapsed}
      onCollapsedChange={setBrowserCollapsed}
      stripTitle="Targets"
      selectedLabel={browserSelectedLabel}
      selectedDetail={browserSelectedStar}
      showLabel="Show target list"
    >
      <div className="astronomy-display__browser">
        <RadioListManager
          title="Targets"
          hideHeading
          className="astronomy-display__primary-list"
          onCollapsedChange={setBrowserCollapsed}
          hideLabel="Hide target list"
          listHeader={
            <div className="astronomy-display__browse-tabs">
              <Tabs
                tabs={BROWSE_TABS}
                selectedId={browseTab}
                onChange={(tabId) => setBrowseTab(tabId as BrowseTab)}
                ariaLabel="Browse stars by"
                idPrefix="astronomy-browse"
                size="compact"
              />
              <Button variant="ghost" size="small" title="Hide target list" aria-label="Hide target list" aria-expanded={true} onClick={() => setBrowserCollapsed(true)}>
                &laquo;
              </Button>
            </div>
          }
          items={browseTab === 'targets' ? targetBrowser.items : browseTab === 'classification' ? shownClassItems : shownFeatureItems}
          selectedId={browseTab === 'targets' ? selectedTarget : browseTab === 'classification' ? selectedClass : selectedFeature}
          pendingId={browseTab === 'targets' ? selectedTarget : undefined}
          onSelect={(id) => {
            if (browseTab === 'targets') setSelectedTarget(id);
            else if (browseTab === 'classification') setSelectedClass((current) => (current === id ? '' : id));
            else setSelectedFeature((current) => (current === id ? '' : id));
          }}
          onFilterOptionChange={() => {}}
          filterText={browseTab === 'targets' ? targetBrowser.filterText : browseTab === 'classification' ? classSearch : featureSearch}
          onFilterTextChange={browseTab === 'targets' ? targetBrowser.setFilterText : browseTab === 'classification' ? setClassSearch : setFeatureSearch}
          filterPlaceholder={browseTab === 'targets' ? 'Search targets...' : browseTab === 'classification' ? 'Search classes...' : 'Search features...'}
          isLoading={browseTab === 'targets' ? targetBrowser.isLoading : countsQuery.isLoading}
          loadingMessage={browseTab === 'targets' ? 'Loading targets' : 'Loading counts'}
          emptyMessage={browseTab === 'targets' ? 'No targets found.' : browseTab === 'classification' ? 'No classes found.' : 'No features found.'}
          isError={browseTab === 'targets' ? targetBrowser.isError : false}
          errorMessage="Could not load the targets."
          onRetry={targetBrowser.retry}
        />

        <RadioListManager
          title={starListTitle}
          className="astronomy-display__star-list"
          items={starList.items}
          selectedId={selectedSpectrum}
          pendingId={pendingId}
          onSelect={browseTab === 'targets' ? starsByTarget.selectStar : setPendingId}
          onFilterOptionChange={() => {}}
          filterText={starList.filterText}
          onFilterTextChange={starList.setFilterText}
          legend={
            <>
              <span><span className="selectable-list__badge selectable-list__badge--spectra">S</span> spectrum</span>
              <span><span className="selectable-list__badge selectable-list__badge--photometry">P</span> photometry</span>
            </>
          }
          isLoading={starList.isLoading}
          loadingMessage="Loading stars"
          emptyMessage={starListEmptyMessage}
          isError={starList.isError}
          errorMessage="Could not load the stars."
          onRetry={starList.retry}
          page={starList.page}
          onPageChange={starList.setPage}
          hasMore={starList.hasMore}
          totalPages={starList.totalPages}
        />
      </div>
    </CollapsibleColumn>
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
    <div className="astronomy-display__plots">
      <StarSummaryCard astronomyData={astronomyData} starId={selectedSpectrum || pendingId} selectedTargetId={activeTargetId ?? ''} />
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
