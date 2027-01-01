/**
 * @file observationModel.ts
 * @description Small display helpers for observations in the Observation Manager: the confidence
 * and status words, the conversion between the Image Planner's labels and the plan's frame types, the
 * time a target can be observed, and the counts on a card. These functions only format or reshape values; they never rank, group or
 * decide anything (the library does that).
 */
import { BackendError } from '../common/services/backendError';
import { SuggestionRefreshCounts } from '../common/queries/observationQueryKeys';
import {
    CapturedFrames, DarkRow, DitherConfig, ExposureRequest, FilterType, FrameType, ObjectVisibility, Observation,
    ObservationChip,
} from '../common/types/backendTypes';
import { ObservableFields, observableText } from '../common/utils/observableText';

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
        everyN: dither?.every_n_frames ?? 1,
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

/**
 * Writes the words of the chip the backend picked, with its time as local clock time.
 * @param chip The chip.
 * @return Such as "Too low" or "Sets at 9:20 PM".
 */
export function chipText(chip: ObservationChip): string {
    return chip.at_utc ? `${chip.label} ${clockTime(chip.at_utc)}` : chip.label;
}

/**
 * Gives the planned pictures of the sky, and how many of them are there, as the library counts them.
 * Calibration exposures are left out, because they never join the target.
 * @param observation The observation.
 * @return The two counts.
 */
