/**
 * @file sessionFailures.ts
 * @description Tells the app's notifications about a session button that was refused, about a
 * Start that took nothing and about a session that failed. A failure is told once: not again after a
 * reload, and not twice when the refused button and the session report the same one.
 */
import { emitToast } from './emitToast';

/** Where the last failure told is kept, so that a reload does not tell it again. */
export const TOLD_FAILURE_KEY = 'sequencer.told-failure';

/** How long after a button's message the session's report of the same reason is left out. */
const SAME_REFUSAL_MS = 10000;

/** The last button message, and when it was told. */
let refusal: { text: string; at: number } | null = null;

/**
 * Tells that a button of the session was refused.
 * @param text The message, with the reason.
 */
export function tellRefusal(text: string): void {
    refusal = { text, at: Date.now() };
    emitToast(text, 'error', 'sequencer');
}

/**
 * Tells that the session failed, unless this failure was told already.
 * @param since When the session's state last changed, as the backend sends it.
 * @param message Why it failed.
 * @param isRefused True when the Start took nothing, so no session began.
 */
export function tellSessionFailure(since: string, message: string, isRefused = false): void {
    const failure = `${since}|${message}`;
    if (window.localStorage.getItem(TOLD_FAILURE_KEY) === failure) return;
    window.localStorage.setItem(TOLD_FAILURE_KEY, failure);
    const reason = message.replace(/\.$/, '');
    if (refusal && Date.now() - refusal.at < SAME_REFUSAL_MS && refusal.text.includes(reason)) return;
    const what = isRefused ? 'Could not start' : 'The session failed';
    emitToast(`${what}: ${message}`, 'error', 'sequencer');
}

/** Forgets the failure told, once the session no longer reports one, so that a new one is told. */
export function forgetSessionFailure(): void {
    window.localStorage.removeItem(TOLD_FAILURE_KEY);
}
