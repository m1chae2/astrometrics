/**
 * @file observationModel.ts
 * @description Small display helpers for observations in the Observation Manager: the confidence
 * and status words, the conversion between the Image Planner's labels and the plan's frame types, the
 * time a target can be observed, the guiding word, and the counts and rows on a card. These functions only format or reshape values; they never rank, group or
 * decide anything (the library does that).
 */
import { SuggestionRefreshCounts } from '../common/queries/observationQueryKeys';
import { CapturedFrames, DitherConfig, FrameType, ObjectVisibility, Observation } from '../common/types/backendTypes';
import { AltitudeLimits, observableText } from '../common/utils/observableText';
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

/** One exposure row of an observation that still has time to run. */
export interface UnfinishedRow {
    /** What the row takes, such as "L 30 s" or "Dark 30 s". */
    name: string;
    framesTaken: number;
    framesPlanned: number;
    /** The time the row still needs, in seconds. */
    timeS: number;
}

/**
 * Lists the exposure rows that still have pictures to take or are under way.
 * @param observation The observation.
 * @return The rows in plan order; none when nothing is left or the library did not say.
 */
export function unfinishedRows(observation: Observation): UnfinishedRow[] {
    return (observation.remaining?.exposures ?? []).flatMap((row, index) => {
        if (row.frames_taken >= row.frames_planned && row.time_s <= 0) return [];
        const frameType = observation.plan?.exposures?.[index]?.frameType ?? FrameType.LIGHT;
        const kind = frameType === FrameType.LIGHT ? filterLabel(row.filter) : labelFromFrameType(frameType);
        return [{
            name: `${kind} ${row.exposure_s} s`,
            framesTaken: row.frames_taken,
            framesPlanned: row.frames_planned,
            timeS: row.time_s,
        }];
    });
}

/** The guiding now. */
export interface GuidingNow {
    /** The total error in arcseconds, both axes together, the same number as GUIDE in the status header. */
    errorArcsec: number;
    /** The backend's judgment, or null when no limit is known. */
    level: string | null;
}

/** The word and chip look shown for each status of an observation. */
const STATUS_DISPLAY: Record<string, { word: string; status: StatusChipStatus }> = {
    running: { word: 'Running', status: 'info' },
    planned: { word: 'Planned', status: 'neutral' },
    suggested: { word: 'Suggested', status: 'info' },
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
    observation: Pick<Observation, 'status' | 'reason' | 'left_out_label'>
): { word: string; status: StatusChipStatus } {
    const { status, reason, left_out_label: leftOut } = observation;
    // Why the night left it behind says more than "Incomplete". Skipping was your choice.
    if (leftOut) return { word: leftOut, status: leftOut === 'Skipped' ? 'neutral' : 'warning' };
    if (status === 'planned' && reason?.startsWith(WAITING_FOR_DOWNLOAD)) {
        return { word: WAITING_FOR_DOWNLOAD, status: 'info' };
    }
    return STATUS_DISPLAY[status] ?? { word: status, status: 'neutral' };
}

/**
 * Counts the planned pictures of the sky, and how many of them are there. The library's count of
 * what is left includes pictures taken but not downloaded yet, so it is used when it is sent.
 * @param observation The observation.
 * @return The two counts. Calibration exposures are left out, because they never join the target.
 */
export function pictureCounts(observation: Observation): { captured: number; requested: number } {
    const { remaining } = observation;
    if (remaining) {
        // The rows are in plan order, so the plan tells which of them are pictures of the sky.
        const lightRows = remaining.exposures.filter(
            (_, index) => (observation.plan?.exposures?.[index]?.frameType ?? FrameType.LIGHT) === FrameType.LIGHT
        );
        return {
            captured: lightRows.reduce((total, row) => total + Math.min(row.frames_taken, row.frames_planned), 0),
            requested: lightRows.reduce((total, row) => total + row.frames_planned, 0),
        };
    }
    const requested = (observation.plan?.exposures ?? [])
        .filter((row) => row.frameType === FrameType.LIGHT)
        .reduce((total, row) => total + row.count, 0);
    // Null means nothing is left to take. An older backend leaves the field out.
    if (remaining === null) return { captured: requested, requested };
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
 * Turns a target name into the form used to match it: case, spaces and underscores do not count.
 * @param name A target name, such as "M_31" or "m 31".
 * @return The name in that form, such as "m31".
 */
export function targetKey(name: string): string {
    return name.toLowerCase().replace(/[\s_]/g, '');
}

/**
 * Writes when a target can be observed. A backend that says when the target is within the
 * telescope's altitude limits is followed (see `observableText`). An older one gives only when a
 * target that is up now sets, as a UTC time of day; it is shown as local clock time.
 * @param target The library's answer for the target, or undefined when it listed none.
 * @param limits The telescope's altitude limits, or null when they are not known.
 * @param now The time now.
 * @return Text such as "Until 2:50 AM", "Sets 10:39 PM" or "Below horizon", or null when not known.
 */
export function setTimeText(
    target: ObjectVisibility | undefined, limits: AltitudeLimits | null, now: Date
): string | null {
    if (!target) return 'Below horizon';
    if (target.observable_from !== undefined) return observableText(target, limits);
    if (target.set_utc === 'Circumpolar') return 'Up all night';
    const setsAt = nextSetTime(target.set_utc, now);
    return setsAt === null ? null : `Sets ${formatAsOfTime(setsAt)}`;
}

/**
 * Finds the next moment a target sets.
 * @param setUtc The setting time the library gives ("HH:MM:SS" in UTC).
 * @param now The time now.
 * @return Milliseconds since 1970, or null when the value is not a time of day.
 */
export function nextSetTime(setUtc: string, now: Date): number | null {
    const parts = /^(\d{2}):(\d{2}):(\d{2})$/.exec(setUtc);
    if (!parts) return null;
    const [, hours, minutes, seconds] = parts.map(Number);
    let setsAt = Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate(), hours, minutes, seconds);
    if (setsAt <= now.getTime()) setsAt += 24 * 60 * 60 * 1000;
    return setsAt;
}

/**
 * Writes how many pictures an observation has, and how many of them were set aside.
 * @param captured What was taken. `frame_count` includes the pictures set aside.
 * @return Text such as "121 frames, 1 set aside".
 */
export function capturedFramesText(captured: CapturedFrames): string {
    const frames = `${captured.frame_count} ${captured.frame_count === 1 ? 'frame' : 'frames'}`;
    return captured.frames_excluded > 0 ? `${frames}, ${captured.frames_excluded} set aside` : frames;
}

/**
 * Says whether an observation has any exposure to take.
 * @param observation The observation.
 * @return True when its plan has at least one exposure row.
 */
export function hasExposures(observation: Observation): boolean {
    return !!observation.plan?.exposures?.length;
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
