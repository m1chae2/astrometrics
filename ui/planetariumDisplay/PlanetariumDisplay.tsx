/**
 * @module planetariumDisplay
 * @fileoverview Root container component for the Planetarium display panel.
 *
 * Coordinates the CelestialSkyMap canvas renderer, the left browser column
 * (`StarBrowserColumn`), the floating PlanetariumInfoCard, and the
 * framing panel. Keeps the selected object, takes the hand-offs from other
 * displays, and runs the three-priority source lookup used by
 * handleSelectObject. The left column's filters, its two levels, the selected
 * object's visibility and the objects the sky draws live in their own hooks.
 */

import React, { useRef, useState, useCallback, useMemo, useEffect } from 'react';
import { GenericDisplayLayout } from '../common/components/GenericDisplayLayout';
import { CelestialSkyMap } from './components/CelestialSkyMap';
import { PlanetariumInfoCard } from './components/PlanetariumInfoCard';
import { AlignmentPointCard } from './components/AlignmentPointCard';
import { findAlignmentForSource, isSameTarget, firstOffsetOf } from './utils/alignmentMatch';
import { StarFilterBar } from '../common/components/StarFilterBar';
import { PlanetariumToolbar } from './components/PlanetariumToolbar';
import { PlanetariumContextMenu } from './components/PlanetariumContextMenu';
import { PlanetariumDateTimeModal } from './components/PlanetariumDateTimeModal';
import { StarBrowserColumn } from '../common/starBrowser/StarBrowserColumn';
import { FramingPanel } from './components/FramingPanel';
import type { FramingPanelCorners } from './layers/FramingOverlay';
import { usePlanningTime } from '../common/context/PlanningTimeContext';
import { useConstellationLines } from './hooks/useConstellationLines';
import { useObserverLocation } from './hooks/useObserverLocation';
import { useTargetsBelowHorizon } from './hooks/useTargetsBelowHorizon';
import { useOverlayToggles } from './hooks/useOverlayToggles';
import { useSunPlaces } from './hooks/useSunPlaces';
import { useKeepOutZones } from './hooks/useKeepOutZones';
import { useSkylineMap } from './hooks/useSkylineMap';
import { withCells } from './utils/keepOutAreas';
import { useEquipmentConfiguration } from '../common/hooks/useEquipmentConfiguration';
import { useAlignmentSessionData } from './hooks/useAlignmentSessionData';
import { useTrackingRiskMap } from './hooks/useTrackingRiskMap';
import { useSourceMerging } from './hooks/useSourceMerging';
import { useTargetListFilter } from '../common/starBrowser/useTargetListFilter';
import { useDrillInColumn } from '../common/starBrowser/useDrillInColumn';
import { useSelectedSourceVisibility } from './hooks/useSelectedSourceVisibility';
import { useSkyVisibleObjects } from './hooks/useSkyVisibleObjects';
import type { PlanetariumSource, PlanetariumTarget } from '../common/types/planetariumTypes';
import type { AlignmentAttempt } from '../common/types/backendTypes';
import type { PlacedAlignment } from '../common/types/planetariumTypes';
import { NO_STAR_FILTERS, type StarFilters } from '../common/types/starFilterTypes';
import { useTargetContext } from '../common/context/TargetContext';
import { useTargetListLogic } from '../common/hooks/useTargetListLogic';
import { useRemoteStatusContext } from '../common/context/RemoteStatusContext';
import { useTelescopeStatus } from '../common/hooks/useTelescopeStatus';
import { safeParse } from './utils/coordinateUtils';
import { showsTheSame, useForwardedCallbacks } from './utils/steadyProps';
import { DeepCatalogPrompt } from './components/DeepCatalogPrompt';
import { StarSourcesStatus } from './components/StarSourcesStatus';
import { useFilteredStars } from './hooks/useFilteredStars';
import { useGalaxyTargetsQuery } from '../common/queries/useGalaxyTargetsQuery';
import { useDetectedFieldObjectsQuery } from '../common/queries/useDetectedFieldObjectsQuery';
import { detectedGalaxyLayers } from './layers/detectedGalaxies';
import { usePlanetariumCountsQuery } from '../common/queries/usePlanetariumCountsQuery';
import { useStackPictures } from './hooks/useStackPictures';
import { completeStarFromLibrary, readMeasuredSpectralType, readStarTargets } from './utils/libraryStarCard';
import { chooseTargetForStar } from '../astronomyManager/utils/handedOffStar';
import { consumeHandoff, usePendingHandoff, useHandoffConsumer } from '../common/utils/displayHandoffStore';
import { useTargetBrowserItems } from '../common/starBrowser/useTargetBrowserItems';
import { useSpectrumList } from '../common/starBrowser/useSpectrumList';
import { useReportModeReady } from '../common/utils/appBootReadiness';
import './styles/planetariumDisplay.css';

// Field of view, in degrees, the sky map zooms to when a star is picked from
// the star list or handed over from the Astronomy Manager. Wide enough to
// show the star's neighbours, tight enough that the star is easy to find.
const STAR_PICK_FOV_DEG = 1.0;

