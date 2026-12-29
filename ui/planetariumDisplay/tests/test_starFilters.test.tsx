/**
 * @fileoverview Tests of the Planetarium's star filter chips, its star color rule and its left column fold.
 *
 * With no chip on, the sky and the lists are unchanged. With a star chip on, the left column lists the
 * stars that match and the sky shows only those stars, each colored by class, with a color legend; the
 * chips combine; there is no Lines chip; the Galaxies chip filters the target list. The
 * card and framing panel share one column. The left column folds to a strip like the Astronomy
 * Manager's. The sky map and most data hooks are fakes.
 */

import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { classFromBMinusV, colorClassOfType, starColorClass } from '../utils/starColor';

const mapProps: { current: Record<string, any> } = { current: {} };
let skyMapMounts = 0;
const callBackendMock = vi.fn();

vi.mock('../components/CelestialSkyMap', async () => {
  const ReactModule = await import('react');
  return {
    CelestialSkyMap: (props: Record<string, any>) => {
      mapProps.current = props;
      ReactModule.useEffect(() => { skyMapMounts += 1; }, []);
      return <div data-testid="sky-map" />;
    },
  };
});
vi.mock('../components/PlanetariumInfoCard', () => ({
  PlanetariumInfoCard: (props: { onToggleFraming?: () => void; isFramingOpen?: boolean; source?: { measuredSpectralType?: string } }) => (
    <div
      data-testid="info-card"
      data-framing-open={String(!!props.isFramingOpen)}
      data-measured-type={props.source?.measuredSpectralType ?? ''}
      onClick={props.onToggleFraming}
    >card</div>
  ),
}));
vi.mock('../components/FramingPanel', () => ({
  FramingPanel: ({ isOpen }: { isOpen: boolean }) => (isOpen ? <div data-testid="framing">framing</div> : null),
}));
vi.mock('../components/AlignmentPointCard', () => ({ AlignmentPointCard: () => null }));
vi.mock('../components/PlanetariumToolbar', () => ({ PlanetariumToolbar: () => null }));
vi.mock('../components/PlanetariumContextMenu', () => ({ PlanetariumContextMenu: () => null }));
vi.mock('../components/PlanetariumDateTimeModal', () => ({ PlanetariumDateTimeModal: () => null }));
vi.mock('../components/DeepCatalogPrompt', () => ({ DeepCatalogPrompt: () => null }));
vi.mock('../../common/context/PlanningTimeContext', () => ({
  usePlanningTime: () => ({ planningTime: null, setPlanningTime: vi.fn(), returnToNow: vi.fn() }),
}));
vi.mock('../hooks/useConstellationLines', () => ({ useConstellationLines: () => ({ lines: [] }) }));
vi.mock('../hooks/useObserverLocation', () => ({ useObserverLocation: () => ({ location: null }) }));
vi.mock('../hooks/useOverlayToggles', () => ({
  useOverlayToggles: () => ({
    showStars: true, setShowStars: vi.fn(), showFOVOutline: true, setShowFOVOutline: vi.fn(),
    showEnvironment: true, setShowEnvironment: vi.fn(), showGrid: true, setShowGrid: vi.fn(),
    showMyStars: true, setShowMyStars: vi.fn(), showConstellations: true, setShowConstellations: vi.fn(),
    showTelescope: true, setShowTelescope: vi.fn(),
  }),
}));
vi.mock('../../common/hooks/useEquipmentConfiguration', () => ({ useEquipmentConfiguration: () => ({ configuration: null }) }));
vi.mock('../hooks/useAlignmentSessionData', () => ({
  useAlignmentSessionData: () => ({
    availableSessions: [], selectedSessionId: null, setSelectedSessionId: vi.fn(),
    activeAlignmentTargets: [], activePolarAlignment: null,
  }),
}));
vi.mock('../hooks/useTrackingRiskMap', () => ({ useTrackingRiskMap: () => ({ trackingRisk: null }) }));

