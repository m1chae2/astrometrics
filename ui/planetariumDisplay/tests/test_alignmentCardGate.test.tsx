/**
 * @fileoverview Tests that the Planetarium shows a session's alignment content only when a session is
 * chosen in the toolbar: with No Session Selected, a picked object shows just its own info, even when
 * the target has alignment data; with a session chosen, the same card gains the alignment section.
 * A clicked session marker opens the one card of the matching object, or a card of its own.
 * The sky map, the cards and the data hooks are fakes.
 */

import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen } from '@testing-library/react';

const mapProps: { current: Record<string, any> } = { current: {} };
const callBackendMock = vi.fn();
const targetListLogic: { current: Record<string, any> } = { current: {} };
const sessionState: { selected: string | null } = { selected: null };
const otherSession = { id: 'sess-x', targetName: 'Unknown', meanRaDeg: 100, meanDecDeg: 5, frameCount: 2, attempts: [] };
const m31Session = { id: 'sess-m31', targetName: 'M 31', meanRaDeg: 10.7, meanDecDeg: 41.3, frameCount: 5, attempts: [] };

vi.mock('../../common/queries/usePlanetariumCountsQuery', () => ({
  usePlanetariumCountsQuery: () => ({ data: undefined, isLoading: false }),
}));
vi.mock('../../common/queries/useGalaxyTargetsQuery', () => ({ useGalaxyTargetsQuery: () => ({ data: undefined }) }));
vi.mock('../../common/queries/useFilteredStarsQuery', () => ({
  useFilteredStarsQuery: () => ({ data: undefined, isLoading: false, isError: false, refetch: vi.fn() }),
}));
vi.mock('../components/CelestialSkyMap', () => ({
  CelestialSkyMap: (props: Record<string, any>) => {
    mapProps.current = props;
    return <div data-testid="sky-map" />;
  },
}));
vi.mock('../components/PlanetariumInfoCard', () => ({
  PlanetariumInfoCard: (props: { source: { name: string }; alignment?: { session: { id: string } } | null }) => (
    <div data-testid="info-card" data-alignment={props.alignment?.session.id ?? ''}>{props.source.name}</div>
  ),
}));
vi.mock('../components/FramingPanel', () => ({
  FramingPanel: ({ isOpen }: { isOpen: boolean }) => (isOpen ? <div data-testid="framing">framing</div> : null),
}));
vi.mock('../components/AlignmentPointCard', () => ({
  AlignmentPointCard: ({ source }: { source: { name: string } }) => <div data-testid="alignment-card">{source.name}</div>,
}));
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
    availableSessions: [], selectedSessionId: sessionState.selected, setSelectedSessionId: vi.fn(),
    // The real hook gives no alignment points with No Session Selected.
    activeAlignmentTargets: sessionState.selected ? [m31Session, otherSession] : [], activePolarAlignment: null,
  }),
}));
vi.mock('../hooks/useTrackingRiskMap', () => ({ useTrackingRiskMap: () => ({ trackingRisk: null }) }));

