/**
 * @fileoverview The buttons of an observing session: start, pause, next target, stop and park.
 * Each call rejects when the backend refuses it, so the screen can show the reason.
 * Aligns with the Google TypeScript Style Guide.
 */

import { callBackend } from './backendApi';
import { askAboutSun, startNeeds, type SunNeeds } from '../utils/sunQuestion';

/** What the backend says a Start would need confirmed. A backend that does not say sends none. */
export interface StartQuestions {
    start_needs_daylight?: boolean;
    start_needs_solar_filter?: boolean;
}

/**
 * Starts tonight's observations, or goes on with them after a pause. Where the Sun needs a yes, the user
 * is asked first; a no sends nothing. A backend that refuses for a yes it still misses is asked about
 * the same way.
 * @param questions What the session's status says is needed.
 */
export async function beginImagingSession(questions?: StartQuestions | null): Promise<void> {
    const given: { in_daylight?: boolean; solar_filter_attached?: boolean } = {};
    let needs: SunNeeds = {
        daylight: !!questions?.start_needs_daylight, solarFilter: !!questions?.start_needs_solar_filter,
    };
    for (;;) {
        if (needs.daylight || needs.solarFilter) {
            if (!await askAboutSun(needs)) return;
            if (needs.daylight) given.in_daylight = true;
            if (needs.solarFilter) given.solar_filter_attached = true;
        }
        try {
            await callBackend('sequencer:begin', { ...given }, { silentWhen: (error) => startNeeds(error) !== null });
            return;
        } catch (error) {
            const missing = startNeeds(error);
            const isNew = !!missing && ((!!missing.daylight && !given.in_daylight)
                || (!!missing.solarFilter && !given.solar_filter_attached));
            // Another reason, or a yes that was already given: the screen shows the refusal.
            if (!missing || !isNew) throw error;
            needs = missing;
        }
    }
}

/**
 * Pauses the session after the picture now being taken.
 */
export async function pauseImagingSession(): Promise<void> {
    await callBackend('sequencer:pause', {});
}

/**
 * Ends the current target for good and goes on with the next one.
 * @param targetId The target the user saw. The backend refuses when it is no longer the current one.
 */
export async function skipImagingTarget(targetId?: string | null): Promise<void> {
    await callBackend('sequencer:skip', targetId ? { target_id: targetId } : {});
}

/**
 * Ends the session, parks and holds tonight's missing darks, which Resume takes.
 */
export async function takeSessionDarks(): Promise<void> {
    await callBackend('sequencer:take_darks', {});
}

/**
 * Marks an observation of tonight finished. The one being taken is ended first.
 * @param observationId The observation.
 */
export async function finishObservation(observationId: string): Promise<void> {
    await callBackend('sequencer:finish', { observation_id: observationId });
}

/**
 * Ends the session now. What was not taken stays planned.
 * @param park Whether to stop guiding and park the telescope too.
 */
export async function stopImagingSession(park: boolean): Promise<void> {
    await callBackend('sequencer:stop', { park });
}
