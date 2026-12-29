/**
 * Description: One past night of guiding as a chart. Each guiding run is a bar from its start to its end,
 * as tall as its total error on both axes, under a dashed line at the limit. A bar is a button: it fills
 * the line under the chart. The colors follow the backend's judgment; this file compares nothing itself.
 */

import React, { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { qualityQueryKeys } from '../../common/queries/qualityQueryKeys';
import { useGuidingUpdatedRefresh } from './useGuidingUpdatedRefresh';
import { Button } from '../../common/components/Button';
import { EmptyState } from '../../common/components/EmptyState';
import type { GuidingRun } from '../../common/types/backendTypes';
import { nightPerformanceQuery } from '../hooks/nightPerformanceQuery';

import { Skeleton } from '../../common/components/Skeleton';
export interface GuidingNightSummaryViewProps {
    /** The night to show, such as "2026-09-24". */
    nightId: string;
}

/** A run with what the newer backend adds to it. Until it restarts these are missing. */
type ChartRun = GuidingRun & {
    /** Typical error of both axes together, in arcseconds. */
    guiding_rms_total?: number | null;
    /** "good" or "high", as the backend judges it. */
    guiding_level?: string | null;
    target_id?: string | null;
};

/** Shown for a value that is not known. */
const UNKNOWN = '—';

/** Room kept above the tallest bar or the limit, as a share of it. */
const HEADROOM = 1.2;

/**
 * Writes an error in arcseconds.
 * @param value The value.
 * @return Such as `1.77″`, or a dash.
 */
const arcsec = (value: number | null | undefined): string => (value == null ? UNKNOWN : `${value.toFixed(2)}″`);

/**
 * Writes a time of day as the rest of the app does.
 * @param at Milliseconds since 1970.
 * @return Such as `10:07 PM`.
 */
const clock = (at: number): string => new Date(at).toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' });

/**
 * Names a night.
 * @param nightId The night, such as "2026-12-25".
 * @return The panel's title, such as "Guiding, night of Dec 25".
 */
export function nightTitle(nightId: string): string {
    const [year, month, day] = nightId.split('-').map(Number);
    if (!year || !month || !day) return `Guiding, night of ${nightId}`;
    const date = new Date(year, month - 1, day).toLocaleDateString('en-US', { month: 'short', day: 'numeric' });
    return `Guiding, night of ${date}`;
}

/**
 * The night's own numbers, for the panel's title bar: its total error of the limit, and the frames lost.
 * @param props The night.
 * @return The numbers, or nothing while none is known.
 */
export const GuidingNightFigures: React.FC<GuidingNightSummaryViewProps> = ({ nightId }) => {
    const { data: night } = useQuery(nightPerformanceQuery(nightId));
    const parts: string[] = [];
    if (night?.guiding_rms_total != null) {
        const limit = night.guiding_limit_arcsec != null ? ` of ${arcsec(night.guiding_limit_arcsec)}` : '';
        parts.push(`${arcsec(night.guiding_rms_total)}${limit}`);
    }
    if (night?.guiding_lost_fraction != null) parts.push(`${Math.round(night.guiding_lost_fraction * 100)}% lost`);
    return parts.length === 0 ? null : <span className="guiding-night__figures">{parts.join(', ')}</span>;
};

/**
 * The chart and the line about the picked run.
 * @param props The night's runs, oldest first or not, and its limit.
 * @return The chart.
 */
const NightChart: React.FC<{ runs: ChartRun[]; limit: number | null }> = ({ runs, limit }) => {
    // The worst run is picked until the user picks another.
    const [picked, setPicked] = useState<string | null>(null);
    const worst = runs.reduce((a, b) => ((b.guiding_rms_total ?? -1) > (a.guiding_rms_total ?? -1) ? b : a));
    const chosen = runs.find((run) => run.id === picked) ?? worst;

    const startOf = (run: ChartRun) => Date.parse(run.started_at);
    const endOf = (run: ChartRun) => (run.ended_at == null ? startOf(run) : Date.parse(run.ended_at));
    const first = Math.min(...runs.map(startOf));
    const last = Math.max(...runs.map(endOf));
    const span = Math.max(last - first, 1);
    // The limit is only drawn beside totals of both axes, which are what it is a limit for.
    const hasTotals = runs.some((run) => run.guiding_rms_total != null);
    const line = hasTotals ? limit : null;
    const top = HEADROOM * Math.max(line ?? 0, ...runs.map((run) => run.guiding_rms_total ?? 0)) || 1;

    return (
        <>
            <div className="guiding-night__chart">
                {line != null && (
                    <div className="guiding-night__limit" style={{ bottom: `${(line / top) * 100}%` }}>
                        <span>{arcsec(line)}</span>
                    </div>
                )}
                {runs.map((run) => (
                    <Button
                        key={run.id}
                        variant="ghost"
                        className="guiding-night__run"
                        aria-label={`${clock(startOf(run))}, ${arcsec(run.guiding_rms_total)}`}
                        pressed={run.id === chosen.id}
                        onClick={() => setPicked(run.id)}
                        style={{
                            // A run at the very end still has its whole bar inside the chart.
                            left: `min(${((startOf(run) - first) / span) * 100}%, 100% - var(--guiding-run-min-width))`,
                            width: `${((endOf(run) - startOf(run)) / span) * 100}%`,
                        }}
                    >
                        <span
                            className={`guiding-night__bar${run.guiding_level === 'high' ? ' guiding-night__bar--high' : ''}`}
                            style={{ height: `${((run.guiding_rms_total ?? 0) / top) * 100}%` }}
                        />
                    </Button>
                ))}
            </div>
            <div className="guiding-night__times" aria-hidden="true">
                <span>{clock(first)}</span>
                <span>{clock(last)}</span>
            </div>
            <dl className="guiding-night__picked" aria-live="polite">
                <div><dt>Time</dt><dd>{clock(startOf(chosen))}</dd></div>
                <div><dt>Target</dt><dd>{chosen.target_id?.replace(/_/g, ' ') ?? UNKNOWN}</dd></div>
                <div><dt>Error</dt><dd>{arcsec(chosen.guiding_rms_total)}</dd></div>
                <div><dt>Altitude</dt><dd>{chosen.altitude_deg == null ? UNKNOWN : `${chosen.altitude_deg.toFixed(0)}°`}</dd></div>
                <div><dt>Pier side</dt><dd>{chosen.pier_side ?? UNKNOWN}</dd></div>
            </dl>
        </>
    );
};

/**
 * Shows the guiding of one past night, or why it cannot.
 *
 * @param props The night to show.
 * @returns The chart, or a loading, error or "not available" message.
 */
export const GuidingNightSummaryView: React.FC<GuidingNightSummaryViewProps> = ({ nightId }) => {
    const nightQuery = useQuery(nightPerformanceQuery(nightId));

    useGuidingUpdatedRefresh([qualityQueryKeys.nightPerformance(nightId)]);

    if (nightQuery.isLoading) {
        return <Skeleton variant="keyValue" count={4} label="Loading guiding for this night" />;
    }
    if (nightQuery.isError) {
        return <EmptyState variant="error" message="Could not load the guiding for this night." />;
    }
    const night = nightQuery.data;
    const runs: ChartRun[] = night?.guiding_runs ?? [];
    if (!night || runs.length === 0) {
        return <EmptyState message="No guiding is recorded for this night." />;
    }

    return (
        <div className="guiding-night">
            <NightChart key={nightId} runs={runs} limit={night.guiding_limit_arcsec ?? null} />
        </div>
    );
};