vi.mock('../hooks/useSourceMerging', () => ({
  useSourceMerging: () => ({
    stars: [], deepCatalogStatus: null,
    targets: [
      { id: 'M 31', name: 'M 31', ra: 10.7, dec: 41.3 }, { id: 'M 81', name: 'M 81', ra: 148.9, dec: 69.1 },
    ],
    libraryTargets: [{ id: 'M 31', ra: 10.7, dec: 41.3 }, { id: 'M 81', ra: 148.9, dec: 69.1 }],
  }),
}));
vi.mock('../../common/services/backendApi', () => ({
  callBackend: (...args: unknown[]) => callBackendMock(...args),
}));
vi.mock('../../common/context/TargetContext', () => ({
  useTargetContext: () => ({
    selectedTarget: '', setSelectedTarget: vi.fn(), pendingTarget: '', setPendingTarget: vi.fn(), reloadKey: 0,
  }),
}));
vi.mock('../../common/hooks/useTargetListLogic', () => ({
  useTargetListLogic: () => targetListLogic.current,
}));
vi.mock('../../common/context/RemoteStatusContext', () => ({ useRemoteStatusContext: () => ({ remoteTargets: [] }) }));
vi.mock('../../common/hooks/useTelescopeStatus', () => ({
  useTelescopeStatus: () => ({ telescopeConnection: null, telemetry: null }),
}));
vi.mock('../../astronomyManager/hooks/useTargetBrowserItems', () => ({
  useTargetBrowserItems: () => ({
    items: [
      { id: 'M 31', value: 'M 31', label: 'M 31', subtitle: '3 stars' },
      { id: 'M 81', value: 'M 81', label: 'M 81', subtitle: '5 stars' },
    ],
    isLoading: false, isError: false, retry: vi.fn(), filterText: '', setFilterText: vi.fn(),
  }),
}));
const starList = {
  items: [{ id: 'Albireo', value: 'Albireo', label: 'Albireo', ra: 292.68, dec: 27.96 }],
  isLoading: false, isError: false, retry: vi.fn(), filterText: '', setFilterText: vi.fn(),
  page: 1, setPage: vi.fn(), hasMore: false, totalPages: 1,
};
vi.mock('../../astronomyManager/hooks/useSpectrumList', () => ({ useSpectrumList: () => starList }));
vi.mock('../../common/utils/appBootReadiness', () => ({ useReportModeReady: vi.fn() }));
vi.mock('../hooks/useStackPictures', () => ({
  useStackPictures: () => ({
    showImages: false, setShowImages: vi.fn(), opacity: 0.8, setOpacity: vi.fn(),
    pictures: [
      { targetId: 'M 31', picturePath: '/m31.png', width: 1, height: 1, gridSize: 2, grid: [] },
      { targetId: 'M 81', picturePath: '/m81.png', width: 1, height: 1, gridSize: 2, grid: [] },
    ],
    getDrawable: () => null, loadedVersion: 0,
  }),
}));


import { PlanetariumDisplay } from '../PlanetariumDisplay';

/** Renders the Planetarium in a fresh query client. */
function renderPlanetarium() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <PlanetariumDisplay />
    </QueryClientProvider>,
  );
}

/** Picks an object on the fake sky. */
function pick(source: Record<string, unknown>) {
  act(() => mapProps.current.onSelectSource(source));
}

const picked = { id: 'M 31', name: 'M 31', ra: 10.7, dec: 41.3, type: 'target', hasSpectra: false, hasPhotometry: false };

describe('Planetarium alignment content follows the Session dropdown', () => {
  beforeEach(() => {
    sessionState.selected = null;
    callBackendMock.mockReset();
    callBackendMock.mockResolvedValue(null);
  });

  /** No session chosen: only the object info, never alignment data. */
  it('shows no alignment section with No Session Selected', () => {
    renderPlanetarium();
    pick(picked);
    expect(screen.getByTestId('info-card').getAttribute('data-alignment')).toBe('');
    expect(screen.queryByTestId('alignment-card')).toBeNull();
  });

  /** A session chosen: the same target's card gets the alignment section. */
  it('shows the alignment section for the target of the chosen session', () => {
    sessionState.selected = '2026-09-24';
    renderPlanetarium();
    pick({ ...picked, id: 'M31', name: 'M31' });
    expect(screen.getByTestId('info-card').getAttribute('data-alignment')).toBe('sess-m31');
    expect(screen.queryByTestId('alignment-card')).toBeNull();
  });

  /** A session chosen, but another object picked: no alignment section. */
  it('shows no alignment section for a different object', () => {
    sessionState.selected = '2026-09-24';
    renderPlanetarium();
    pick({ ...picked, id: 'M 81', name: 'M 81' });
    expect(screen.getByTestId('info-card').getAttribute('data-alignment')).toBe('');
  });

  /** A session marker with no matching sky object opens an alignment-only card. */
  it('opens an alignment-only card for a marker without a matching object', () => {
    sessionState.selected = '2026-09-24';
    renderPlanetarium();
    pick({ ...picked, id: 'sess-x', name: 'Sync: Unknown', type: 'alignment', alignmentSession: otherSession });
    expect(screen.getByTestId('alignment-card')).toBeTruthy();
    expect(screen.queryByTestId('info-card')).toBeNull();
  });

  /** A session marker whose target is a sky object opens the one combined card. */
  it('joins a clicked session marker to the matching object card', () => {
    sessionState.selected = '2026-09-24';
    renderPlanetarium();
    pick({ ...picked, id: 'sess-m31', name: 'Sync: M 31', type: 'alignment', alignmentSession: m31Session });
    expect(screen.getByTestId('info-card').getAttribute('data-alignment')).toBe('sess-m31');
    expect(screen.queryByTestId('alignment-card')).toBeNull();
  });
});