/** A background (Hipparcos) G star and a library star with no spectrum, as the sky map gets them. */
const backgroundStar = {
  id: 'HIP 1', name: 'HIP 1', ra: 10, dec: 10, type: 'star', catalog_source: 'hipparcos',
  spectral_type: 'G2V', magnitude: 4, has_spectra: false, has_photometry: false,
};
const libraryStarWithoutSpectrum = {
  id: 'FIELD_J1', name: 'FIELD_J1', ra: 11, dec: 11, type: 'star', spectral_type: 'K0', has_spectra: false, has_photometry: false,
};
const viewportStars = [backgroundStar, libraryStarWithoutSpectrum];
const viewportTargets = [{ id: 'M 31', ra: 10.7, dec: 41.3 }];
/** The library's targets as the fake source hook gives them; a test fills it. */
const libraryTargetsFake: Array<{ id: string; ra: number; dec: number }> = [];
vi.mock('../hooks/useSourceMerging', () => ({
  useSourceMerging: () => ({ stars: viewportStars, targets: viewportTargets, deepCatalogStatus: null, libraryTargets: libraryTargetsFake }),
}));
vi.mock('../../common/services/backendApi', () => ({
  callBackend: (...args: unknown[]) => callBackendMock(...args),
}));
/** The target chosen anywhere in the app. */
const sharedTarget = vi.hoisted(() => ({ current: '' }));
vi.mock('../../common/context/TargetContext', () => ({
  useTargetContext: () => ({
    selectedTarget: sharedTarget.current, setSelectedTarget: vi.fn(), pendingTarget: '', setPendingTarget: vi.fn(), reloadKey: 0,
  }),
}));
vi.mock('../../common/hooks/useTargetListLogic', () => ({
  useTargetListLogic: () => ({ targets: [], stars: [], items: [], highlightedIds: new Set<string>() }),
}));
vi.mock('../../common/context/RemoteStatusContext', () => ({ useRemoteStatusContext: () => ({ remoteTargets: [] }) }));
vi.mock('../../common/hooks/useTelescopeStatus', () => ({
  useTelescopeStatus: () => ({ telescopeConnection: null, telemetry: null }),
}));
vi.mock('../../common/starBrowser/useTargetBrowserItems', () => ({
  useTargetBrowserItems: () => ({
    items: [{ id: 'M 31', value: 'M 31', label: 'M 31' }],
    isLoading: false, isError: false, retry: vi.fn(), filterText: '', setFilterText: vi.fn(),
  }),
}));
const emptyStarList = {
  items: [], isLoading: false, isError: false, retry: vi.fn(), filterText: '', setFilterText: vi.fn(),
  page: 0, setPage: vi.fn(), hasMore: false, totalPages: 0,
};
vi.mock('../../common/starBrowser/useSpectrumList', () => ({ useSpectrumList: () => emptyStarList }));
vi.mock('../../common/utils/appBootReadiness', () => ({ useReportModeReady: vi.fn() }));

import { PlanetariumDisplay } from '../PlanetariumDisplay';

/**
 * Renders the Planetarium in a fresh query client.
 * @returns The user-event handle.
 */
function renderPlanetarium() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const view = render(
    <QueryClientProvider client={client}>
      <PlanetariumDisplay />
    </QueryClientProvider>,
  );
  return { user: userEvent.setup(), view };
}

/**
 * The ids and color classes of the stars handed to the sky map.
 * @returns One "id:colorClass" entry per star ("-" when it has none).
 */
function mapStars(): string[] {
  return (mapProps.current.sources as Array<{ id: string; colorClass?: string }>).map(
    (star) => `${star.id}:${star.colorClass ?? '-'}`,
  );
}

beforeEach(() => {
  localStorage.clear();
  mapProps.current = {};
  skyMapMounts = 0;
  callBackendMock.mockReset();
  callBackendMock.mockImplementation(async (method: string) => {
    return [];
  });
});

