/**
 * @file PerformancePanel.tsx
 * @description How well the equipment did over a whole night: tonight so far while the view is Live, else the
 * night picked at the top left. Each number is the backend's own. Guiding is marked Good or High against what
 * this equipment can take (`performance:get_limits`); the other numbers have no limit to be marked against.
 */

import React from 'react';
import { useQuery } from '@tanstack/react-query';
import { EmptyState } from '../../common/components/EmptyState';
import { SectionPanel } from '../../common/components/SectionPanel';
import { Skeleton } from '../../common/components/Skeleton';
import { StatusChip } from '../../common/components/StatusChip';
import { useIsDisplayActive } from '../../common/context/DisplayActiveContext';
import { qualityQueryKeys } from '../../common/queries/qualityQueryKeys';
import { callBackend } from '../../common/services/backendApi';
import { nightPerformanceQuery } from '../hooks/nightPerformanceQuery';
import { useObservatoryNight } from '../ObservatoryNightContext';
import { useGuidingUpdatedRefresh } from './useGuidingUpdatedRefresh';

/** How often tonight's numbers are read again, in milliseconds. */
const TONIGHT_POLL_INTERVAL_MS = 60_000;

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
    /** The most this equipment can take. Left out when there is none. */
    limit?: number | null;
}

/**
 * Shows how the equipment did on the picked night.
 * @return The panel.
 */
export const PerformancePanel: React.FC = () => {
    const { isLive, nightId } = useObservatoryNight();
    const isDisplayActive = useIsDisplayActive();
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

    let body: React.ReactNode;
    if (night.isPending) {
        body = <Skeleton variant="keyValue" count={6} label="Loading the performance of this night" />;
    } else if (night.isError) {
        body = <EmptyState variant="error" message="Could not load this night." />;
    } else if (!night.data) {
        body = <EmptyState message={isLive ? 'Nothing recorded yet tonight.' : 'Nothing is recorded for this night.'} />;
    } else {
        const lines: PerformanceLine[] = [
            { label: 'Guiding error', value: night.data.guiding_rms_arcsec, format: (value) => `${value.toFixed(2)}″`, limit: limits.data?.guiding_rms_arcsec },
            { label: 'Guiding frames lost', value: night.data.guiding_lost_fraction, format: (value) => `${(value * 100).toFixed(1)}%`, limit: limits.data?.guiding_lost_fraction },
            { label: 'Tracking drift', value: night.data.tracking_drift_arcsec_per_min, format: (value) => `${value.toFixed(2)}″/min` },
            { label: 'Polar alignment error', value: night.data.polar_alignment_error_arcmin, format: (value) => `${value.toFixed(1)}′` },
            { label: 'Temperature change since focus', value: night.data.focus_change_c, format: (value) => `${value.toFixed(1)} °C` },
            { label: 'Time not imaging', value: night.data.time_lost_s, format: formatDuration },
        ];
        body = (
            <dl className="performance-list">
                {lines.map(({ label, value, format, limit }) => (
                    <div key={label} className="performance-list__line">
                        <dt>{label}</dt>
                        <dd>
                            {value != null && limit != null && (
                                <StatusChip status={value > limit ? 'warning' : 'ok'} label={value > limit ? 'High' : 'Good'} />
                            )}
                            <span className="performance-list__value">{value == null ? '—' : format(value)}</span>
                        </dd>
                    </div>
                ))}
            </dl>
        );
    }
    return <SectionPanel title="Performance" className="flex-fill">{body}</SectionPanel>;
};
