/**
 * @file PerformancePanel.tsx
 * @description How well the equipment did over a whole night: tonight so far while the view is Live, else the
 * night picked in this panel's title bar. That pick sets what the whole Observatory Manager shows. Each number is the backend's own, and so is the Good or High beside the guiding error: the
 * total of both axes, live while the telescope guides. Lost frames are marked against `performance:get_limits`.
 * While tonight has no numbers yet, the newest night that has some is shown, with its date. The last six
 * lines say how the telescope computer and its power did, from what was copied from it.
 */

import React from 'react';
import { useQuery } from '@tanstack/react-query';
import { EmptyState } from '../../common/components/EmptyState';
import { SectionPanel } from '../../common/components/SectionPanel';
import { SessionPicker } from '../../common/components/SessionPicker';
import { Skeleton } from '../../common/components/Skeleton';
import { StatusChip } from '../../common/components/StatusChip';
import { useAstrometrics } from '../../common/context/AstrometricsContext';
import { useIsDisplayActive } from '../../common/context/DisplayActiveContext';
import { qualityQueryKeys } from '../../common/queries/qualityQueryKeys';
import { callBackend } from '../../common/services/backendApi';
import type { HealthEvent, NightPerformance } from '../../common/types/backendTypes';
import { formatClockTime } from '../../common/utils/clockTime';
import { nightPerformanceQuery } from '../hooks/nightPerformanceQuery';
import type { ObservatoryNightPicker } from '../hooks/useObservatoryNightPicker';
import { useObservatoryNight } from '../ObservatoryNightContext';
import { useGuidingUpdatedRefresh } from './useGuidingUpdatedRefresh';

/** How often tonight's numbers are read again, in milliseconds. */
const TONIGHT_POLL_INTERVAL_MS = 60_000;

/**
 * The temperature from which a Raspberry Pi slows its processor down, in °C (Raspberry Pi documentation,
 * "Frequency management and thermal control").
 */
const COMPUTER_SLOWS_FROM_C = 80;

/** The names of the programs and computers that a restart line can name. */
const RESTARTED: Partial<Record<HealthEvent['kind'], string>> = {
    computer_restart: 'Computer', kstars_restart: 'KStars', phd2_restart: 'PHD2',
};

/** An observing night runs from noon to noon, so the morning still belongs to the night before. */
const HOURS_FROM_MIDNIGHT_TO_NOON = 12;

/**
 * Gives the id of the night that a moment belongs to.
 * @param now The moment.
 * @return The night's date, such as "2026-12-23".
 */
export function observingNightId(now: Date): string {
    const noonBased = new Date(now);
    noonBased.setHours(noonBased.getHours() - HOURS_FROM_MIDNIGHT_TO_NOON);
    const twoDigits = (value: number) => String(value).padStart(2, '0');
    return `${noonBased.getFullYear()}-${twoDigits(noonBased.getMonth() + 1)}-${twoDigits(noonBased.getDate())}`;
}

/**
 * Formats a length of time.
 * @param seconds The time in seconds.
 * @return For example "5 h 15 min" or "20 min".
 */
export function formatDuration(seconds: number): string {
    const minutes = Math.round(seconds / 60);
    return minutes < 60 ? `${minutes} min` : `${Math.floor(minutes / 60)} h ${minutes % 60} min`;
}

/** One line of the panel. */
interface PerformanceLine {
    label: string;
    value: number | null | undefined;
    format: (value: number) => string;
    /** "good" or "high", or nothing when there is no limit to judge against. */
    level?: string | null;
    /** True when the value is something to look at, which shows it in the warning color. */
    warns?: boolean;
}

/**
 * Writes one line of things that went wrong in a night.
 * @param events The events of the line, oldest first.
 * @param nameOf What an event is about, when the line names it.
 * @return For example "None", "2 times, first 2:14 AM" or "Guide camera, 11:32 PM".
 */
export function describeEvents(events: HealthEvent[], nameOf?: (event: HealthEvent) => string): string {
    if (events.length === 0) return 'None';
    const [first] = events;
    const what = [nameOf?.(first), formatClockTime(first.time)].filter(Boolean).join(', ');
    if (events.length > 1) return `${events.length} times, first ${what}`;
    return nameOf ? what : `1 time, ${what}`;
}

/**
 * Makes the lines about the telescope computer and its power.
 * @param health The night's record, or nothing when none was read.
 * @return The six lines; a value that was not read is empty.
 */
function healthLines(health: NightPerformance['health']): PerformanceLine[] {
    /** A line that lists events of some kinds; empty when the computer's log was not read. */
    const listed = (label: string, kinds: HealthEvent['kind'][], nameOf?: (event: HealthEvent) => string): PerformanceLine => {
        const events = health?.events?.filter((event) => kinds.includes(event.kind));
        return { label, value: events?.length, format: () => describeEvents(events ?? [], nameOf), warns: !!events?.length };
    };
    const temperature = health?.highest_temperature_c;
    const isHot = temperature != null && temperature >= COMPUTER_SLOWS_FROM_C;
    return [
        { label: 'Battery, lowest', value: health?.lowest_voltage_v, format: (value) => `${value.toFixed(1)} V` },
        { label: 'Energy used', value: health?.energy_used_wh, format: (value) => `${Math.round(value)} Wh` },
        {
            label: 'Computer temperature, highest', value: temperature, format: (value) => `${value.toFixed(1)} °C`,
            level: isHot ? 'high' : 'good', warns: isHot,
        },
        listed('Low voltage', ['low_voltage']),
        listed('Devices dropped out', ['device_lost'], (event) => event.device ?? 'Unknown device'),
        listed('Restarts', ['computer_restart', 'kstars_restart', 'phd2_restart'], (event) => RESTARTED[event.kind] ?? ''),
    ];
}

