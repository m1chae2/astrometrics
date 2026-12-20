/**
 * @fileoverview Test that a target list entry with text coordinates (as the library
 * stores them) is centered at the right degrees. M 27 once landed at 19, 22 degrees. The sky map and the data hooks are replaced by fakes.
 */

import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { act, render, screen, waitFor } from '@testing-library/react';

const mapProps: { current: Record<string, any> } = { current: {} };
const setSelectedTarget = vi.fn();
const setPendingTarget = vi.fn();

vi.mock('../components/CelestialSkyMap', () => ({
  CelestialSkyMap: (props: Record<string, any>) => {
    mapProps.current = props;
    return <div data-testid="sky-map" />;
  },
}));
vi.mock('../components/FramingPanel', () => ({ FramingPanel: () => null }));
vi.mock('../components/PlanetariumInfoCard', () => ({ PlanetariumInfoCard: () => null }));
vi.mock('../components/AlignmentPointCard', () => ({ AlignmentPointCard: () => null }));
vi.mock('../components/PlanetariumToolbar', () => ({ PlanetariumToolbar: () => null }));
vi.mock('../components/PlanetariumContextMenu', () => ({ PlanetariumContextMenu: () => null }));
vi.mock('../components/PlanetariumDateTimeModal', () => ({ PlanetariumDateTimeModal: () => null }));
vi.mock('../components/DeepCatalogPrompt', () => ({ DeepCatalogPrompt: () => null }));
vi.mock('../../common/radioList/RadioListManager', () => ({ RadioListManager: () => null }));
vi.mock('../../common/components/GenericDisplayLayout', () => ({
  GenericDisplayLayout: ({ leftPanel, centerPanel }: any) => <div>{leftPanel}{centerPanel}</div>,
}));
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
vi.mock('../hooks/useStackPictures', () => ({
  useStackPictures: () => ({
    showImages: false, setShowImages: vi.fn(), opacity: 0.8, setOpacity: vi.fn(),
    pictures: [], getDrawable: () => null, loadedVersion: 0,
  }),
}));
vi.mock('../../common/queries/usePlanetariumCountsQuery', () => ({
  usePlanetariumCountsQuery: () => ({ data: undefined, isLoading: false, isError: false }),
}));
vi.mock('../hooks/useFilteredStars', () => ({
  useFilteredStars: () => ({
    isActive: false, items: [], filterText: '', setFilterText: vi.fn(), sources: [], isLoading: false, isError: false, retry: vi.fn(),
  }),
}));
vi.mock('../../common/queries/useGalaxyTargetsQuery', () => ({ useGalaxyTargetsQuery: () => ({ data: undefined }) }));
vi.mock('../../common/queries/useDetectedFieldObjectsQuery', () => ({ useDetectedFieldObjectsQuery: () => ({ data: undefined }) }));
vi.mock('../hooks/useTrackingRiskMap', () => ({ useTrackingRiskMap: () => ({ trackingRisk: null }) }));
vi.mock('../hooks/useSourceMerging', () => ({
  useSourceMerging: () => ({
    stars: [], targets: [], deepCatalogStatus: null,
    libraryTargets: [],
  }),
}));
vi.mock('../../common/services/backendApi', () => ({ callBackend: vi.fn().mockResolvedValue([]) }));
vi.mock('../../common/context/TargetContext', () => ({
  useTargetContext: () => ({
    selectedTarget: '', setSelectedTarget: setSelectedTarget, pendingTarget: '',
    setPendingTarget: setPendingTarget, reloadKey: 0,
  }),
}));
vi.mock('../../common/hooks/useTargetListLogic', () => ({
  useTargetListLogic: () => ({ targets: [{ id: 'M 27', ra: '19 59 36.36', dec: '22 43 16.31' }], stars: [], highlightedIds: [] }),
}));
vi.mock('../../common/context/RemoteStatusContext', () => ({ useRemoteStatusContext: () => ({ remoteTargets: [] }) }));
vi.mock('../../common/hooks/useTelescopeStatus', () => ({
  useTelescopeStatus: () => ({ telescopeConnection: null, telemetry: null }),
}));
vi.mock('../../astronomyManager/hooks/useTargetBrowserItems', () => ({
  useTargetBrowserItems: () => ({ items: [], isLoading: false, filterText: '', setFilterText: vi.fn() }),
}));
const emptyStarList = { items: [], isLoading: false, filterText: '', setFilterText: vi.fn(), page: 0, setPage: vi.fn(), hasMore: false, totalPages: 0 };
vi.mock('../../astronomyManager/hooks/useSpectrumList', () => ({ useSpectrumList: () => emptyStarList }));
vi.mock('../../common/utils/appBootReadiness', () => ({ useReportModeReady: vi.fn() }));

import { PlanetariumDisplay } from '../PlanetariumDisplay';
import { peekHandoffs, postHandoff } from '../../common/utils/displayHandoffStore';

/**
 * Posts the hand-off a "Show on sky" action makes.
 * @param detail The payload.
 */
function sendShowOnSky(detail: unknown): void {
  postHandoff('Planetarium', 'showOnSky', detail);
}

describe('Planetarium target list coordinates', () => {
  /** A target the list gives as sexagesimal text is centered in degrees (RA from hours, Dec as is). */
  it('centers on a list target whose position is sexagesimal text', async () => {
    sendShowOnSky({ targetId: 'M 27' });
    render(<PlanetariumDisplay />);
    await waitFor(() => expect(mapProps.current.center).not.toBeNull());
    expect(mapProps.current.center.ra).toBeCloseTo(299.9015, 3);
    expect(mapProps.current.center.dec).toBeCloseTo(22.7212, 3);
  });
});