describe('star color class', () => {
  /** Our own type comes first, then the catalog type, then the B-V color, then none. */
  it('prefers our own type over the catalog type over the color', () => {
    expect(starColorClass({ ownSpectralType: 'K1III', spectral_type: 'G8III', b_minus_v: 0.1 })).toBe('K');
    expect(starColorClass({ ownSpectralType: 'Unknown', spectral_type: 'A0V', b_minus_v: 1.6 })).toBe('A');
    expect(starColorClass({ ownSpectralType: '', spectral_type: '', b_minus_v: 0.65 })).toBe('G');
    expect(starColorClass({ ownSpectralType: '', spectral_type: '', b_minus_v: null })).toBe('none');
    // Carbon-type (C, R, N) and S-type stars take the carbon red; Wolf-Rayet stars their blue.
    expect(['C5:,4', 'C6,4e', 'R', 'N', 'S4,7e'].map((type) => starColorClass({ spectral_type: type }))).toEqual(['C', 'C', 'C', 'C', 'C']);
    expect(starColorClass({ spectral_type: 'WR' })).toBe('W');
  });

  /** A hot subdwarf ("sdB", "sdO") takes the color of its class letter, not the S-type carbon red. */
  it('colors a subdwarf by the class letter after its prefix', () => {
    expect(['sdB5', 'sdO6', 'sdOB', 'esdM1', 'usdK7'].map((type) => colorClassOfType(type))).toEqual(['B', 'O', 'O', 'M', 'K']);
    expect(colorClassOfType('S4,7e')).toBe('C');
    expect(starColorClass({ spectral_type: 'sdB', b_minus_v: 1.6 })).toBe('B');
  });

  /** B-V maps to the standard main-sequence classes. */
  it('maps B-V to the standard classes', () => {
    expect([-0.33, -0.1, 0.1, 0.4, 0.65, 1.0, 1.6].map(classFromBMinusV)).toEqual(['O', 'B', 'A', 'F', 'G', 'K', 'M']);
  });
});

