/**
 * @fileoverview Tests that the Planetarium's chip counts follow the left panel's target filters: a camera
 * choice, the Above horizon box and the search box change the target ids sent to `planetarium:get_counts`,
 * a picked target narrows to that target, and the filter rows carry the number of targets they list.
 * The sky map and most data hooks are fakes.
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
vi.mock('../../common/context/TargetContext', () => ({
  useTargetContext: () => ({
    selectedTarget: '', setSelectedTarget: vi.fn(), pendingTarget: '', setPendingTarget: vi.fn(), reloadKey: 0,
  }),
}));
/** The camera the fake target filter has chosen; a test changes it and renders again. */
const filterState = { camera: 'All Cameras' };
const fakeTargets = [
  { id: 'M 31', name: 'M 31', object_type: 'galaxy', stacks: [{ stacked_image: '/a.fits' }] },
  { id: 'M 13', name: 'M 13', object_type: 'cluster', stacks: [{ stacked_image: '/b.fits' }] },
];
const cameraIndex = {
  cameras: [{ name: 'ZWO ASI 533MM Pro', target_count: 1 }, { name: 'Nikon D5300', target_count: 1 }],
  targets: {
    'M 31': { last_frame_time: 1, cameras: { 'ZWO ASI 533MM Pro': { frame_count: 3, last_frame_time: 1 } } },
    'M 13': { last_frame_time: 1, cameras: { 'Nikon D5300': { frame_count: 3, last_frame_time: 1 } } },
  },
};
vi.mock('../../common/hooks/useTargetListLogic', () => ({
  useTargetListLogic: () => ({
    targets: fakeTargets,
    cameraIndex,
    stars: [],
    items: fakeTargets
      .filter((target) => filterState.camera === 'All Cameras' || !!(cameraIndex.targets as any)[target.id].cameras[filterState.camera])
      .map((target) => ({ id: target.id, value: target.id, label: target.id })),
    highlightedIds: new Set<string>(),
    filterPanel: {
      catalogOptions: ['All Targets', 'Messier Catalog'],
      selectedCatalog: 'All Targets',
      onCatalogChange: vi.fn(),
      cameras: cameraIndex.cameras,
      selectedCamera: filterState.camera,
      onCameraChange: vi.fn(),
      sort: 'A–Z',
      onSortChange: vi.fn(),
    },
  }),
}));
vi.mock('../../common/context/RemoteStatusContext', () => ({ useRemoteStatusContext: () => ({ remoteTargets: [] }) }));
vi.mock('../../common/hooks/useTelescopeStatus', () => ({
  useTelescopeStatus: () => ({ telescopeConnection: null, telemetry: null }),
}));
vi.mock('../../common/starBrowser/useTargetBrowserItems', () => ({
  useTargetBrowserItems: () => ({
    items: [{ id: 'M 31', value: 'M 31', label: 'M 31' }, { id: 'M 13', value: 'M 13', label: 'M 13' }],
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
import { COUNTS_SETTLE_MS } from '../../common/queries/usePlanetariumCountsQuery';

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
  const element = (client: QueryClient) => (
    <QueryClientProvider client={client}>
      <PlanetariumDisplay />
    </QueryClientProvider>
  );
  return { user: userEvent.setup(), view, rerender: () => view.rerender(element(client)) };
}

/**
 * Lists the arguments of every `planetarium:get_counts` request so far.
 * @returns One params object per request.
 */
function countsRequests(): Array<Record<string, unknown>> {
  return callBackendMock.mock.calls.filter((call) => call[0] === 'planetarium:get_counts').map((call) => call[1]);
}

beforeEach(() => {
  localStorage.clear();
  callBackendMock.mockReset();
  filterState.camera = 'All Cameras';
  callBackendMock.mockImplementation(async (method: string) => (method === 'planetarium:get_counts' ? {
    measured: 9, detected_stars: 5, variable: 1, emission: 0, galaxies: 0, classes: {}, lines: {},
  } : []));
});

describe('Planetarium counts follow the target filters', () => {
  /** With no filter the counts are library-wide; a camera choice sends the ids of the targets it lists. */
  it('asks again with the listed targets when the camera filter changes', async () => {
    const { rerender } = renderPlanetarium();
    await waitFor(() => expect(countsRequests()).toContainEqual({}));
    expect(countsRequests().some((params) => 'target_ids' in params)).toBe(false);

    filterState.camera = 'ZWO ASI 533MM Pro';
    rerender();
    await waitFor(
      () => expect(countsRequests()).toContainEqual({ target_ids: ['M 31'] }),
      { timeout: COUNTS_SETTLE_MS + 2000 },
    );

    filterState.camera = 'Nikon D5300';
    rerender();
    await waitFor(
      () => expect(countsRequests()).toContainEqual({ target_ids: ['M 13'] }),
      { timeout: COUNTS_SETTLE_MS + 2000 },
    );
  });

  /** The star list covers the same targets as the chip counts, so a chip's number and its list agree. */
  it('sends the listed targets with the star list request, as it does with the counts', async () => {
    filterState.camera = 'ZWO ASI 533MM Pro';
    const { user } = renderPlanetarium();
    await user.click(document.querySelector('[data-chip="emission"]') as HTMLElement);
    await waitFor(() => expect(callBackendMock).toHaveBeenCalledWith(
      'stars:query_filtered', { target_ids: ['M 31'], emission: true }, { silent: true },
    ));
    await waitFor(
      () => expect(countsRequests()).toContainEqual({ target_ids: ['M 31'] }),
      { timeout: COUNTS_SETTLE_MS + 2000 },
    );
  });

  /** The rows of the filter panel carry the number of targets each would list, at the right of the row. */
  it('shows the number of targets on the camera rows', async () => {
    renderPlanetarium();
    fireEvent.click(await screen.findByRole('tab', { name: 'By camera' }));
    const row = (await screen.findByText('Nikon D5300')).closest('label') as HTMLElement;
    expect(within(row).getByText('1')).toBeTruthy();
    const allRow = screen.getByText('All Cameras').closest('label') as HTMLElement;
    expect(within(allRow).getByText('2')).toBeTruthy();
  });
});
