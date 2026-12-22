/**
 * @file describeDelete.ts
 * @description Words for the delete windows: what a delete would remove.
 */
import type { DeleteAnswer } from '../types/backendTypes';

/** The kinds whose plural is not the word with an "s". */
const PLURALS: Record<string, string> = { spectrum: 'spectra' };

/** What the target delete says about the frames, which it never removes. */
export const FRAMES_STAY =
    'The frame files stay on your disk. Reading the folders again brings the target back without its results.';

/**
 * Counts what a delete would remove, in words.
 * @param {DeleteAnswer} answer The backend's list.
 * @returns {string} For example "1 target, 2 stacks, 31 stars".
 */
export function countDeletedThings(answer: DeleteAnswer): string {
    return answer.counts
        .map(({ kind, count }) => `${count} ${count === 1 ? kind : PLURALS[kind] ?? `${kind}s`}`)
        .join(', ');
}