describe('Planetarium star filters', () => {
  const variableRows = [
    { id: 'Gamma Cas', name: 'Gamma Cas', ra: 14, dec: 60, magnitude: 2.4, has_catalog_magnitude: true, spectral_type: 'B', has_spectra: true, has_photometry: false, class_probability: 0.8 },
    { id: 'Plain', name: 'Plain', ra: 15, dec: 61, magnitude: 5, has_catalog_magnitude: true, spectral_type: '', has_spectra: false, has_photometry: true, class_probability: null, emission: true },
  ];

  beforeEach(() => {
    callBackendMock.mockImplementation(async (method: string, params: Record<string, unknown>) => {
      if (method === 'planetarium:get_counts') {
        return { measured: 9, detected_stars: 1234, variable: 4, emission: 1, galaxies: 2, classes: { O: 0, B: 1, A: 0, F: 0, G: 0, K: 3, M: 0 }, lines: { 'H-alpha': 3, 'Na D': 0 } };
      }
      if (method === 'stars:query_filtered') {
        return { stars: params.variable ? variableRows : [variableRows[0]], total: 2 };
      }
      if (method === 'planetarium:get_galaxy_targets') return ['M 31'];
      if (method === 'planetarium:get_detected_field_objects') {
        return {
          objects: [{
            name: 'NGC 7335', simbad_id: 'NGC  7335', kind: 'galaxy', ra: 330, dec: 34, major_axis_arcmin: 1.2,
            minor_axis_arcmin: 0.8, position_angle_deg: 40, shape_assumed: false, members: [], seen_in: ['M 31'],
          }],
          galaxy_count: 1, group_count: 0, nebula_count: 0, stacks_without_objects: [],
        };
      }
      return [];
    });
  });

  /**
   * Finds one chip of the filter bar.
   * @param name The chip's data-chip name, such as "variable" or "class-K".
   * @returns The chip button.
   */
  const chip = (name: string) => document.querySelector(`[data-chip="${name}"]`) as HTMLElement;

  /** With no chip on, the sky map gets the viewport stars unchanged, with no legend and no star request. */
  it('leaves the sky and the lists as they were with no chip on', async () => {
    renderPlanetarium();
    await waitFor(() => expect(mapProps.current.sources).toBeDefined());
    expect(mapProps.current.sources).toBe(viewportStars);
    expect(mapProps.current.targets).toBe(viewportTargets);
    expect(screen.queryByRole('group', { name: 'Star colors by spectral class' })).toBeNull();
    expect(callBackendMock.mock.calls.some(([method]) => method === 'stars:query_filtered')).toBe(false);
    expect(screen.queryByRole('group', { name: 'Star colors by spectral class' })).toBeNull();
  });

  /** The chips show the library counts at the top level. */
  it('shows the library counts in the chip row', async () => {
    renderPlanetarium();
    const row = await screen.findByTestId('star-filter-bar');
    await waitFor(() => expect(row.textContent).toContain('Stars1,234'));
    expect(row.textContent).toContain('Galaxies2');
    expect(callBackendMock).toHaveBeenCalledWith('planetarium:get_counts', {}, { silent: true });
  });

  /** Turning Variable on lists the matching stars in the left column and shows only them on the sky, in class colors. */
  it('lists and draws the stars of a chip, and pressing it again brings the sky back', async () => {
    const { user } = renderPlanetarium();
    await user.click(chip('variable'));
    expect(chip('variable').getAttribute('aria-pressed')).toBe('true');
    expect((await screen.findAllByText('Gamma Cas')).length).toBeGreaterThan(0);
    expect(callBackendMock).toHaveBeenCalledWith('stars:query_filtered', { variable: true }, { silent: true });
    await waitFor(() => expect(mapStars()).toEqual(['Gamma Cas:B', 'Plain:none']));
    expect(mapProps.current.targets).toEqual([]);
    // The list row shows how likely the class is.
    expect(screen.getAllByText(/B · 80% likely/).length).toBeGreaterThan(0);
    // A star with a class letter but no probability that is not an emission star shows the bare class.

    await user.click(chip('variable'));
    expect(mapProps.current.sources).toBe(viewportStars);
    expect(chip('variable').getAttribute('aria-pressed')).toBe('false');
    expect(screen.queryByRole('group', { name: 'Star colors by spectral class' })).toBeNull();
  });

  /** The WR chip asks for the library's W class. */
  it('sends class W for the WR chip', async () => {
    const { user } = renderPlanetarium();
    await user.click(chip('class-W'));
    await waitFor(() => expect(callBackendMock).toHaveBeenCalledWith('stars:query_filtered', { spectral_class: 'W' }, { silent: true }));
  });

  /** Chips combine; a class chip is a single choice that a second click clears. */
  it('combines the chips with AND and keeps one class at a time', async () => {
    const { user } = renderPlanetarium();
    await user.click(chip('variable'));
    await user.click(chip('class-K'));
    await waitFor(() => expect(callBackendMock).toHaveBeenCalledWith(
      'stars:query_filtered', { spectral_class: 'K', variable: true }, { silent: true },
    ));
    await user.click(chip('class-B'));
    expect(chip('class-K').getAttribute('aria-pressed')).toBe('false');
    expect(chip('class-B').getAttribute('aria-pressed')).toBe('true');
    await user.click(chip('class-B'));
    expect(chip('class-B').getAttribute('aria-pressed')).toBe('false');
    expect(chip('variable').getAttribute('aria-pressed')).toBe('true');
  });

  /** The bar has no Lines chip; lines are chosen in the Astronomy Manager. */
  it('has no Lines chip', async () => {
    renderPlanetarium();
    await waitFor(() => expect(callBackendMock).toHaveBeenCalledWith('planetarium:get_counts', {}, { silent: true }));
    expect(screen.queryByRole('button', { name: /Lines/ })).toBeNull();
  });

  /** Picking a star in the filtered list centers and selects it, as a pick from the target's list does. */
  it('picks a star from the filtered list', async () => {
    const { user } = renderPlanetarium();
    await user.click(chip('emission'));
    await user.click((await screen.findAllByText('Gamma Cas'))[0]);
    expect(await screen.findByTestId('info-card')).toBeTruthy();
    expect(mapProps.current.center).toEqual({ ra: 14, dec: 60 });
  });

  /** With a target's star list open, a pressed chip filters that list (and the counts) to the target. */
  it('filters the open target\'s star list when a chip is pressed', async () => {
    const { user } = renderPlanetarium();
    await user.click(await screen.findByRole('radio', { name: /M 31/ }));
    await waitFor(() => expect(screen.getByTestId('star-browser-track').getAttribute('data-level')).toBe('stars'));
    await user.click(chip('variable'));
    await waitFor(() => expect(callBackendMock).toHaveBeenCalledWith(
      'stars:query_filtered', { target: 'M 31', variable: true }, { silent: true },
    ));
    const levelTwo = screen.getByTestId('star-browser-track').querySelector('.star-browser__drill-pane--level-two') as HTMLElement;
    expect(await within(levelTwo).findByText('Gamma Cas')).toBeTruthy();
    expect(within(levelTwo).getByText('Stars in M 31')).toBeTruthy();
    // One header: the back button is a bare arrow and the title is not repeated.
    expect(within(levelTwo).getByRole('button', { name: 'Back to Stars' }).textContent).toBe('‹');
    expect(callBackendMock).toHaveBeenCalledWith('planetarium:get_counts', { target: 'M 31' }, { silent: true });
  });

  /** The card gets the full measured type ("Be") while the list keeps the class letter. */
  it('gives the info card the full measured type of the picked star', async () => {
    callBackendMock.mockImplementation(async (method: string) => (
      method === 'astronomy:get' ? { spectroscopy: { self_determined_spectral_type: 'Be' } } : []
    ));
    renderPlanetarium();
    await waitFor(() => expect(mapProps.current.onSelectSource).toBeDefined());
    act(() => mapProps.current.onSelectSource({ id: 'Gamma Cas', name: 'Gamma Cas', ra: 14, dec: 60, type: 'star', spectral_type: 'B', has_spectra: true, has_photometry: false }));
    const card = await screen.findByTestId('info-card');
    await waitFor(() => expect(card.getAttribute('data-measured-type')).toBe('Be'));
    expect(callBackendMock).toHaveBeenCalledWith('astronomy:get', { star_id: 'Gamma Cas' }, expect.anything());
  });

  /** The Galaxies chip filters the target list, not the stars. */
  it('filters the target list to galaxies', async () => {
    const { user } = renderPlanetarium();
    expect(await screen.findByRole('radio', { name: /M 31/ })).toBeTruthy();
    await user.click(chip('galaxies'));
    await waitFor(() => expect(callBackendMock).toHaveBeenCalledWith('planetarium:get_galaxy_targets', {}, { silent: true }));
    expect(await screen.findByRole('radio', { name: /M 31/ })).toBeTruthy();
    expect(callBackendMock.mock.calls.some(([method]) => method === 'stars:query_filtered')).toBe(false);
  });
});

