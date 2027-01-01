/**
 * @file useBackendAlerts.ts
 * @description Announces the alerts the backend raises, such as lost guiding. The backend decides when
 * there is one, and in what words, so the desktop app and the phone app agree; this hook only shows it, once per alert in a
 * window, also across a reconnect or a reload. The hook is always mounted, so the warning comes
 * whichever display is on screen. Only lost guiding may make a sound.
 */
import { useEffect } from 'react';
import type { SystemAlert } from '../../common/types/backendTypes';
import { emitToast } from '../../common/utils/emitToast';
import { useIsAppReady } from '../../common/utils/appBootReadiness';

/** Where this window keeps the ids it announced. Session storage lasts through a reload. */
const ANNOUNCED_KEY = 'announcedAlertIds';

/** How many announced ids are kept; only the newest can still be raised. */
const ANNOUNCED_LIMIT = 20;

/** What an alert of each kind is about; it heads the desktop notification. Other kinds are "observatory". */
const ALERT_SOURCES: Record<string, string> = {
    guiding_lost: 'guiding', wrong_filter: 'filter', guider_warning: 'guiding',
};

/** Reads the ids this window already announced. */
function readAnnounced(): string[] {
    try {
        const stored: unknown = JSON.parse(window.sessionStorage.getItem(ANNOUNCED_KEY) ?? '[]');
        return Array.isArray(stored) ? stored.map(String) : [];
    } catch {
        return [];
    }
}

/**
 * Warns once, with a desktop notification, for each new alert. Nothing is announced during start-up.
 * @param alerts The alerts raised now, as the system state lists them.
 */
export function useBackendAlerts(alerts: SystemAlert[] | undefined): void {
    const appReady = useIsAppReady();

    useEffect(() => {
        if (!appReady || !alerts?.length) return;
        const announced = readAnnounced();
        const fresh = alerts.filter((alert) => !announced.includes(alert.id));
        if (fresh.length === 0) return;
        for (const alert of fresh) {
            // Its own tag, so that two raised at once do not replace each other on the desktop.
            emitToast(alert.message, 'warning', ALERT_SOURCES[alert.kind] ?? 'observatory', {
                notify: true, tag: alert.id, ...(alert.kind !== 'guiding_lost' && { silent: true }),
            });
        }
        try {
            const ids = [...announced, ...fresh.map((alert) => alert.id)].slice(-ANNOUNCED_LIMIT);
            window.sessionStorage.setItem(ANNOUNCED_KEY, JSON.stringify(ids));
        } catch {
            // Without storage an alert may be announced again after a reload.
        }
    }, [alerts, appReady]);
}
