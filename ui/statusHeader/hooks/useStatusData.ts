import { useState, useEffect, useRef } from 'react';
import { useAstrometrics } from '../../common/context/AstrometricsContext';
import { emitToast } from '../../common/utils/emitToast';
import { isBackendRestarting } from '../../common/services/backendApi';
import { isAppReady } from '../../common/utils/appBootReadiness';
import { isTrackingStatus } from '../../common/utils/isTrackingStatus';
import { useBackendAlerts } from './useBackendAlerts';

export interface StatusTelemetry {
    altitude: string;
    azimuth: string;
    temperature: string;
    humidity: string;
    ra: string;
    dec: string;
    cameraTemperature?: string;
    cameraStatus?: string;
}

export const useStatusData = () => {
    const { telescope, alerts, connected: wsConnected } = useAstrometrics();

    // State
    const [telemetry, setTelemetry] = useState<StatusTelemetry>({
        altitude: '-',
        azimuth: '-',
        temperature: '-',
        humidity: '-',
        ra: '-',
        dec: '-'
    });

    const [selectedMode, setSelectedMode] = useState<string>(() => {
        try {
            return window.localStorage.getItem('appMode') || 'Image Viewer';
        } catch {
            return 'Image Viewer';
        }
    });

    // Keeps the header's mode label in sync with mode switches that don't go
    // through chooseMode() below -- e.g. a remote "navigate" socket action, or
    // a cross-view hand-off like Planetarium's "Open in Astronomy Manager" --
    // both of which dispatch this event directly rather than calling chooseMode.
    useEffect(() => {
        const handleModeChange = (event: Event) => {
            const nextMode = (event as CustomEvent<string>).detail;
            if (nextMode) setSelectedMode(nextMode);
        };
        window.addEventListener('astrometrics:modeChange', handleModeChange);
        return () => window.removeEventListener('astrometrics:modeChange', handleModeChange);
    }, []);

    // Refs for transition detection
    const prevTelescopeConnection = useRef<boolean | null>(null);
    const prevTelescopeTracking = useRef<string | null>(null);

    useEffect(() => {
        // Round all telemetry to whole numbers
        const normalize = (v?: string | null) => (!v || /^unknown$/i.test(v)) ? '-' : v;
        const stripDecimals = (v: string): string => {
            if (!v || v === '-') return v;

            // Handle coordinate strings: [+-]XX° YY' ZZ.ZZ"
            const coordRegex = /^([+-]?\d+°\s*)(\d+)['′]\s*(\d+(?:\.\d+)?)(["″])$/;
            const coordMatch = v.match(coordRegex);
            if (coordMatch) {
                const [_, degPrefix, minutes, seconds, suffix] = coordMatch;
                const roundedSec = Math.round(parseFloat(seconds));
                const padSec = String(roundedSec).padStart(2, '0');
                const padMin = String(parseInt(minutes, 10)).padStart(2, '0');
                return `${degPrefix}${padMin}' ${padSec}${suffix}`;
            }

            // Handle plain numeric strings (for temp/humidity)
            const num = parseFloat(v);
            if (!isNaN(num) && /^[+-]?\d+(\.\d+)?$/.test(v.trim())) {
                return Math.round(num).toString();
            }

            return v;
        };

        setTelemetry({
            ra: stripDecimals(normalize(telescope.ra)),
            dec: stripDecimals(normalize(telescope.dec)),
            altitude: stripDecimals(normalize(telescope.altitude)),
            azimuth: stripDecimals(normalize(telescope.azimuth)),
            temperature: stripDecimals(normalize(telescope.temperature).replace(/\s*°C$/, '')),
            humidity: stripDecimals(normalize(telescope.humidity).replace(/\s*%$/, '')),
            cameraTemperature: telescope.camera_temperature ?? undefined,
            cameraStatus: telescope.camera_status ?? undefined,
        });

        // Status Logic
        const connBool = telescope.connection_status === 'Connected';
        const trackStatus = telescope.tracking_status || 'Not Tracking';

        // Tracking Transitions
        const prevTrack = prevTelescopeTracking.current;
        const newIsTracking = isTrackingStatus(trackStatus);
        const prevIsTracking = isTrackingStatus(prevTrack);

        // Tracking starting or stopping is a status the chip shows; no toast.
        prevTelescopeTracking.current = trackStatus;

        // Connection Transitions
        const prevConn = prevTelescopeConnection.current;
        // An offline telescope is a status, and the status chip shows it. Only a
        // mount that drops while it was tracking (a night is under way) needs the
        // user, so only that is a warning, and never during start-up.
        if (prevConn !== null && prevConn !== connBool && isAppReady()) {
            // Coming back online is a status the chip shows; no toast.
            // A backend restart the user asked for (a source switch) drops the mount on purpose; that is no warning.
            if (!connBool && prevIsTracking && !isBackendRestarting()) {
                emitToast('Telescope disconnected while tracking', 'warning', 'telescope', { notify: true });
            }
        }
        prevTelescopeConnection.current = connBool;

    }, [telescope]);

    useBackendAlerts(alerts);

    const chooseMode = (mode: string): void => {
        setSelectedMode(mode);
        try {
            window.localStorage.setItem('appMode', mode);
        } catch { /* ignore */ }
        window.dispatchEvent(
            new CustomEvent('astrometrics:modeChange', { detail: mode })
        );
    };

    return {
        telemetry,
        connected: wsConnected,
        trackingStatus: telescope.tracking_status || 'Not Tracking',
        telescopeConnection: telescope.connection_status === 'Connected',
        selectedMode,
        chooseMode
    };
};
