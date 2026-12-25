/**
 * @file MountPanel.tsx
 * @description Where the mount points right now: the side of the pier, the altitude, the room left above the
 * telescope's lowest altitude and the time until the meridian flip. Only live values are shown, so the panel
 * is left out while a past night is shown.
 */

import React from 'react';
import { useQuery } from '@tanstack/react-query';
import { SectionPanel } from '../../common/components/SectionPanel';
import { StatusChip } from '../../common/components/StatusChip';
import { useAstrometrics } from '../../common/context/AstrometricsContext';
import { callBackend } from '../../common/services/backendApi';
import { calculateLST } from '../../planetariumDisplay/utils/siderealTime';
import { deviceNumber, IndiDevice, useIndiDevices } from '../hooks/useIndiDevices';
import { useObservatoryNight } from '../ObservatoryNightContext';
import { parseSexagesimal } from '../sexagesimal';
import { ACTIVE_TELESCOPE_QUERY_KEY } from './LimitSettings';
import { formatDuration } from './PerformancePanel';

/** Seconds the sky takes to turn once (one sidereal day). */
const SIDEREAL_DAY_S = 86164;

/** Degrees of room above the lowest altitude under which the room is marked Low. */
const LOW_ROOM_DEG = 5;

/** Shown for a value that is not known. */
const UNKNOWN = '—';

/**
 * Gives the hour angle: how far a position has moved past the meridian.
 * @param siderealTimeDeg The local sidereal time in degrees.
 * @param rightAscensionHours The right ascension in hours.
 * @return The hour angle in degrees, from -180 up to 180. Negative is before the meridian.
 */
export function hourAngleDegrees(siderealTimeDeg: number, rightAscensionHours: number): number {
    const difference = siderealTimeDeg - rightAscensionHours * 15;
    return ((difference + 180) % 360 + 360) % 360 - 180;
}

/**
 * Gives the time left until the meridian flip.
 * @param hourAngleDeg The hour angle now, in degrees.
 * @param flipHourAngleDeg The hour angle at which the mount flips, in degrees.
 * @return The time in seconds, or null when the flip point is already passed.
 */
export function secondsToFlip(hourAngleDeg: number, flipHourAngleDeg: number): number | null {
    if (hourAngleDeg > flipHourAngleDeg) return null;
    return (flipHourAngleDeg - hourAngleDeg) / 360 * SIDEREAL_DAY_S;
}

/**
 * Reads the side of the pier from the mount's settings.
 * @param devices The devices.
 * @return "East" or "West", or null when no mount reports it.
 */
export function pierSide(devices: IndiDevice[]): 'East' | 'West' | null {
    for (const device of devices) {
        const elements = device.properties['TELESCOPE_PIER_SIDE']?.elements;
        if (elements?.['PIER_EAST'] === 'On') return 'East';
        if (elements?.['PIER_WEST'] === 'On') return 'West';
    }
    return null;
}

/**
 * Draws the lines of the panel from the live values.
 * @return The panel.
 */
const LiveMountPanel: React.FC = () => {
    const { telescope } = useAstrometrics();
    const { data: devices = [] } = useIndiDevices();
    const { data: optics } = useQuery({
        queryKey: ACTIVE_TELESCOPE_QUERY_KEY,
        queryFn: () => callBackend('observatory:get_active_telescope', {}),
        retry: false,
    });

    // A mount that is not connected reports placeholder zeros, which are not where it points.
    const isConnected = !!telescope && telescope.connectionStatus !== 'Disconnected';
    const altitude = isConnected ? parseSexagesimal(telescope.altitude ?? '') : null;
    const rightAscension = isConnected ? parseSexagesimal(telescope.ra ?? '') : null;
    // -90 is how an empty minimum altitude is saved: there is no limit to have room above.
    const lowest = optics?.altitude_limits_enabled && optics.min_altitude_deg !== -90
        ? optics.min_altitude_deg : undefined;
    const room = altitude != null && lowest != null ? altitude - lowest : null;
    const longitude = devices
        .map((device) => deviceNumber(device, 'GEOGRAPHIC_COORD', 'LONG'))
        .find((value) => value !== null);
    const flipHourAngle = optics?.flip_hour_angle_deg;
    const timeToFlip = rightAscension != null && longitude != null && flipHourAngle != null
        && telescope?.trackingStatus !== 'Parked'
        ? secondsToFlip(hourAngleDegrees(calculateLST(new Date(), 0, longitude), rightAscension), flipHourAngle)
        : null;

    const lines: { label: string; value: string; chip?: React.ReactNode }[] = [
        { label: 'Pier side', value: pierSide(devices) ?? UNKNOWN },
        { label: 'Altitude', value: altitude == null ? UNKNOWN : `${altitude.toFixed(1)}°` },
        {
            label: 'Room above lowest altitude',
            value: room == null ? UNKNOWN : `${room.toFixed(1)}°`,
            chip: room != null && room <= LOW_ROOM_DEG && (
                <StatusChip status={room < 0 ? 'error' : 'warning'} label={room < 0 ? 'Below limit' : 'Low'} />
            ),
        },
        { label: 'Meridian flip', value: timeToFlip == null ? UNKNOWN : formatDuration(timeToFlip) },
    ];

    return (
        <SectionPanel title="Mount" className="flex-fill">
            <dl className="performance-list">
                {lines.map(({ label, value, chip }) => (
                    <div key={label} className="performance-list__line">
                        <dt>{label}</dt>
                        <dd>
                            {chip}
                            <span className="performance-list__value">{value}</span>
                        </dd>
                    </div>
                ))}
            </dl>
        </SectionPanel>
    );
};

/**
 * Shows where the mount points, while the view is Live.
 * @return The panel, or nothing while a past night is shown.
 */
export const MountPanel: React.FC = () => {
    const { isLive } = useObservatoryNight();
    return isLive ? <LiveMountPanel /> : null;
};
