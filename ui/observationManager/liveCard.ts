/**
 * @file liveCard.ts
 * @description Says which card of tonight's queue the telescope is on. A target can be in the queue more
 * than once, so the observation is asked for first and the target's name only when nothing else says.
 */
import type { NightEvent, Observation } from '../common/types/backendTypes';
import { isCalibrationOnly, pictureCounts } from './observationModel';

/** Says whether an observation still has pictures to take. */
function hasFramesLeft(observation: Observation): boolean {
    const { captured, requested } = pictureCounts(observation);
    return captured < requested;
}

/**
 * Finds the card under way. The backend marks the observations of the job being taken as running; two in
 * a row are one job, and the one being taken is the first with frames left. Else the night's events name
 * it, and else the session's target. An observation that plans only darks has no card, so it is never
 * named.
 * @param observations Tonight's observations, in order.
 * @param events The night's events.
 * @param targetId The target the session is on, or null or undefined.
 * @return Its id, or undefined when no card is under way.
 */
export function liveCardId(
    observations: Observation[], events: NightEvent[] | undefined, targetId: string | null | undefined
): string | undefined {
    /** The first of these with frames left, else the first. */
    const current = (found: Observation[]) => (found.find(hasFramesLeft) ?? found[0])?.id;
    const cards = observations.filter((item) => !isCalibrationOnly(item));
    const running = cards.filter((item) => item.status === 'running');
    if (running.length > 0) return current(running);
    const event = events?.find((item) => item.state === 'running' && item.observation_id
        && cards.some((observation) => observation.id === item.observation_id));
    if (event) return event.observation_id!;
    return targetId
        ? current(cards.filter((item) => item.target_id === targetId && item.status !== 'complete'))
        : undefined;
}
