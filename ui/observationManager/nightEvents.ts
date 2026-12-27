/**
 * @file nightEvents.ts
 * @description Reads the backend's list of the night's events: which gap and setup stand before each
 * target of the Execution Queue.
 */
import type { NightEvent, Observation } from '../common/types/backendTypes';

/** What stands before one target. */
export interface BeforeTarget {
    gap?: NightEvent;
    setup?: NightEvent;
}

/**
 * Sorts the events by the target they stand before. Finished gaps and setups are left out.
 * @param events The night's events, in order of time.
 * @param observations The night's observations, for a backend that sends no events yet: it still says
 *     how long the gap before each one is.
 * @return By observation id.
 */
export function beforeTargets(
    events: NightEvent[] | undefined, observations: Observation[] = []
): Map<string, BeforeTarget> {
    const found = new Map<string, BeforeTarget>();
    if (!events?.length) {
        for (const item of observations) {
            if (!item.gap_before_min) continue;
            const end = item.expected_start_utc ?? null;
            found.set(item.id, { gap: {
                kind: 'gap', state: 'next', duration_s: item.gap_before_min * 60, end_utc: end,
                start_utc: end && new Date(Date.parse(end) - item.gap_before_min * 60_000).toISOString(),
            } });
        }
        return found;
    }
    // A target that another one interrupts runs in parts, each with its own gap and setup. Its card stands
    // for the whole, so it shows what comes before the first part that is not done.
    let waiting: BeforeTarget = {};
    const settled = new Set<string>();
    for (const event of events) {
        if (event.kind === 'gap' && event.state !== 'done') waiting.gap = event;
        if (event.kind === 'setup' && event.state !== 'done') waiting.setup = event;
        if (event.kind === 'target' && event.observation_id) {
            const id = event.observation_id;
            if (!settled.has(id)) {
                if (event.state !== 'done') settled.add(id);
                found.set(id, event.state === 'done' ? {} : waiting);
            }
            waiting = {};
        }
    }
    return found;
}