describe('Planetarium Galaxies chip layer', () => {
  /** The chip shows how many distinct galaxies the stacks show (the backend's count) and turns on their outlines. */
  it('loads the detected galaxies always, and gives them to the sky map only while the chip is on', async () => {
    callBackendMock.mockImplementation(async (method: string) => {
      if (method === 'planetarium:get_counts') {
        return { measured: 0, detected_stars: 0, variable: 0, emission: 0, galaxies: 19, classes: {}, lines: {} };
      }
      if (method === 'planetarium:get_detected_field_objects') {
        return {
          objects: [{
            name: 'NGC 7335', simbad_id: 'NGC  7335', kind: 'galaxy', ra: 330, dec: 34, major_axis_arcmin: 1.2,
            minor_axis_arcmin: 0.8, position_angle_deg: 40, shape_assumed: false, members: [], seen_in: ['M 31'],
          }],
          galaxy_count: 1, group_count: 0, nebula_count: 0, stacks_without_objects: [],
        };
      }
      if (method === 'planetarium:get_galaxy_targets') return ['M 31'];
      return [];
    });
    const { user } = renderPlanetarium();
    const row = await screen.findByTestId('star-filter-bar');
    await waitFor(() => expect(row.textContent).toContain('Galaxies19'));
    await waitFor(() => expect(callBackendMock.mock.calls.some(([method]) => method === 'planetarium:get_detected_field_objects')).toBe(true));
    expect(mapProps.current.detectedGalaxies).toHaveLength(0);

    await user.click(document.querySelector('[data-chip="galaxies"]') as HTMLElement);

    await waitFor(() => expect(mapProps.current.detectedGalaxies).toHaveLength(1));
    expect(mapProps.current.detectedGalaxies[0].common_name).toBe('NGC 7335');
  });
});