/**
 * Tells whether a night has at least one of the numbers the panel shows.
 * @param night The night, or nothing when none is recorded.
 * @return True when there is a number to show.
 */
function hasNumbers(night: NightPerformance | null | undefined): boolean {
    return !!night && [
        night.guiding_rms_arcsec, night.guiding_lost_fraction, night.tracking_drift_arcsec_per_min,
        night.polar_alignment_error_arcmin, night.focus_change_c, night.time_lost_s,
    ].some((value) => value != null);
}

/**
 * Shows the night picker and how the equipment did on the picked night.
 * @param props The night picker's choices, pick and setter.
 * @return The panel.
 */
export const PerformancePanel: React.FC<{ nightPicker: ObservatoryNightPicker }> = ({ nightPicker }) => {
    const { liveOnlyReason, isLive, nightId } = useObservatoryNight();
    const isDisplayActive = useIsDisplayActive();
    const { telescope } = useAstrometrics();
    const shownNight = nightId ?? observingNightId(new Date());
    const night = useQuery({
        ...nightPerformanceQuery(shownNight),
        refetchInterval: isLive && isDisplayActive ? TONIGHT_POLL_INTERVAL_MS : false,
    });
    const limits = useQuery({
        queryKey: ['equipmentLimits'],
        queryFn: () => callBackend('performance:get_limits', {}),
        retry: false,
        staleTime: Infinity,
    });
    useGuidingUpdatedRefresh([qualityQueryKeys.nightPerformance(shownNight)]);

    // Before the first numbers of tonight, the last night that has some says how the equipment is doing.
    const lastNight = isLive && night.isSuccess && !hasNumbers(night.data)
        ? nightPicker.nights?.find((entry) => entry.night !== shownNight && hasNumbers(entry))
        : undefined;
    const shown = lastNight ?? night.data;

    let body: React.ReactNode;
    if (night.isPending) {
        body = <Skeleton variant="keyValue" count={12} label="Loading the performance of this night" />;
    } else if (night.isError) {
        body = <EmptyState variant="error" message="Could not load this night." />;
    } else if (!shown) {
        body = <EmptyState message={isLive ? 'Nothing recorded yet tonight.' : 'Nothing is recorded for this night.'} />;
    } else {
        // While the telescope guides, the live view shows the guiding now; else the shown night's.
        const guiding = isLive && telescope?.guiding_rms_total != null ? telescope : shown;
        /** Judges a number against a limit, when there are both. */
        const judged = (value: number | null | undefined, limit: number | null | undefined) =>
            value == null || limit == null ? null : value > limit ? 'high' : 'good';
        const lines: PerformanceLine[] = [
            { label: 'Guiding error', value: guiding.guiding_rms_total, format: (value) => `${value.toFixed(2)}″`, level: guiding.guiding_level },
            { label: 'Guiding frames lost', value: shown.guiding_lost_fraction, format: (value) => `${(value * 100).toFixed(1)}%`, level: judged(shown.guiding_lost_fraction, limits.data?.guiding_lost_fraction) },
            { label: 'Tracking drift', value: shown.tracking_drift_arcsec_per_min, format: (value) => `${value.toFixed(2)}″/min` },
            { label: 'Polar alignment error', value: shown.polar_alignment_error_arcmin, format: (value) => `${value.toFixed(1)}′` },
            { label: 'Temperature change since focus', value: shown.focus_change_c, format: (value) => `${value.toFixed(1)} °C` },
            { label: 'Time not imaging', value: shown.time_lost_s, format: formatDuration },
            ...healthLines(shown.health),
        ];
        body = (
            <dl className="performance-list">
                {lines.map(({ label, value, format, level, warns }) => (
                    <div key={label} className="performance-list__line">
                        <dt>{label}</dt>
                        <dd>
                            {value != null && level && (
                                <StatusChip status={level === 'high' ? 'warning' : 'ok'} label={level === 'high' ? 'High' : 'Good'} />
                            )}
                            <span className={warns ? 'performance-list__value performance-list__value--warning' : 'performance-list__value'}>
                                {value == null ? '—' : format(value)}
                            </span>
                        </dd>
                    </div>
                ))}
            </dl>
        );
    }
    return (
        <SectionPanel
            title="Performance"
            className="flex-auto"
            headerContent={(
                <SessionPicker
                    label="Night"
                    options={nightPicker.options}
                    selectedId={nightPicker.selectedId}
                    onSelect={nightPicker.select}
                    size="compact"
                />
            )}
        >
            {/* A status region that is always present, so a screen reader announces the text when it appears. */}
            <div role="status" className="observatory-night-banner" data-testid="night-banner">
                {lastNight ? `Last recorded night: ${lastNight.night}` : liveOnlyReason}
            </div>
            {body}
        </SectionPanel>
    );
};
