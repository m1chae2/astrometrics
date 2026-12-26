/**
 * @fileoverview Tests of the target picker on the Mount tab of the Observatory Manager: it lists the
 * library's targets, is searched by typing, and sets the app's shared target, which Slew to Target and
 * Start Alignment both use. The buttons are off while no target is picked.
 */

import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import userEvent from '@testing-library/user-event';
import { waitFor, render, screen, within } from '@testing-library/react';

const { slewCoordinatesMock, slewToTargetMock, startAlignmentMock, fetchTargetObjectMock, targetState } = vi.hoisted(() => ({
    slewCoordinatesMock: vi.fn(async (_ra: number, _dec: number) => true),
    slewToTargetMock: vi.fn(async (_id: string) => true),
    startAlignmentMock: vi.fn(async (_ra: string, _dec: string) => true),
    fetchTargetObjectMock: vi.fn(async (_id: string) => ({ ra: '16h 41m 42s', dec: '+36d 27m 36s' })),
    targetState: {
        selected: 'Alnath' as string | undefined, pending: 'Alnath' as string | undefined,
        sharedSelected: undefined as string | undefined, sharedPending: undefined as string | undefined,
        // Where the targets are and where the observatory is; with neither, every target is offered.
        star: null as { id: string; name: string; ra: number; dec: number } | null,
        positions: [] as { id: string; ra: number; dec: number }[],
        site: null as { latitude: number; longitude: number; elevation: number } | null,
    },
}));

vi.mock('../../common/services/backendApi', () => ({
    callBackend: async (method: string) => {
        if (method === 'performance:query') return [];
        if (method === 'planetarium:get_targets') return targetState.positions;
        if (method === 'astronomy:get') return targetState.star;
        if (method === 'planetarium:get_observer_location') return targetState.site;
        if (method === 'calibration:query') return { detail: 'counts', darks: [], biases: [], flats: [], camera_totals: [] };
        if (method === 'observatory:get_active_telescope') return { id: 't1', name: 'Scope', focal_length_mm: 500 };
        if (method === 'observatory:safety_status') return { delegation_policy: { id: 'p', capability_delegations: [] } };
        throw new Error(`unexpected ${method}`);
    },
}));
vi.mock('../../common/components/IngestFramesModal', () => ({ IngestFramesModal: () => null }));
vi.mock('../../common/hooks/useIngestionManager', () => ({ useIngestionManager: () => ({ isActive: false }) }));
vi.mock('../panels/GuidingStatusPanel', () => ({
    GuidingTrendsPlot: () => <div>trends</div>,
    GuidingTargetPlot: () => <div>target</div>,
}));
vi.mock('../../common/services/telescope/motionService', () => ({
    slewToTarget: slewToTargetMock,
    slewTelescope: slewCoordinatesMock,
    parkTelescope: vi.fn(), unparkTelescope: vi.fn(), abortTelescopeMotion: vi.fn(),
    setTelescopeTracking: vi.fn(), moveTelescope: vi.fn(), setTelescopeSlewRate: vi.fn(),
}));
vi.mock('../../common/services/alignmentApi', () => ({ startAlignment: startAlignmentMock, stopAlignment: vi.fn() }));
vi.mock('../../common/services/targetService', () => ({ fetchTargetObject: fetchTargetObjectMock }));
vi.mock('../IndiStatusPanel', () => ({ IndiStatusPanel: () => <div>Devices</div> }));
vi.mock('../../common/hooks/useTelescopeStatus', () => ({
    useTelescopeStatus: () => ({ trackingStatus: 'Idle', telemetry: { alignmentAttempts: [], guidingHistory: [] } }),
}));
vi.mock('../../common/context/AstrometricsContext', () => ({ useAstrometrics: () => ({ connected: true, activeJobs: [] }), useOptionalAstrometrics: () => undefined }));
vi.mock('../../common/utils/appBootReadiness', () => ({ useReportModeReady: () => undefined }));
vi.mock('../../common/context/TargetContext', () => ({
    useTargetContext: () => {
        const [selected, setSelected] = React.useState(targetState.selected);
        const [pending, setPending] = React.useState(targetState.pending);
        targetState.sharedSelected = selected;
        targetState.sharedPending = pending;
        return {
            selectedTarget: selected, pendingTarget: pending, setPendingTarget: setPending,
            setSelectedTarget: setSelected, reloadKey: 0, forceReload: () => undefined,
        };
    },
}));
vi.mock('../../common/context/RemoteStatusContext', () => ({ useRemoteStatusContext: () => ({ remoteTargets: [] }) }));
vi.mock('../../common/hooks/useTargetListLogic', () => ({
    useTargetListLogic: () => ({
        targets: [{ id: 'NGC_7331', name: 'NGC 7331' }, { id: 'M_13', name: 'M 13' }, { id: 'M_9' }, 'Alnath'],
    }),
}));
vi.mock('../../common/hooks/useCommandAvailability', () => ({
    useCommandAvailability: () => ({ canCommand: true, reason: '', canCommandCapability: () => true, reasonForCapability: () => '' }),
}));
vi.mock('../../common/hooks/useEquipmentConfiguration', () => ({
    useEquipmentConfiguration: () => ({ availableCameras: [], loading: false, error: null, reload: () => undefined }),
}));

import { ObservatoryManager } from '../ObservatoryManager';
import { targetOptions } from '../panels/TargetSlewRow';

/**
 * Renders the Observatory Manager inside a fresh query client.
 * @return The render result.
 */