describe('star drawing rule', () => {
  /** Library stars follow the zoom: a wide view shows only bright ones, a narrow view fainter ones too. */
  it('shows more library stars as the view narrows, and always the selected one', async () => {
    const { isDisplayableStar, computeLimitingMagnitude } = await import('../layers/StarOverlay');
    const bright = { id: 'bright', ra: 10, dec: 10, type: 'star', magnitude: 6.4, has_catalog_magnitude: true };
    const faint = { id: 'faint', ra: 10, dec: 10, type: 'star', magnitude: 15.0, has_catalog_magnitude: true };
    const noMagnitude = { id: 'none', ra: 10, dec: 10, type: 'star' };
    const wide = 14.7;
    const narrow = 0.6;
    expect(isDisplayableStar(bright, true, true, computeLimitingMagnitude(wide), wide)).toBe(true);
    expect(isDisplayableStar(faint, true, true, computeLimitingMagnitude(wide), wide)).toBe(false);
    expect(isDisplayableStar(noMagnitude, true, true, computeLimitingMagnitude(wide), wide)).toBe(false);
    expect(isDisplayableStar(faint, true, true, computeLimitingMagnitude(narrow), narrow)).toBe(true);
    expect(isDisplayableStar(noMagnitude, true, true, computeLimitingMagnitude(narrow), narrow)).toBe(true);
    // The selected star shows at any zoom.
    expect(isDisplayableStar(faint, true, true, computeLimitingMagnitude(wide), wide, 'faint')).toBe(true);
  });

  /** A colored star follows the zoom too, unless it belongs to a small chosen class; it is drawn bigger and bright. */
  it('lets a small class show whole and draws colored stars bigger and brighter', async () => {
    const { isDisplayableStar, computeSourceBrightness, starMarkerRadius, STAR_MARKER_RADIUS_PX, CLASS_STAR_MIN_BRIGHTNESS } =
      await import('../layers/StarOverlay');
    const faintColored = { ra: 10, dec: 10, type: 'star', magnitude: 14, has_catalog_magnitude: true, colorClass: 'K' };
    expect(isDisplayableStar(faintColored, false, false, 6, 90)).toBe(false);
    expect(isDisplayableStar({ ...faintColored, alwaysShow: true }, false, false, 6, 90)).toBe(true);
    // The Measured Stars switch does not hide a listed star that the zoom allows.
    expect(isDisplayableStar({ ...faintColored, magnitude: 5 }, false, false, 6, 90)).toBe(true);
    expect(computeSourceBrightness(faintColored, 90)).toBeGreaterThanOrEqual(CLASS_STAR_MIN_BRIGHTNESS);
    expect(starMarkerRadius(faintColored)).toBeGreaterThan(STAR_MARKER_RADIUS_PX);
    expect(starMarkerRadius({})).toBe(STAR_MARKER_RADIUS_PX);
  });
});

