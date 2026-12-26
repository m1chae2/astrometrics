/**
 * @module guidingState
 * @fileoverview The words for what the guider does, the same in the status header and the
 * Observatory Manager.
 */

/** The word for each state that has no guiding error to show. */
const GUIDING_STATE_WORDS: Record<string, string> = {
    calibrating: 'Calibrating',
    settling: 'Settling',
    lost: 'Lost',
};

/**
 * Gives the word to show in place of the guiding error.
 * @param state The backend's `guidingState`, or nothing.
 * @return The word, or null while guiding, not guiding, or when the state is not known.
 */
export function guidingStateWord(state: string | null | undefined): string | null {
    return (state && GUIDING_STATE_WORDS[state]) || null;
}

/**
 * Tells whether the guider is at work: calibrating, settling, guiding or looking for a lost star. It is
 * the one rule for every screen.
 * @param state The backend's `guidingState`, or nothing.
 * @return True while the guider is at work.
 */
export function isGuidingState(state: string | null | undefined): boolean {
    return !!state;
}