function renderDisplay() {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return render(<QueryClientProvider client={client}><ObservatoryManager /></QueryClientProvider>);
}

beforeEach(() => {
    slewToTargetMock.mockClear();
    startAlignmentMock.mockClear();
    fetchTargetObjectMock.mockClear();
    targetState.selected = 'Alnath';
    targetState.pending = 'Alnath';
});

/**
 * Opens the target picker.
 * @param user The user-event instance.
 * @return The queries scoped to its menu.
 */
async function openPicker(user: ReturnType<typeof userEvent.setup>) {
    await user.click(screen.getByRole('button', { name: /^Target:/ }));
    return within(screen.getByRole('group', { name: 'Target' }));
}

describe('Observatory Manager target picker', () => {
    /** The picker shows the app's target and lists the library in name order, outside the panel so nothing clips it. */
    it('shows the picked target and lists the library', async () => {
        const user = userEvent.setup();
        renderDisplay();
        expect(screen.getByRole('button', { name: 'Target: Alnath' })).toBeTruthy();
        const menu = await openPicker(user);
        expect(menu.getAllByRole('button').map((entry) => entry.textContent)).toEqual(['Alnath', 'M 9', 'M 13', 'NGC 7331']);
        expect(screen.getByRole('group', { name: 'Target' }).parentElement).toBe(document.body);
    });

    /** A target found by typing becomes the shared target, and both buttons use it. */
    it('picks a target by typing and uses it to slew and to align', async () => {
        const user = userEvent.setup();
        renderDisplay();
        const menu = await openPicker(user);
        await user.type(menu.getByRole('searchbox', { name: 'Search Target' }), 'm13');
        await user.click(menu.getByRole('button', { name: 'M 13' }));
        expect(targetState.sharedSelected).toBe('M_13');
        expect(targetState.sharedPending).toBe('M_13');
        expect(screen.getByRole('button', { name: 'Target: M 13' })).toBeTruthy();
        await user.click(screen.getByRole('button', { name: 'Slew to Target' }));
        expect(slewToTargetMock).toHaveBeenCalledWith('M_13');
        await user.click(screen.getByRole('button', { name: 'Start Alignment' }));
        expect(fetchTargetObjectMock).toHaveBeenCalledWith('M_13');
        expect(startAlignmentMock).toHaveBeenCalledWith('16h 41m 42s', '+36d 27m 36s');
    });

    /** With no target both buttons are off, and picking one turns them on. */
    it('keeps the buttons off until a target is picked', async () => {
        targetState.selected = undefined;
        targetState.pending = undefined;
        const user = userEvent.setup();
        renderDisplay();
        expect(screen.getByRole('button', { name: 'Slew to Target' })).toBeDisabled();
        expect(screen.getByRole('button', { name: 'Start Alignment' })).toBeDisabled();
        const menu = await openPicker(user);
        await user.click(menu.getByRole('button', { name: 'NGC 7331' }));
        expect(screen.getByRole('button', { name: 'Slew to Target' })).toBeEnabled();
        expect(screen.getByRole('button', { name: 'Start Alignment' })).toBeEnabled();
    });

    /** A picked target that the library does not list is still named, so Slew to Target is never a guess. */
    it('names a target that the library does not list', () => {
        expect(targetOptions(['M_13'], 'Comet_X').map((option) => option.label)).toEqual(['Comet X', 'M 13']);
    });
});

describe('targets the mount would refuse', () => {
    /** At the pole the altitude is the declination, whatever the time. */
    const pole = { latitude: 90, longitude: 0, elevation: 0 };
    const low = [{ id: 'M_13', ra: 250, dec: 36 }, { id: 'M_9', ra: 259, dec: -18 }, { id: 'Alnath', ra: 81, dec: -30 }];

    afterEach(() => {
        targetState.positions = [];
        targetState.site = null;
    });

    /** They are not offered; one with no known position stays; a picked one empties the field. */
    it('leaves them out of the list', async () => {
        targetState.positions = low;
        targetState.site = pole;
        const user = userEvent.setup();
        renderDisplay();
        await waitFor(() => expect(screen.getByRole('button', { name: 'Target: Choose a target' })).toBeTruthy());
        expect(screen.getByRole('button', { name: 'Slew to Target' })).toBeDisabled();
        const menu = await openPicker(user);
        expect(menu.getAllByRole('button').map((entry) => entry.textContent)).toEqual(['M 13', 'NGC 7331']);
    });

    /** With no site nothing is known to be too low. */
    it('hides nothing without a site', async () => {
        targetState.positions = low;
        const user = userEvent.setup();
        renderDisplay();
        const menu = await openPicker(user);
        expect(menu.getAllByRole('button')).toHaveLength(4);
    });
});

describe('a picked star', () => {
    afterEach(() => { targetState.star = null; });

    /** It shows by its name, not its catalog number, and the mount goes to its position. */
    it('is named and slewed to by its position', async () => {
        targetState.selected = 'Gaia DR3 123';
        targetState.pending = 'Gaia DR3 123';
        targetState.star = { id: 'Gaia DR3 123', name: 'BARN 154', ra: 250.5, dec: 36.4 };
        const user = userEvent.setup();
        renderDisplay();
        await waitFor(() => expect(screen.getByRole('button', { name: 'Target: BARN 154' })).toBeTruthy());
        await user.click(screen.getByRole('button', { name: 'Slew to Target' }));
        expect(slewCoordinatesMock).toHaveBeenCalledWith(250.5 / 15, 36.4);
        expect(slewToTargetMock).not.toHaveBeenCalled();
    });
});