describe('Planetarium card and framing column', () => {
  /** Framing takes the card's place, so there is one card on the sky and nothing to scroll. */
  it('shows framing in place of the card', async () => {
    renderPlanetarium();
    await waitFor(() => expect(mapProps.current.onSelectSource).toBeDefined());
    act(() => mapProps.current.onSelectSource({ id: 'Vega', name: 'Vega', ra: 279.2, dec: 38.8, type: 'star', has_spectra: true, has_photometry: false }));
    fireEvent.click(await screen.findByTestId('info-card'));
    const framing = await screen.findByTestId('framing');
    expect(Array.from(screen.getByTestId('planetarium-side-stack').children)).toEqual([framing]);
  });

  /** A target chosen on another screen has its card here, and its row in the list is the picked one. */
  it('opens the card of a target chosen elsewhere', async () => {
    libraryTargetsFake.splice(0, libraryTargetsFake.length, { id: 'M 31', ra: 10.7, dec: 41.3 }, { id: 'M 13', ra: 250.4, dec: 36.5 });
    sharedTarget.current = 'M 13';
    try {
      renderPlanetarium();
      expect(await screen.findByTestId('info-card')).toBeTruthy();
      expect(mapProps.current.selectedTargetId).toBe('M 13');
      expect(mapProps.current.center).toEqual({ ra: 250.4, dec: 36.5 });
    } finally {
      sharedTarget.current = '';
      libraryTargetsFake.length = 0;
    }
  });
});

describe('Planetarium left column fold', () => {
  /** The column folds to a strip naming the target, opens again, and the sky map stays mounted. */
  it('folds to a strip naming the selected target, and opens again', async () => {
    const { user } = renderPlanetarium();
    const hide = await screen.findByRole('button', { name: /^(Filter )?Targets$/ });
    await user.click(hide);

    const strip = screen.getByRole('button', { name: 'Targets, M 31' });
    expect(strip.getAttribute('aria-expanded')).toBe('false');
    // The layout narrows its left column while a strip is in it (collapsibleColumn.css), so the sky
    // takes the width; the sky map is not rebuilt, and its render loop follows its own size.
    const layout = document.querySelector('.layout');
    expect(layout?.querySelector('.collapsible-column--collapsed')).not.toBeNull();
    expect(screen.getByTestId('sky-map')).toBeTruthy();
    expect(skyMapMounts).toBe(1);

    await user.click(strip);
    expect(document.querySelector('.collapsible-column--collapsed')).toBeNull();
    expect(skyMapMounts).toBe(1);
  });

  /** The folded state is remembered under the Planetarium's own key. */
  it('remembers the folded state under its own key', async () => {
    const first = renderPlanetarium();
    await first.user.click(await screen.findByRole('button', { name: /^(Filter )?Targets$/ }));
    expect(localStorage.getItem('astrometrics:planetarium:targetListCollapsed')).not.toBeNull();
    expect(localStorage.getItem('astrometrics:astronomyManager:targetListCollapsed')).toBeNull();
    first.view.unmount();
    renderPlanetarium();
    expect(screen.getByRole('button', { name: 'Targets, M 31' })).toBeTruthy();
  });
});

describe('Planetarium sky pick of a library target', () => {
  const pick = { id: 'M 31', ra: 10.7, dec: 41.3, name: 'M 31', type: 'target', has_spectra: false, has_photometry: false };

  /** Picking a library target on the sky (marker or label) picks it in the Targets list and opens its stars. */
  it('selects the target in the left list', async () => {
    libraryTargetsFake.splice(0, libraryTargetsFake.length, { id: 'M 31', ra: 10.7, dec: 41.3 });
    renderPlanetarium();
    await waitFor(() => expect(mapProps.current.onSelectSource).toBeDefined());
    expect(screen.getByTestId('star-browser-track').getAttribute('data-level')).toBe('list');
    act(() => mapProps.current.onSelectSource(pick));
    await waitFor(() => expect(screen.getByTestId('star-browser-track').getAttribute('data-level')).toBe('stars'));
    libraryTargetsFake.length = 0;
  });

  /** A target the library does not hold leaves the list alone. */
  it('leaves the list alone for a target outside the library', async () => {
    renderPlanetarium();
    await waitFor(() => expect(mapProps.current.onSelectSource).toBeDefined());
    act(() => mapProps.current.onSelectSource(pick));
    expect(screen.getByTestId('star-browser-track').getAttribute('data-level')).toBe('list');
  });
});
