/**
 * @file frameStatus.ts
 * @description Words the Status column of a picture table shows for each frame. The backend decides the
 * status (the library's rule): Included (in its stack), Set aside (the stacker moved it to an `_excluded`
 * folder), Left out (the run that made its stack did not use it) or Not stacked yet (its stack does not have
 * it). Until a stack judges such a picture, a problem that the check of each new picture found stands there:
 * Clouded, Stretched, Out of focus or Drifting. This file only gives each status a short word, a tone for its chip, and the
 * reason shown when the pointer rests on it. These are plain functions, so they can be tested without
 * a screen.
 */

import type { FrameStatus, FrameStatusReport, LiveFrameChecks } from '../types/backendTypes';
import type { StatusChipStatus } from '../components/StatusChip';

/** The kinds of thing the Status column can say. `problem` is the live check's word on an unstacked picture. */
export type FrameStatusKind = 'included' | 'set-aside' | 'left-out' | 'not-stacked' | 'problem';

/** The words for each problem the check of a new picture finds, by the backend's code. */
export const LIVE_PROBLEM_WORDS: Readonly<Record<string, string>> = {
    clouded: 'Clouded',
    trailed: 'Stretched',
    out_of_focus: 'Out of focus',
    drifting: 'Drifting',
};

/** The kinds of set-aside frame the Status column names. */
export type SetAsideCategory = 'trailed' | 'out of focus' | 'cloud' | 'off field' | 'other';

/** What the File Browser shows and filters on for one frame. */
export interface FrameStatusInfo {
    kind: FrameStatusKind;
    /** The chip's word, for example "Set aside: cloud". */
    label: string;
    tone: StatusChipStatus;
    /** The text the `status:` search filter looks in, for example "set-aside cloud". */
    filterText: string;
    /** Only for a set-aside frame: whether the app can put it back. */
    restorable: boolean;
    /** Only for a set-aside frame that cannot be put back: why. */
    restoreNote: string;
}

/** Said when nothing on record explains why a frame was set aside. */

/** The words for the kinds that the stacker stores. */
const CATEGORY_WORDS: Record<string, SetAsideCategory> = {
    trailed: 'trailed',
    out_of_focus: 'out of focus',
    clouded: 'cloud',
    off_field: 'off field',
};

/**
 * Names the kind of a set-aside frame in the words the Status column uses.
 * @param kind The kind the stacker stored (`clouded`, `trailed`, `out_of_focus` or `off_field`),
 *     or nothing.
 * @return `trailed`, `out of focus`, `cloud`, `off field` or `other`.
 */
export function setAsideCategory(kind: string | null | undefined): SetAsideCategory {
    return CATEGORY_WORDS[kind ?? ''] ?? 'other';
}

/**
 * Words the status of every frame the backend lists.
 * @param report The backend's per-frame statuses, or `null` when not read yet.
 * @param stackPath The file of the stack on screen. It speaks for the pictures of its own camera,
 *     optic and filter; every other picture keeps the status of its own stack.
 * @return The statuses by frame path.
 */
export function buildFrameStatusLookup(
    report: (FrameStatusReport & LiveFrameChecks) | null,
    stackPath?: string | null,
): Map<string, FrameStatusInfo> {
    const lookup = new Map<string, FrameStatusInfo>();
    const ofStack = stackPath ? report?.stack_pictures?.[stackPath] : undefined;
    for (const frame of report?.frames ?? []) {
        const verdict = report?.live_verdicts?.[frame.path];
        const judged = ofStack?.[frame.path];
        const seen = judged ? { ...frame, state: judged.state, reason: judged.reason } : frame;
        lookup.set(frame.path, describeFrameStatus(seen, report?.stacked_at ?? null, verdict));
    }
    return lookup;
}

/**
 * Describes one frame's status.
 * @param frame The backend's status for the frame.
 * @param stackedAt When the last stack was written, or `null` when the target has no stack.
 * @param liveVerdict What the check of each new picture found, for a picture in no stack yet.
 * @return The label, tone, hover text and filter text.
 */
export function describeFrameStatus(
    frame: FrameStatus, stackedAt: number | null, liveVerdict?: string,
): FrameStatusInfo {
    const restorable = frame.restorable ?? false;
    const restoreNote = frame.restore_note ?? '';
    if (frame.state === 'set_aside') {
        const category = setAsideCategory(frame.kind);
        return {
            kind: 'set-aside',
            label: `Set aside: ${category}`,
            tone: 'neutral',
            filterText: `set-aside ${category.replace(/ /g, '-')}`,
            restorable,
            restoreNote,
        };
    }
    if (frame.state === 'left_out') {
        return {
            kind: 'left-out',
            label: 'Left out',
            tone: 'neutral',
            filterText: 'left-out',
            restorable: false,
            restoreNote: '',
        };
    }
    if (frame.state === 'not_stacked') {
        const problem = LIVE_PROBLEM_WORDS[liveVerdict ?? ''];
        if (problem) {
            return {
                kind: 'problem',
                label: problem,
                tone: 'warning',
                filterText: `not-stacked ${problem.toLowerCase().replace(/ /g, '-')}`,
                restorable: false,
                restoreNote: '',
            };
        }
        return {
            kind: 'not-stacked',
            label: 'Not stacked yet',
            tone: 'info',
            filterText: 'not-stacked',
            restorable: false,
            restoreNote: '',
        };
    }
    return {
        kind: 'included',
        label: 'Included',
        tone: 'ok',
        filterText: 'included',
        restorable: false,
        restoreNote: '',
    };
}

/**
 * Turns a status filter value into the form the filter text uses: lower case, with spaces as hyphens.
 * @param value What the person typed after `status:`, such as `Set aside`.
 * @return For example `set-aside`.
 */
export function normalizeStatusFilter(value: string): string {
    return value.trim().toLowerCase().replace(/\s+/g, '-');
}
