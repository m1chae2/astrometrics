/**
 * @file observationModel.ts
 * @description Small display helpers for observations in the Observation Manager: the confidence
 * and status words, the conversion between the Image Planner's labels and the plan's frame types, and
 * the counts on a card. These functions only format or reshape values; they never rank, group or
 * decide anything (the library does that).
 */
import { SuggestionRefreshCounts } from '../common/queries/observationQueryKeys';
import { DitherConfig, FrameType, Observation } from '../common/types/backendTypes';
import type { StatusChipStatus } from '../common/components/StatusChip';

/** Labels shown for each frame type, in the Image Planner's words. */
const FRAME_TYPE_LABELS: Record<FrameType, string> = {
    [FrameType.LIGHT]: 'Light',
    [FrameType.DARK]: 'Dark',
    [FrameType.FLAT]: 'Flat',
    [FrameType.BIAS]: 'Bias',
};

/**
 * Turns the Image Planner's label ("Light") into the plan's frame type.
 * @param label The label chosen in the planner.
 * @return The matching frame type (Light when the label is unknown).
 */
export function frameTypeFromLabel(label: string): FrameType {
    const match = (Object.keys(FRAME_TYPE_LABELS) as FrameType[]).find(
        (frameType) => FRAME_TYPE_LABELS[frameType].toLowerCase() === label.toLowerCase()
    );
    return match ?? FrameType.LIGHT;
}

/**
 * Turns a frame type into the label the Image Planner shows.
 * @param frameType The frame type.
 * @return The label, for example "Light".
 */
export function labelFromFrameType(frameType: FrameType): string {
    return FRAME_TYPE_LABELS[frameType] ?? 'Light';
}

/** The library's long filter names and the short names the Image Planner offers. */
const SHORT_FILTER_NAMES: Record<string, string> = {
    Luminance: 'L',
    Red: 'R',
    Green: 'G',
    Blue: 'B',
    'Star Analyzer 200': 'SPEC',
};

/**
 * Gives the short name of a filter: the library stores the luminance filter as "Luminance" and the
 * spectroscopy grating as "Star Analyzer 200", and the planner and lists show them as "L" and "SPEC".
 * @param filter The filter as the library stores it.
 * @return The short name, or the filter unchanged when it has no long form.
 */
export function filterLabel(filter: string): string {
    return SHORT_FILTER_NAMES[filter] ?? filter;
}

/**
 * Turns the confidence code of a suggestion into the word shown to the user.
 * @param confidence The library's confidence code (measured, partly_measured, estimate).
 * @return The word: Measured, Partly measured or Tentative; an unknown code is shown as given.
 */
export function confidenceLabel(confidence: string | undefined): string {
    switch (confidence) {
        case 'measured': return 'Measured';
        case 'partly_measured': return 'Partly measured';
        case 'estimate': return 'Tentative';
        default: return confidence ?? 'Tentative';
    }
}

/** A dither setting with every field present, for the Dither Settings panel. */
export interface DitherValues {
    enabled: boolean;
    everyN: number;
    pixels: number;
}

/**
 * Fills the missing fields of a dither setting with the panel's defaults.
 * @param dither The dither setting, if any.
 * @return Dither values with every field present.
 */
export function ditherValuesOf(dither: DitherConfig | null | undefined): DitherValues {
    return {
        enabled: dither?.enabled ?? false,
        everyN: dither?.everyNFrames ?? 1,
        pixels: dither?.pixels ?? 2,
    };
}

/**
 * Writes the line shown after a suggestion refresh, for example "Suggestions updated: 1 added, 2 removed".
 * Only the counts that are not zero are named.
 * @param counts The counts the `observations:changed` refresh event carries.
 * @return The line, or null when the refresh changed no observation.
 */
export function refreshNoticeText(counts: SuggestionRefreshCounts): string | null {
    const parts: string[] = [];
    if (counts.added) parts.push(`${counts.added} added`);
    if (counts.updated) parts.push(`${counts.updated} updated`);
    if (counts.deleted) parts.push(`${counts.deleted} removed`);
    if (counts.recorded) parts.push(`${counts.recorded} with new pictures`);
    return parts.length > 0 ? `Suggestions updated: ${parts.join(', ')}` : null;
}

/** The word and chip look shown for each status of an observation. */
const STATUS_DISPLAY: Record<string, { word: string; status: StatusChipStatus }> = {
    running: { word: 'Imaging now', status: 'info' },
    planned: { word: 'Planned', status: 'neutral' },
    suggested: { word: 'Suggested', status: 'neutral' },
    complete: { word: 'Complete', status: 'ok' },
    incomplete: { word: 'Incomplete', status: 'warning' },
};

/** How the library's reason starts when every picture is taken but not all are in the library. */
const WAITING_FOR_DOWNLOAD = 'Waiting for download';

/**
 * Turns the library's status of an observation into the word and chip look to show.
 * @param observation The observation.
 * @return The word and the chip status; an unknown status is shown as given.
 */
export function statusDisplay(
    observation: Pick<Observation, 'status' | 'reason'>
): { word: string; status: StatusChipStatus } {
    const { status, reason } = observation;
    if (status === 'planned' && reason?.startsWith(WAITING_FOR_DOWNLOAD)) {
        return { word: WAITING_FOR_DOWNLOAD, status: 'info' };
    }
    return STATUS_DISPLAY[status] ?? { word: status, status: 'neutral' };
}

/**
 * Counts the planned pictures of the sky, and how many of them are there.
 * @param observation The observation.
 * @return The two counts. Calibration exposures are left out, because they never join the target.
 */
export function pictureCounts(observation: Observation): { captured: number; requested: number } {
    const requested = (observation.plan?.exposures ?? [])
        .filter((row) => row.frameType === FrameType.LIGHT)
        .reduce((total, row) => total + row.count, 0);
    const captured = Math.round((observation.captured?.planned_fraction ?? 0) * requested);
    return { captured, requested };
}

/**
 * Says whether an observation's plan is fixed. Once there are pictures, a changed plan would move them
 * to another observation of the same target.
 * @param observation The observation.
 * @return True when the plan can no longer be changed.
 */
export function isPlanFixed(observation: Observation): boolean {
    return !!observation.captured || observation.status === 'running' || !!observation.reason?.startsWith(WAITING_FOR_DOWNLOAD);
}

/**
 * Formats the time of the progress read for the strip header, as local clock time.
 * @param readAt When the package was read, in milliseconds since 1970. 0 when it was not read yet.
 * @return Text such as "22:41", or null when it was not read yet.
 */
export function formatAsOfTime(readAt: number | undefined): string | null {
    if (!readAt) return null;
    return new Date(readAt).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
}