export function pictureCounts(observation: Observation): { captured: number; requested: number } {
    const requested = observation.light_frames ?? 0;
    // Null means nothing is left to take: every picture is there.
    const captured = observation.remaining === null ? requested : observation.light_frames_taken ?? 0;
    return { captured, requested };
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
 * Writes when a target can be observed. A backend that says when in the night it can be is followed
 * (see `observableText`). An older one gives only when a target that is up now sets, as a UTC time of
 * day; it is shown as local clock time.
 * @param target The library's answer for the target, or undefined when it listed none.
 * @param now The time now.
 * @return Text such as "Until 8:04 PM", "Sets 10:39 PM" or "Below horizon", or null when not known.
 */
export function setTimeText(
    target: (ObjectVisibility & ObservableFields) | undefined, now: Date
): string | null {
    if (!target) return 'Below horizon';
    if (target.observable_kind !== undefined) return observableText(target);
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
 * Says whether an observation plans calibration frames and nothing else. No picture of its target is
 * planned, so it has no card in the Execution Queue: the Calibration card shows its rows.
 * @param observation The observation.
 * @return True when it has rows and none takes pictures of the sky.
 */
export function isCalibrationOnly(observation: Observation): boolean {
    const rows = observation.plan?.exposures ?? [];
    return rows.length > 0 && rows.every((row) => !isLightRow(row));
}

/**
 * Says whether a plan row takes the frames of a line of the Calibration card: its frame type, and the
 * filter of a flat or the exposure of a dark. A flat's exposure and a bias's say nothing.
 */
function isOfKind(row: ExposureRequest, line: DarkRow): boolean {
    const kind = line.frame_type ?? 'DARK';
    if (String(row.frame_type) !== kind) return false;
    if (kind === 'FLAT') return filterLabel(String(row.filter ?? '')) === filterLabel(String(line.filter ?? ''));
    return kind !== 'DARK' || row.exposure_s === line.exposure_s;
}

/** Says whether a plan row takes the frames of one of the night's merged rows, at the same settings. */
function isSameDark(row: ExposureRequest, dark: DarkRow): boolean {
    return isOfKind(row, dark)
        && (row.gain ?? null) === (dark.gain ?? null) && (row.offset ?? null) === (dark.offset ?? null)
        && (row.binning ?? null) === (dark.binning ?? null);
}

/**
 * Finds the plan row behind a row of the Calibration card, so that it can be edited there. An observation
 * that plans only calibration comes first, for it has no card of its own; then the one that asks for the
 * most frames. An observation whose plan is fixed is left out.
 * @param dark One of the night's merged calibration rows.
 * @param observations Tonight's observations.
 * @return The observation and the place of the row in its plan, or null when no such row can change.
 */
export function darkRowSource(
    dark: DarkRow, observations: Observation[]
): { observation: Observation; index: number } | null {
    const found = observations.filter((observation) => !observation.is_plan_fixed).flatMap((observation) => (
        (observation.plan?.exposures ?? []).flatMap((row, index) => (
            isSameDark(row, dark) ? [{ observation, index, count: row.count }] : []
        ))
    ));
    found.sort((first, second) => (
        Number(isCalibrationOnly(second.observation)) - Number(isCalibrationOnly(first.observation))
        || second.count - first.count
    ));
    return found.length > 0 ? { observation: found[0].observation, index: found[0].index } : null;
}

/** Says whether two settings agree: equal, or one of them not named. */
const agrees = (first: number | null | undefined, second: number | null | undefined) => (
    (first ?? null) === null || (second ?? null) === null || first === second
);

/**
 * Says whether a calibration row asks for the frames of one of the night's merged rows: the same frame
 * type, the filter of a flat or the exposure of a dark, and a gain, offset and binning that agree where
 * both name them. The backend merges the night's own rows by this rule.
 * @param row A calibration row of the night's own, or of an observation.
 * @param dark One of the night's merged calibration rows.
 * @return True when the row is part of it.
 */
export function isOfDarkLine(row: ExposureRequest, dark: DarkRow): boolean {
    return isOfKind(row, dark) && agrees(row.gain, dark.gain)
        && agrees(row.offset, dark.offset) && agrees(row.binning, dark.binning);
}

/**
 * Says whether a line of the Darks card is changed among the night's own darks, not in an observation's
 * plan: it has a row there, and no observation that can change asks for more.
 * @param dark One of the night's merged dark rows.
 * @param observations Tonight's observations.
 * @param ownDarks The night's own dark rows.
 * @return True when the line's own rows are the ones to change.
 */
export function isOwnDarkLine(dark: DarkRow, observations: Observation[], ownDarks: ExposureRequest[]): boolean {
    const own = ownDarks.filter((row) => isOfDarkLine(row, dark));
    if (own.length === 0) return false;
    const source = darkRowSource(dark, observations);
    const asked = source ? source.observation.plan?.exposures?.[source.index]?.count ?? 0 : 0;
    return Math.max(...own.map((row) => row.count)) >= asked;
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

/**
 * Writes a moment as local clock time, such as "9:10 PM".
 * @param iso The moment, as the backend sends it.
 * @return The time.
 */
export function clockTime(iso: string): string {
    return new Date(iso).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
}

/**
 * Writes when a target runs, such as "9:10 – 9:36 PM". The first AM or PM is left out when both are
 * the same.
 * @param startIso The expected start.
 * @param endIso The expected end.
 * @return The range.
 */
export function timeRangeText(startIso: string, endIso: string): string {
    const start = clockTime(startIso);
    const end = clockTime(endIso);
    const halfOfDay = /\s?[AP]\.?M\.?$/i;
    const same = end.match(halfOfDay)?.[0];
    return `${same && start.endsWith(same) ? start.slice(0, -same.length) : start} – ${end}`;
}

/** Says whether a row takes pictures of the sky; a row with no type does. */
const isLightRow = (row: ExposureRequest) => (row.frame_type ?? FrameType.LIGHT) === FrameType.LIGHT;

/**
 * Adds up the time the planned pictures of the sky expose.
 * @param exposures The plan's rows.
 * @return The seconds.
 */
export function lightSeconds(exposures: ExposureRequest[] | undefined): number {
    return (exposures ?? []).filter(isLightRow)
        .reduce((total, row) => total + row.count * (row.exposure_s ?? 0), 0);
}

/** The most lines a card writes out; with more rows, the last line counts the rest. */
export const MOST_ROWS = 6;

/**
 * Picks the rows a card writes out: all of them, or with more than {@link MOST_ROWS} one fewer, which
 * leaves the last line for their count.
 * @param rows The rows.
 * @return The rows written out.
 */
export function shownRows<Row>(rows: Row[]): Row[] {
    return rows.length > MOST_ROWS ? rows.slice(0, MOST_ROWS - 1) : rows;
}

/**
 * Writes one merged calibration row, such as "20 × 300 s Dark", "30 × L Flat" or "30 × Bias".
 * @param row The row.
 * @return The line.
 */
function calibrationLine(row: DarkRow): string {
    if (row.frame_type === 'BIAS') return `${row.count} × Bias`;
    if (row.frame_type !== 'FLAT') return `${row.count} × ${row.exposure_s} s Dark`;
    const filter = String(row.filter ?? FilterType.NONE);
    return `${row.count} × ${filter === FilterType.NONE ? '' : `${filterLabel(filter)} `}Flat`;
}

/**
 * Writes the merged rows for the Calibration card, one line a row.
 * @param rows The night's calibration rows, as the backend merges them.
 * @return The lines.
 */
export function darkLines(rows: DarkRow[]): string[] {
    const lines = shownRows(rows).map(calibrationLine);
    if (rows.length > lines.length) lines.push(`+${rows.length - lines.length} more`);
    return lines;
}

/** One exposure row as a line of text, with its place in the plan. */
export interface ExposureLine {
    text: string;
    index: number;
    /** True for a line that cannot be changed while others can. */
    isFixed?: boolean;
}

/**
 * Writes the exposure rows of a plan, such as "5 × 300 s L" or "20 × 300 s Dark". A delay is added
 * only when there is one.
 * @param observation The observation.
 * @param lightsOnly True for the pictures of the sky alone, as a queue card lists them.
 * @return The lines, in plan order.
 */
export function exposureLines(observation: Observation, lightsOnly = false): ExposureLine[] {
    return (observation.plan?.exposures ?? []).flatMap((row, index) => {
        if (lightsOnly && !isLightRow(row)) return [];
        const kind = isLightRow(row) ? filterLabel(String(row.filter ?? '')) : labelFromFrameType(row.frame_type!);
        const delay = row.delay_s ? `, ${row.delay_s} s delay` : '';
        const length = row.exposure_s === null ? '' : `${row.exposure_s} s `;
        return [{ text: `${`${row.count} × ${length}${kind}`.trim()}${delay}`, index }];
    });
}

/** Words that a person cannot use: a method's name, or how a request failed underneath. */
const TECHNICAL = /timed out|\b[a-z]+:[a-z_]+|fetch|socket|network|abort/i;

/**
 * Gives the backend's sentence about a refusal, when it is one a person can read.
 * @param error What was thrown.
 * @return The sentence, or null for a technical failure, which the control shows itself.
 */
export function plainMessage(error: unknown): string | null {
    const message = error instanceof Error ? error.message : String(error);
    return TECHNICAL.test(message) ? null : message;
}

/**
 * Says whether a write was refused only because the plan changed since it was read.
 * @param error What was thrown.
 * @return The stored revision when the backend names it, else true; false for any other failure.
 */
export function revisionConflict(error: unknown): number | boolean {
    if (!(error instanceof BackendError) || error.code !== 'conflict') return false;
    const current = error.details.current_revision;
    if (typeof current === 'number') return current;
    return /changed since/i.test(error.message);
}