/**
 * The left column, rendered again only when something it shows has changed. The display renders
 * again whenever the sky view moves far enough to ask for other stars, and the column's long lists
 * are slow to render.
 */
const SteadyStarBrowserColumn = React.memo(StarBrowserColumn, showsTheSame);

/**
 * Gives a library target as the selected object its card shows.
 *
 * @param target The target.
 * @returns The object.
 */
const sourceOfTarget = (target: PlanetariumTarget): PlanetariumSource => ({
  id: target.id,
  ra: target.ra,
  dec: target.dec,
  name: target.common_name || target.id,
  has_spectra: false,
  has_photometry: false,
  type: 'target',
});

/**
 * Root panel component for the Planetarium Display.
 *
 * Renders a three-column GenericDisplayLayout: a target search list on the left,
 * an interactive CelestialSkyMap in the center, and floating overlay cards for
 * object details and scientific plot panels.
 *
 * @func PlanetariumDisplay
 * @returns {React.ReactElement} The rendered planetarium layout.
 */
export const PlanetariumDisplay: React.FC = () => {
  const [selectedSource, setSelectedSource] = useState<PlanetariumSource | null>(null);
  const [contextSource, setContextSource] = useState<PlanetariumSource | null>(null);
  const [contextPos, setContextPos] = useState<{ x: number; y: number } | null>(null);

  // Bumped only by an explicit pick from the target list, never by a canvas
  // click, so CelestialSkyMap can tell the two apart: a list pick slews the
  // camera to the target, a canvas click just selects it in place.
  const [slewRequestId, setSlewRequestId] = useState<number>(0);
  // Whether the pending slew should also turn tracking on. Set in the same
  // update that bumps slewRequestId, so the map sees the two together.
  const [trackOnSlew, setTrackOnSlew] = useState<boolean>(false);

  // Bumped by the toolbar's "Find telescope" button.
  const [telescopeCenterRequestId, setTelescopeCenterRequestId] = useState<number>(0);

  // Get telescope connection and telemetry
  const { telescopeConnection, telemetry } = useTelescopeStatus();

  // All overlay and plot visibility toggles
  const {
    showStars, setShowStars,
    showFOVOutline, setShowFOVOutline,
    showEnvironment, setShowEnvironment,
    showKeepOutZones, setShowKeepOutZones,
    showGrid, setShowGrid,
    showMyStars, setShowMyStars,
    showConstellations, setShowConstellations,
    showTelescope, setShowTelescope,
  } = useOverlayToggles();

  // Trees and houses that block part of the sky, as the backend's sky map says. The settings are
  // read too, for a backend that does not send the map's cells yet.
  const { zones: keepOutZones, lowestAltitudeDeg } = useKeepOutZones();
  const skylineView = useSkylineMap();
  const skylineMap = useMemo(
    () => withCells(skylineView, keepOutZones, lowestAltitudeDeg),
    [skylineView, keepOutZones, lowestAltitudeDeg],
  );
  const hasKeepOuts = !!skylineMap && (
    skylineMap.map.cells.length > 0 || skylineMap.map.scanning || skylineMap.map.min_altitude_deg > 0
  );

  // Mount tracking risk heatmap toggle state
  const [showTrackingRisk, setShowTrackingRisk] = useState<boolean>(false);

  // The alignments of a past night, or the newest of each target
  const {
    availableSessions,
    selectedSessionId,
    setSelectedSessionId,
    activeAlignmentTargets,
    activePolarAlignment,
  } = useAlignmentSessionData(telemetry);
  const { trackingRisk } = useTrackingRiskMap(showTrackingRisk);

  // The Images layer: each target's stack picture laid on the sky. It is its own layer, so it
  // shows in both browse modes while its switch is on.
  const stackPictureLayer = useStackPictures();

  const [viewerCenter, setViewerCenter] = useState<{ ra: number; dec: number } | null>(null);
  const [currentFOV, setCurrentFOV] = useState<number>(90.0);
  // Corners of the framing panels the sky map outlines (set by the framing panel).
  const [framingPanels, setFramingPanels] = useState<FramingPanelCorners[]>([]);
  // The framing panel opens from the Framing button on the selected object's info card.
  const [isFramingOpen, setIsFramingOpen] = useState<boolean>(false);
  const framingButtonRef = React.useRef<HTMLButtonElement>(null);
  // Set when the panel's Close is pressed, so focus goes back to the card's Framing button
  // once the full card (and that button) is shown again.
  const returnFocusToFramingButton = React.useRef(false);
  /** Closes the framing panel; focus then returns to the card's Framing button. */
  const closeFraming = useCallback(() => {
    returnFocusToFramingButton.current = true;
    setIsFramingOpen(false);
  }, []);
  useEffect(() => {
    if (!isFramingOpen && returnFocusToFramingButton.current) {
      returnFocusToFramingButton.current = false;
      framingButtonRef.current?.focus();
    }
  }, [isFramingOpen]);

  // Date and Time controls. The time is the shared planning time: picking a
  // date here fixes it for every planning display, and it follows changes made
  // elsewhere. Playback (the play button and slider on the sky map) is a local
  // animation on top of it and is never published.
  const [isTimeModalOpen, setIsTimeModalOpen] = useState<boolean>(false);
  const { planningTime, setPlanningTime, returnToNow } = usePlanningTime();
  // When the planning time is Now, the sky follows the system clock. Nothing
  // ticks in React state for this: a tick re-rendered this whole display (and
  // restarted the sky map's render loop) every second. The sky map reads the
  // clock itself.
  const isLiveTime = planningTime === null;
  const currentDate = useMemo(() => (planningTime === null ? new Date() : new Date(planningTime)), [planningTime]);

  // The date the time dialog starts from: now (when it opens) in live mode.
  const dialogDate = useMemo(
    () => (isLiveTime ? new Date() : currentDate),
    // eslint-disable-next-line react-hooks/exhaustive-deps -- refreshed each time the dialog opens
    [isLiveTime, currentDate, isTimeModalOpen],
  );

  const handleDateChange = useCallback((date: Date) => {
    setPlanningTime(date);
  }, [setPlanningTime]);

  const handleResetToNow = useCallback(() => {
    returnToNow();
  }, [returnToNow]);

  // Center RA/Dec parsed cleanly to numbers (degrees)
  const raValue = useMemo(() => safeParse(viewerCenter?.ra), [viewerCenter?.ra]);
  const decValue = useMemo(() => safeParse(viewerCenter?.dec), [viewerCenter?.dec]);

  // Bundled constellation stick-figure lines: fetched once (no ra/dec/radius —
  // the whole dataset is static and small) rather than re-queried on pan/zoom.
  const { lines: constellationLines } = useConstellationLines(showConstellations);

  const { stars, targets, deepCatalogStatus, libraryTargets, starsError } = useSourceMerging(
    raValue, decValue, currentFOV, showStars,
  );

  const { location, loading: isLocationLoading } = useObserverLocation();
  const { configuration: equipmentConfig } = useEquipmentConfiguration();

  const {
    selectedTarget: selectedTargetId,
    setSelectedTarget: setSelectedTargetId,
    pendingTarget,
    setPendingTarget,
    reloadKey
  } = useTargetContext();

  const { remoteTargets } = useRemoteStatusContext();
  const targetList = useTargetListLogic(
    reloadKey,
    pendingTarget,
    selectedTargetId,
    setPendingTarget,
    setSelectedTargetId,
    remoteTargets,
    false,
    true
  );

  const selectedTarget = useMemo(() => {
    return libraryTargets.find(target => target.id === selectedTargetId) || null;
  }, [libraryTargets, selectedTargetId]);

  // The left column lists targets; `scopedTarget` is the one whose stars are open on level 2 --
  // independent of `selectedTargetId`, which is whatever object (a target or one of its stars) is
  // selected on the sky.
  const [scopedTarget, setScopedTarget] = useState<string>('');
  // The filter chips above the sky. Every chip that is on narrows the stars (AND).
  const [starFilters, setStarFilters] = useState<StarFilters>(NO_STAR_FILTERS);

  // Drill-in: the column shows either its list (level 1) or the stars of the picked target (level 2).
  const drill = useDrillInColumn('target');
  const { setModeDrilledIn, openLevelTwo, isArrowKeyPick, runAfterSlide } = drill;

  const targetBrowser = useTargetBrowserItems();
  // The sky map's own catalog sources (useSourceMerging) don't expose a
  // loading flag; the target/star browser sidebar's does and fetches on the
  // same mount, so it's a reasonable proxy for "this view has real data."
  useReportModeReady('Planetarium', !targetBrowser.isLoading);

  // Which targets are under the horizon at the planning time (null until the
  // site is known). Drives the muted "Below" badge and the horizon filter.
  const horizonCheck = useTargetsBelowHorizon(libraryTargets, location, !isLocationLoading, planningTime);

  // The shared target filter (By catalog or By camera, A–Z or Newest), the same
  // one Image Processing shows in its Filter Targets panel, and the horizon box.
  const targetFilter = useTargetListFilter({
    filterPanel: targetList.filterPanel,
    filteredEntries: targetList.items,
    browserItems: targetBrowser.items,
    horizonCheck,
    targets: targetList.targets,
    cameraIndex: targetList.cameraIndex,
  });
  const { targetListItems } = targetFilter;

  // The Galaxies chip keeps only the galaxy targets in the target list and on the sky.
  const galaxyIds = useGalaxyTargetsQuery(starFilters.galaxies).data;
  // The galaxies astrometry saw on the library's stacks. Targets always take their shape; the other
  // galaxies are outlined on the sky only while the chip is on.
  const detectedObjects = useDetectedFieldObjectsQuery().data;
  const galaxyKeys = useMemo(() => (galaxyIds ? new Set(galaxyIds) : null), [galaxyIds]);
  const shownTargetItems = useMemo(
    () => (starFilters.galaxies && galaxyKeys ? targetListItems.filter((item) => galaxyKeys.has(item.id)) : targetListItems),
    [starFilters.galaxies, galaxyKeys, targetListItems],
  );
  const skyFilteredEntries = useMemo(
    () => (starFilters.galaxies && galaxyKeys
      ? targetList.items.filter((item) => galaxyKeys.has(item.id) || galaxyKeys.has(item.label))
      : targetList.items),
    [starFilters.galaxies, galaxyKeys, targetList.items],
  );
  const targetEmptyMessage = starFilters.galaxies && galaxyKeys ? 'No galaxy targets found.' : targetFilter.emptyMessage;

  // Auto-select the first target once the list loads, unless one is
  // already scoped (including via a deep link elsewhere in this file).
  // It picks from the list as shown, so with the horizon filter on the
  // first pick is a target that is up. A target already picked stays
  // picked when the filter later hides it.
  useEffect(() => {
    if (!scopedTarget && !selectedTarget && targetListItems.length > 0) {
      setScopedTarget(targetListItems[0].id);
    }
  }, [scopedTarget, selectedTarget, targetListItems]);

  // The map marks the target chosen anywhere in the app. Its card and its row in the list follow, so
  // the three never show different targets.
  const pickedId = selectedSource?.id;
  useEffect(() => {
    if (!selectedTarget || pickedId === selectedTarget.id) return;
    setSelectedSource(sourceOfTarget(selectedTarget));
    setScopedTarget(selectedTarget.id);
  }, [selectedTarget, pickedId]);

  // The Planetarium picks no default star, so the list gets no pending id and no setter. A default
  // star written to the shared pending target would mark it on the other screens.
  const starsInScopedTarget = useSpectrumList(
    scopedTarget || undefined,
    reloadKey,
    undefined,
    selectedTargetId
  );

  // The chips and their counts cover the picked target's stars while its star list is open, else the library.
  const filterTarget = drill.isDrilledIn && scopedTarget ? scopedTarget : undefined;
  // With a catalog, camera, search, horizon box or Galaxies chip filter on, the chips count over the targets
  // the list shows (the horizon box keeps the targets that are up now; the list changes as they rise and set,
  // and the counts follow it). With none on, they count the whole library.
  const isTargetListFiltered = targetFilter.isShowFilterOn || (targetFilter.isAboveHorizonOnly && !!horizonCheck)
    || targetBrowser.filterText.trim() !== '' || starFilters.galaxies;
  const listedTargetIds = useMemo(
    () => (isTargetListFiltered ? shownTargetItems.map((item) => item.id) : undefined),
    [isTargetListFiltered, shownTargetItems],
  );
  const countsQuery = usePlanetariumCountsQuery(filterTarget, listedTargetIds);
  const countsScopeLabel = filterTarget
    ? (targetBrowser.items.find((item) => item.id === filterTarget)?.label ?? filterTarget)
    : undefined;
  // The stars that match the chips: the left list and the sky show them while any star chip is on.
  const filteredStars = useFilteredStars(starFilters, filterTarget, listedTargetIds);
  const isStarFilterActive = filteredStars.isActive;
  const scopedStarList = isStarFilterActive ? filteredStars : starsInScopedTarget;

  // Sync details from Backend for selectedSource visibility status
  const targetTimeIso = isLiveTime ? undefined : currentDate.toISOString();
  const sunPlaces = useSunPlaces(targetTimeIso);

  // The card shows the full type our own spectrum gave (such as "Be"); the lists keep the class letter.
  const measuredTypeStarId = selectedSource?.type === 'star' && selectedSource.has_spectra ? selectedSource.id : null;
  useEffect(() => {
    if (!measuredTypeStarId) return undefined;
    const abort = new AbortController();
    void readMeasuredSpectralType(measuredTypeStarId, abort.signal).then((measuredSpectralType) => {
      if (!measuredSpectralType) return;
      setSelectedSource((current) => (
        current && current.id === measuredTypeStarId ? { ...current, measuredSpectralType } : current
      ));
    });
    return () => abort.abort();
  }, [measuredTypeStarId]);

  // The id of the object whose rise and set times are still being asked for; the card shows a
  // loading bar for just those until they come.
  const visibilityPendingId = useSelectedSourceVisibility(selectedSource, setSelectedSource, targetTimeIso, isLiveTime);


  /**
   * Resolves the selected object ID to a PlanetariumSource and updates viewport center.
   *
   * Searches three sources in priority order:
   * 1. Local library targets (libraryTargets from usePlanetariumTargets)
   * 2. Target list entries (targetList.targets from useTargetListLogic)
   * 3. Stars in the target list (targetList.stars)
   *
   * @param {string} id - The object ID to look up.
   * @returns {void}
   */
  const handleSelectObject = useCallback((id: string) => {
    setSelectedTargetId(id);
    setPendingTarget(id);
    setTrackOnSlew(false);
    setSlewRequestId(prev => prev + 1);

    // First try libraryTargets (local catalog targets)
    const matchedTarget = libraryTargets.find(target => target.id === id);
    if (matchedTarget) {
      setViewerCenter({ ra: matchedTarget.ra, dec: matchedTarget.dec });
      setSelectedSource(sourceOfTarget(matchedTarget));
      return;
    }

    // Next, try targets from targetList.targets
    const listMatchedTarget = targetList.targets.find(target => target.id === id);
    if (listMatchedTarget) {
      // The target list gives sexagesimal text ("19 59 36.4" hours, "+22 43 16" degrees).
      const listRa = safeParse(listMatchedTarget.ra, true);
      const listDec = safeParse(listMatchedTarget.dec, false);
      setViewerCenter({ ra: listRa, dec: listDec });
      setSelectedSource({
        id: listMatchedTarget.id || 'unknown',
        ra: listRa,
        dec: listDec,
        name: listMatchedTarget.name || listMatchedTarget.id || 'unknown',
        has_spectra: false,
        has_photometry: false,
        type: 'target'
      });
      return;
    }

    // Finally, try stars from targetList.stars
    const matchedStar = targetList.stars.find(star => star.id === id || star.name === id);
    if (matchedStar) {
      const raNum = safeParse(matchedStar.ra);
      const decNum = safeParse(matchedStar.dec, false);
      const starId = matchedStar.name || matchedStar.id || id;
      setViewerCenter({ ra: raNum, dec: decNum });
      setSelectedSource({
        id: starId,
        ra: raNum,
        dec: decNum,
        name: matchedStar.name || matchedStar.id || id,
        has_spectra: !!matchedStar.has_spectra,
        has_photometry: !!matchedStar.has_photometry,
        type: 'star'
      });
    }
    // setPendingTarget is a useState setter and therefore stable, so listing it
    // changes nothing at runtime -- matching how the sibling callback below
    // already declares it.
  }, [libraryTargets, targetList.targets, targetList.stars, setSelectedTargetId, setPendingTarget]);

  // Consumes a "Show on sky" request (from another display or an agent
  // "navigate" request). The hand-off store keeps a request that arrived while this display
  // was hidden, paused or not yet mounted. The request waits until the target
  // lists have loaded, then centers and selects the target like a pick from the
  // list. The sky already follows the shared planning time, so the target is
  // shown at that time.
  const showOnSkyRequest = usePendingHandoff<{ targetId?: string; fovDeg?: number }>('Planetarium', 'showOnSky');
  const targetListsLoaded = libraryTargets.length > 0 || targetList.targets.length > 0;
  useEffect(() => {
    if (!showOnSkyRequest || !targetListsLoaded) return;
    consumeHandoff(showOnSkyRequest);
    const requestedTargetId = showOnSkyRequest.payload?.targetId;
    if (typeof requestedTargetId !== 'string' || requestedTargetId === '') return;
    handleSelectObject(requestedTargetId);
    const requestedFovDeg = showOnSkyRequest.payload?.fovDeg;
    if (typeof requestedFovDeg === 'number' && requestedFovDeg > 0) setCurrentFOV(requestedFovDeg);
    setScopedTarget(requestedTargetId);
    // Like a pick from the list: the column shows the target's stars.
    setModeDrilledIn('target', true);
  }, [showOnSkyRequest, targetListsLoaded, handleSelectObject, setModeDrilledIn]);

  /**
   * Centers the sky map on and selects a star handed off from Astronomy
   * Manager's "Locate in Planetarium" action.
   *
   * Unlike handleSelectObject, this doesn't look the star up in
   * libraryTargets/targetList -- those lists are paginated/query-scoped and
   * may not contain the handed-off star, so the RA/Dec and flags carried in
   * the hand-off itself are used directly instead.
   *
   * Also zooms the map to `STAR_PICK_FOV_DEG` and turns tracking on.
   *
   * @param {PlanetariumSource} source - The star to center on and select.
   * @returns {void}
   */
  const applyLocateStar = useCallback((source: PlanetariumSource) => {
    setViewerCenter({ ra: source.ra, dec: source.dec });
    setSelectedSource(source);
    setSelectedTargetId(source.id);
    setPendingTarget(source.id);
    setCurrentFOV(STAR_PICK_FOV_DEG);
    setTrackOnSlew(true);
    setSlewRequestId(prev => prev + 1);
  }, [setSelectedTargetId, setPendingTarget]);


  // A selected star that no library target holds: the target list then marks none.
  const [looseStarId, setLooseStarId] = useState<string>('');
  const scopedTargetRef = useRef(scopedTarget);
  useEffect(() => { scopedTargetRef.current = scopedTarget; }, [scopedTarget]);
  const followedStarRef = useRef<string>('');

  /**
   * Makes the left column show the list that holds a star chosen elsewhere: its own target's stars, on the
   * page that holds it. A star with no library target leaves the target list, with none marked.
   *
   * @param {string} starId The star.
   * @param {string} [cameFrom] The target the sender was showing, preferred when the star belongs to it.
   * @returns {void}
   */
  const followStar = useCallback((starId: string, cameFrom?: string) => {
    followedStarRef.current = starId;
    void readStarTargets(starId).then((targetIds) => {
      // Another star was chosen meanwhile.
      // With nothing known, the column stays as it is.
      if (followedStarRef.current !== starId || targetIds === undefined) return;
      const chosen = chooseTargetForStar(targetIds, scopedTargetRef.current, cameFrom);
      setLooseStarId(chosen ? '' : starId);
      if (chosen) setScopedTarget(chosen);
      setModeDrilledIn('target', chosen !== null);
    });
  }, [setModeDrilledIn]);

  /**
   * Selects a target from the target list (level 1): scopes the star list
   * to it, centers and selects it on the map, and slides the column to the
   * target's star list (level 2).
   *
   * @param {string} id - The target's id.
   * @returns {void}
   */
  const handleSelectScopedTarget = useCallback((id: string) => {
    setScopedTarget(id);
    // A pick made by moving through the list with the arrow keys stays on
    // level 1, so the list can still be browsed; a click (or Enter) opens the stars.
    if (isArrowKeyPick()) {
      handleSelectObject(id);
      return;
    }
    // The slide starts at once; centering the sky on the target waits until
    // it ends, so the two do not share the main thread and the slide stays smooth.
    openLevelTwo('target');
    runAfterSlide(() => handleSelectObject(id));
  }, [handleSelectObject, isArrowKeyPick, openLevelTwo, runAfterSlide]);


  /**
   * Selects a star from either secondary star list (a target's stars, or
   * a spectral class's stars). Both lists' items already carry their own
   * ra/dec, so the star is centered/selected directly via applyLocateStar
   * instead of handleSelectObject's lookup chain, which only searches
   * libraryTargets and the viewport-scoped targetList -- neither of which
   * is guaranteed to contain a star found this way.
   *
   * @param {string} id - The star's id, as `scopedStarList.items` uses it.
   * @returns {void}
   */
  const handleSelectScopedStar = useCallback((id: string) => {
    const item = scopedStarList.items.find((listItem) => listItem.value === id);
    if (!item || typeof item.ra !== 'number' || typeof item.dec !== 'number') return;
    applyLocateStar({
      id: item.value,
      ra: item.ra,
      dec: item.dec,
      name: item.label,
      // The card shows the same magnitude and spectral type as the list row.
      magnitude: item.magnitude,
      has_catalog_magnitude: item.has_catalog_magnitude,
      spectral_type: item.spectral_type,
      has_spectra: !!item.has_spectra,
      has_photometry: !!item.has_photometry,
      type: 'star',
    });
  }, [scopedStarList.items, applyLocateStar]);

  // Consumes a star handed off from Astronomy Manager's "Locate in
  // Planetarium" action. The request waits in the hand-off store, so the same
  // hand-off works whether this display is running, hidden, paused or is
  // switched to as part of the hand-off.
  // The hand-off carries only the id, name, position and data flags, so the
  // star's library record is read to give its card the same name, magnitude
  // and spectral type as a pick from the star list.
  // When the hand-off names the star's target (the Astronomy Manager sends the
  // target picked in its list), the column opens that target's star list
  // (level 2, By target) with the star picked in it.
  useHandoffConsumer<PlanetariumSource & { targetId?: string }>('Planetarium', 'locateStar', (handoff) => {
    if (!handoff) return;
    const { targetId: handoffTargetId, ...source } = handoff;
    // No chip may hide the star in its list.
    setStarFilters(NO_STAR_FILTERS);
    applyLocateStar(source);
    // The sender's target shows at once; the star's own record then settles which list holds it.
    const cameFrom = typeof handoffTargetId === 'string' && handoffTargetId !== '' ? handoffTargetId : undefined;
    if (cameFrom) {
      setScopedTarget(cameFrom);
      setModeDrilledIn('target', true);
    }
    followStar(source.id, cameFrom);
    void completeStarFromLibrary(source).then((complete) => {
      if (complete === source) return;
      setSelectedSource((current) => (current && current.id === source.id ? { ...current, ...complete } : current));
    });
  });

  /**
   * Handles source selection from the canvas.
   *
   * @param {PlanetariumSource | null} source - The selected source, or null to deselect.
   * @returns {void}
   */
  const handleSelectSource = useCallback((source: PlanetariumSource | null) => {
    setSelectedSource(source);
    if (source?.type === 'star') followStar(source.id);
    // A library target picked on the sky (its marker or its label) is picked in the Targets list
    // too, as a click on its row would: the row is highlighted and the column shows its stars.
    // Targets are drawn only in By target, so there is no other mode to switch from.
    if (source?.type === 'target' && libraryTargets.some((target) => target.id === source.id)) {
      setScopedTarget(source.id);
      openLevelTwo('target');
    }
    if (source) {
      setSelectedTargetId(source.id);
      setPendingTarget(source.id);
      if (source.type === 'alignment' && source.alignmentAttempt?.timestamp) {
        // source.alignmentAttempt.timestamp is in unix epoch seconds. Showing the
        // sky at that moment sets the shared planning time.
        setPlanningTime(new Date(source.alignmentAttempt.timestamp * 1000));
      }
    } else {
      setSelectedTargetId('');
      setPendingTarget('');
    }
  }, [libraryTargets, openLevelTwo, setSelectedTargetId, setPendingTarget, setPlanningTime, followStar]);

  /**
   * Throttled callback invoked by CelestialSkyMap when the viewport center moves.
   * Updates the queried star region only when the viewport has moved more than
   * 15% of the current FOV to prevent redundant network requests during panning.
   *
   * @param {number} ra - New center Right Ascension in degrees.
   * @param {number} dec - New center Declination in degrees.
   * @returns {void}
   */
  const lastQueryCenter = React.useRef<{ ra: number; dec: number } | null>(null);

  const handleCenterChange = useCallback((ra: number, dec: number) => {
    if (!lastQueryCenter.current) {
      lastQueryCenter.current = { ra, dec };
      setViewerCenter({ ra, dec });
      return;
    }
    const dra = ra - lastQueryCenter.current.ra;
    const ddec = dec - lastQueryCenter.current.dec;
    const dist = Math.sqrt(dra * dra + ddec * ddec);

    // If movement exceeds 15% of the current FOV, update queried region center
    if (dist > currentFOV * 0.15) {
      lastQueryCenter.current = { ra, dec };
      setViewerCenter({ ra, dec });
    }
  }, [currentFOV]);

  // The center of the framing grid: the picked object, else the chosen target.
  const framingCenter = useMemo(() => {
    if (selectedSource) return { ra: selectedSource.ra, dec: selectedSource.dec };
    if (selectedTarget) return { ra: selectedTarget.ra, dec: selectedTarget.dec };
    return null;
  }, [selectedSource, selectedTarget]);


  const alwaysShownTargetIds = useMemo(
    () => [scopedTarget, selectedTargetId ?? ''],
    [scopedTarget, selectedTargetId],
  );
  const { visibleStars, visibleTargets, stackPictures } = useSkyVisibleObjects({
    filteredStarSources: isStarFilterActive ? filteredStars.sources : null,
    stars,
    targets,
    libraryTargets,
    isShowFilterOn: targetFilter.isShowFilterOn || (starFilters.galaxies && galaxyKeys !== null),
    filteredEntries: skyFilteredEntries,
    isAboveHorizonOnly: targetFilter.isAboveHorizonOnly,
    horizonCheck,
    alwaysShownTargetIds,
    stackPictureLayer,
  });

  // A library target that is a detected galaxy is drawn as the galaxy's real ellipse, chip on or
  // off, and is still the target (same id, label and click). The other detected galaxies draw only
  // with the Galaxies chip on.
  const { detectedGalaxies, mapTargets } = useMemo(
    () => detectedGalaxyLayers(detectedObjects?.objects ?? [], libraryTargets, visibleTargets, starFilters.galaxies),
    [detectedObjects, libraryTargets, visibleTargets, starFilters.galaxies],
  );

  // What the card column shows. The session's alignment content shows only with a session
  // chosen in the toolbar: with "No Night Selected" the list of alignment points is empty.
  // A picked object that is the session's target gets one card with both; a clicked session
  // marker joins the matching sky object when there is one, else it is a card of its own.
  let cardSource: PlanetariumSource | null = null;
  let cardAlignment: { session: PlacedAlignment; attempt?: AlignmentAttempt } | null = null;
  let alignmentOnlySource: PlanetariumSource | null = null;
  if (selectedSource?.type === 'alignment') {
    const session = activeAlignmentTargets.find((point) => point.id === selectedSource.id) ?? null;
    if (session) {
      const object = (visibleTargets as unknown as PlanetariumSource[]).find(
        (candidate) => isSameTarget(candidate.name, session.target_name) || isSameTarget(candidate.id, session.target_name),
      );
      if (object) {
        cardSource = object;
        cardAlignment = { session, attempt: selectedSource.alignmentAttempt };
      } else {
        alignmentOnlySource = selectedSource;
      }
    }
  } else if (selectedSource) {
    cardSource = selectedSource;
    const session = findAlignmentForSource(activeAlignmentTargets, selectedSource);
    cardAlignment = session ? { session, attempt: firstOffsetOf(session) } : null;
  }

  const columnProps = useForwardedCallbacks<React.ComponentProps<typeof StarBrowserColumn>>({
    drill,
    targetBrowser,
    targetFilter,
    targetItems: shownTargetItems,
    targetEmptyMessage,
    filterPanel: targetFilter.countedFilterPanel,
    canFilterByHorizon: !!horizonCheck,
    collapsedStorageKey: 'astrometrics:planetarium:targetListCollapsed',
    highlightedIds: targetList.highlightedIds,
    scopedTarget: looseStarId !== '' && looseStarId === selectedSource?.id ? '' : scopedTarget,
    onSelectTarget: handleSelectScopedTarget,
    isStarFilterActive,
    filteredStarList: filteredStars,
    starList: starsInScopedTarget,
    starListPaging: starsInScopedTarget,
    selectedId: selectedTargetId,
    onSelectStar: handleSelectScopedStar,
  });
  const leftPanel = <SteadyStarBrowserColumn {...columnProps} />;

  const centerPanel = (
    <div className="planetarium-center">
    <StarFilterBar
      filters={starFilters}
      onChange={setStarFilters}
      counts={countsQuery.data}
      scopeLabel={countsScopeLabel}
      isLoading={countsQuery.isLoading}
    >
          <PlanetariumToolbar
            showStars={showStars}
            onToggleStars={setShowStars}
            showFOV={showFOVOutline}
            onToggleFOV={setShowFOVOutline}
            showEnvironment={showEnvironment}
            onToggleEnvironment={setShowEnvironment}
            showKeepOutZones={showKeepOutZones}
            onToggleKeepOutZones={hasKeepOuts ? setShowKeepOutZones : undefined}
            showGrid={showGrid}
            onToggleGrid={setShowGrid}
            showMyStars={showMyStars}
            onToggleMyStars={setShowMyStars}
            showConstellations={showConstellations}
            onToggleConstellations={setShowConstellations}
            showTelescope={showTelescope}
            onToggleTelescope={setShowTelescope}
            onFindTelescope={telescopeConnection
              ? () => { setShowTelescope(true); setTelescopeCenterRequestId(prev => prev + 1); }
              : undefined}
            showTrackingRisk={showTrackingRisk}
            onToggleTrackingRisk={setShowTrackingRisk}
            availableSessions={availableSessions}
            selectedSessionId={selectedSessionId}
            onSelectSession={setSelectedSessionId}
            currentFOV={currentFOV}
                showImages={stackPictureLayer.showImages}
            onToggleImages={stackPictureLayer.setShowImages}
            imagesOpacity={stackPictureLayer.opacity}
            onImagesOpacityChange={stackPictureLayer.setOpacity}
          />
    </StarFilterBar>
    <div className="planetarium-viewer-container">

      {/* Drawn once the site is known, or known to be missing, so the sky never jumps at start. */}
      {!isLocationLoading && (
        <CelestialSkyMap
          center={selectedSource ? { ra: selectedSource.ra, dec: selectedSource.dec } : (selectedTarget ? { ra: selectedTarget.ra, dec: selectedTarget.dec } : null)}
          sources={visibleStars}
          targets={mapTargets}
          detectedGalaxies={detectedGalaxies}
          location={location}
          showStars={showStars}
          showFOV={showFOVOutline}
          showEnvironment={showEnvironment}
          showKeepOutZones={showKeepOutZones}
          skylineMap={skylineMap}
          sunPlaces={sunPlaces}
          showGrid={showGrid}
          showMyStars={showMyStars}
          showConstellations={showConstellations}
          constellationLines={constellationLines}
          showTelescope={showTelescope}
          showTrackingRisk={showTrackingRisk}
          alignmentTargets={activeAlignmentTargets}
          trackingRisk={trackingRisk}
          polarAlignment={activePolarAlignment}
          selectedSessionId={selectedSessionId}
          simulationDate={isLiveTime ? undefined : currentDate}
          fov={currentFOV}
          onFOVChange={setCurrentFOV}
          onSelectSource={handleSelectSource}
          onRightClickSource={(src, pos) => {
            setContextSource(src);
            setContextPos(pos);
          }}
          selectedTargetId={selectedTargetId}
          slewRequestId={slewRequestId}
          trackOnSlew={trackOnSlew}
          telescopeCenterRequestId={telescopeCenterRequestId}
          onCenterChange={handleCenterChange}
          sensorFovWidthDeg={equipmentConfig?.fov_width_deg}
          sensorFovHeightDeg={equipmentConfig?.fov_height_deg}
          framingPanels={framingPanels}
          stackPictures={stackPictures}
          stackPicturesVersion={stackPictureLayer.loadedVersion}
        />
      )}

      <DeepCatalogPrompt status={deepCatalogStatus} />
      <StarSourcesStatus error={starsError} />

      <PlanetariumDateTimeModal
        isOpen={isTimeModalOpen}
        onClose={() => setIsTimeModalOpen(false)}
        currentDate={dialogDate}
        onDateChange={handleDateChange}
        onResetToNow={handleResetToNow}
      />

      {/*
        The selected object's card is in the top-right corner of the sky. The framing panel takes
        its place while it is open. The column scrolls when the window is too short.
      */}
      <div
        className="planetarium-side-stack"
        data-testid="planetarium-side-stack"
      >
        {cardSource && !isFramingOpen && (
          <PlanetariumInfoCard
            source={cardSource}
            observerLocation={location}
            onClose={() => handleSelectSource(null)}
            isLibraryTarget={libraryTargets.some((target) => target.id === cardSource.id)}
            onToggleFraming={() => setIsFramingOpen((open) => !open)}
            isFramingOpen={isFramingOpen}
            framingButtonRef={framingButtonRef}
            atTime={currentDate}
            visibilityPending={visibilityPendingId === cardSource.id}
            alignment={cardAlignment}
          />
        )}
        {alignmentOnlySource && !isFramingOpen && (
          <AlignmentPointCard
            source={alignmentOnlySource}
            observerLocation={location}
            onClose={() => handleSelectSource(null)}
          />
        )}
        <FramingPanel
          targetName={selectedSource?.name ?? selectedTarget?.common_name ?? selectedTarget?.id ?? null}
          libraryId={libraryTargets.find((target) => target.id === (selectedSource?.id ?? selectedTarget?.id))?.id}
          center={framingCenter}
          onFramingPanelsChange={setFramingPanels}
          isOpen={isFramingOpen}
          onClose={closeFraming}
        />
      </div>

      {contextSource && contextPos && (
        <PlanetariumContextMenu
          source={contextSource}
          x={contextPos.x}
          y={contextPos.y}
          observerLocation={location}
          telescopeConnected={!!telescopeConnection}
          onClose={() => {
            setContextSource(null);
            setContextPos(null);
          }}
        />
      )}
    </div>
    </div>
  );

  return (
    <GenericDisplayLayout
      className="planetarium-display"
      leftPanel={leftPanel}
      centerPanel={centerPanel}
    />
  );
};
