/**
 * @file frameStatus.ts
 * @description Words the File Browser's Status column shows for each frame. The backend decides the
 * status (the library's rule): Included, Flagged (in the stack, but its stars are stretched: at least the
 * warning level, below the set-aside threshold), Set aside (the stacker moved it to an `_excluded` folder) or Not stacked yet (taken
 * after the last stack). This file only gives each status a short word, a tone for its chip, and the
 * reason shown when the pointer rests on it. These are plain functions, so they can be tested without
 * a screen.
 */

import type { FrameStatus, FrameStatusReport } from '../../common/types/backendTypes';
import type { StatusChipStatus } from '../../common/components/StatusChip';

/** The four things the Status column can say. */
export type FrameStatusKind = 'included' | 'flagged' | 'set-aside' | 'not-stacked';

/** The kinds of set-aside frame the Status column names. */
export type SetAsideCategory = 'trailed' | 'out of focus' | 'cloud' | 'off field' | 'by hand' | 'other';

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

/**
 * Names the kind of a set-aside frame in the words the Status column uses.
 * @param kind The kind the stacker stored (`clouded`, `trailed`, `out_of_focus`, `off_field` or `by_hand`),
 *     or nothing.
 * @return `trailed`, `out of focus`, `cloud`, `off field`, `by hand` or `other`.
 */
export function setAsideCategory(kind: string | null | undefined): SetAsideCategory {
    const text = (kind ?? '').toLowerCase();
    if (text === 'by_hand') return 'by hand';
    if (text.startsWith('trail')) return 'trailed';
    if (text.startsWith('out_of_focus') || text.startsWith('out of focus')) return 'out of focus';
    if (text.startsWith('cloud')) return 'cloud';
    if (text.includes('field')) return 'off field';
    return 'other';
}

/**
 * Words the status of every frame the backend lists.
 * @param report The backend's per-frame statuses, or `null` when not read yet.
 * @return The statuses by frame path.
 */
export function buildFrameStatusLookup(report: FrameStatusReport | null): Map<string, FrameStatusInfo> {
    const lookup = new Map<string, FrameStatusInfo>();
    for (const frame of report?.frames ?? []) {
        lookup.set(frame.path, describeFrameStatus(frame, report?.stackedAt ?? null));
    }
    return lookup;
}

/**
 * Describes one frame's status.
 * @param frame The backend's status for the frame.
 * @param stackedAt When the last stack was written, or `null` when the target has no stack.
 * @return The label, tone, hover text and filter text.
 */
export function describeFrameStatus(frame: FrameStatus, stackedAt: number | null): FrameStatusInfo {
    const restorable = frame.restorable ?? false;
    const restoreNote = frame.restoreNote ?? '';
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
    if (frame.state === 'not_stacked') {
        return {
            kind: 'not-stacked',
            label: 'Not stacked yet',
            tone: 'info',
            filterText: 'not-stacked',
            restorable: false,
            restoreNote: '',
        };
    }
    if (frame.state === 'flagged') {
        return {
            kind: 'flagged',
            label: 'Flagged',
            tone: 'warning',
            filterText: 'flagged',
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
