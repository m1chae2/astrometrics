/**
 * @file sunQuestion.ts
 * @description The question the app asks before it works while the Sun is up, or near the Sun. Any call
 * that needs the answer waits here for it; `SunQuestionDialog` shows the box.
 */
import { BackendError } from '../services/backendError';

/** What has to be confirmed. */
export interface SunNeeds {
    /** The Sun is up and imaging is to begin now. */
    daylight?: boolean;
    /** A solar filter has to be on both telescopes. */
    solarFilter?: boolean;
}

/** The question that waits for an answer. */
export interface SunQuestion {
    needs: SunNeeds;
    answer: (isYes: boolean) => void;
}

let waiting: SunQuestion | null = null;
const listeners = new Set<() => void>();

/** Tells the box that the question changed. */
const tell = () => listeners.forEach((listener) => listener());

/**
 * Asks the user. A second question while one is open is answered no, so nothing moves unasked.
 * @param needs What has to be confirmed.
 * @return Whether the user confirmed. No box on screen means no.
 */
export function askAboutSun(needs: SunNeeds): Promise<boolean> {
    if (waiting || listeners.size === 0) return Promise.resolve(false);
    return new Promise((resolve) => {
        waiting = {
            needs,
            answer: (isYes) => {
                waiting = null;
                tell();
                resolve(isYes);
            },
        };
        tell();
    });
}

/**
 * Follows the open question.
 * @param listener Called when it changes.
 * @return A call that stops following; with no one left, an open question is answered no.
 */
export function followSunQuestion(listener: () => void): () => void {
    listeners.add(listener);
    return () => {
        listeners.delete(listener);
        if (listeners.size === 0) waiting?.answer(false);
    };
}

/** Gives the open question, or null. */
export const openSunQuestion = (): SunQuestion | null => waiting;

/**
 * Reads what a refused Start still needs.
 * @param error What the call threw.
 * @return The needs, or null when it was refused for another reason.
 */
export function startNeeds(error: unknown): SunNeeds | null {
    if (!(error instanceof BackendError) || error.code !== 'conflict') return null;
    const daylight = error.details.daylight === true;
    const solarFilter = error.details.solar_filter === true;
    return daylight || solarFilter ? { daylight, solarFilter } : null;
}

/**
 * Tells whether a slew was refused only because nobody has confirmed the solar filter.
 * @param error What the call threw.
 * @return True if so.
 */
export function slewNeedsSolarFilter(error: unknown): boolean {
    return error instanceof BackendError && error.code === 'conflict' && error.details.confirm === 'solar_filter';
}
