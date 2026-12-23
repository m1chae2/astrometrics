/**
 * Description: Summary of one past night of guiding.
 * Reads how the equipment did that night (`performance:get`) and shows the guiding part of it: the
 * error per axis, lost frames, excursions, the night's notes, and a table of its guiding runs. It
 * shows the numbers the backend returns and adds no limits of its own.
 */

import React from 'react';
import { useQuery } from '@tanstack/react-query';
import { qualityQueryKeys } from '../../common/queries/qualityQueryKeys';
import { useGuidingUpdatedRefresh } from './useGuidingUpdatedRefresh';
import { EmptyState } from '../../common/components/EmptyState';
import type { GuidingRun } from '../../common/types/backendTypes';
import { nightPerformanceQuery } from '../hooks/nightPerformanceQuery';

import { Skeleton } from '../../common/components/Skeleton';
export interface GuidingNightSummaryViewProps {
    /** The night to show, such as "2026-09-24". */
    nightId: string;
}

/**
 * Formats a number with a fixed count of decimals, or a dash when there is none.
 *
 * @param value The number, or null or undefined when unknown.
 * @param decimals How many decimals to show.
 * @returns The text.
 */
const formatNumber = (value: number | null | undefined, decimals: number): string =>
    value == null ? '-' : value.toFixed(decimals);

/**
 * Formats a fraction (0.05) as a percent ("5.0%"), or a dash when unknown.
 *
 * @param fraction The fraction, or null or undefined when unknown.
 * @returns The text.
 */
const formatPercent = (fraction: number | null | undefined): string =>
    fraction == null ? '-' : `${(fraction * 100).toFixed(1)}%`;

/**
 * Formats the length of a run as minutes.
 *
 * @param run The guiding run.
 * @returns The text, such as "42 min", or a dash when the log does not say when the run ended.
 */
const formatLength = (run: GuidingRun): string =>
    run.ended_at == null ? '-' : `${Math.round((Date.parse(run.ended_at) - Date.parse(run.started_at)) / 60000)} min`;

/**
 * Formats the start of a run as local clock time.
 *
 * @param startedAt The start time (ISO 8601 text).
 * @returns The local time, such as "21:05".
 */
const formatStartTime = (startedAt: string): string =>
    new Date(startedAt).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hour12: false });

/**
 * Shows the guiding summary of one past night, or why it cannot.
 *
 * @param props The night to show.
 * @returns The summary, or a loading, error or "not available" message.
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
    const runs = night?.guiding_runs ?? [];
    if (!night || (runs.length === 0 && night.guiding_rms_arcsec == null)) {
        return <EmptyState message="No guiding is recorded for this night." />;
    }
    const notes = night.notes ?? [];

    return (
        <div className="guiding-night">
            <dl className="guiding-night__numbers">
                <div><dt>RMS error per axis</dt><dd>{formatNumber(night.guiding_rms_arcsec, 2)} arcsec</dd></div>
                <div><dt>Lost guide frames</dt><dd>{formatPercent(night.guiding_lost_fraction)}</dd></div>
                <div><dt>Large excursions</dt><dd>{night.guiding_excursions ?? '-'}</dd></div>
            </dl>
            {notes.length > 0 && (
                <ul className="guiding-night__statements" aria-label="Notes about this night">
                    {notes.map((note) => <li key={note}>{note}</li>)}
                </ul>
            )}
            {runs.length > 0 && (
                <table className="guiding-night__runs">
                    <caption className="guiding-night__caption">Guiding runs</caption>
                    <thead>
                        <tr>
                            <th scope="col">Start</th>
                            <th scope="col">Length</th>
                            <th scope="col">RMS (arcsec)</th>
                            <th scope="col">Altitude</th>
                            <th scope="col">Pier side</th>
                        </tr>
                    </thead>
                    <tbody>
                        {runs.map((run) => (
                            <tr key={run.id}>
                                <td>{formatStartTime(run.started_at)}</td>
                                <td>{formatLength(run)}</td>
                                <td>{formatNumber(run.guiding_rms_arcsec, 2)}</td>
                                <td>{run.altitude_deg == null ? '-' : `${run.altitude_deg.toFixed(0)}°`}</td>
                                <td>{run.pier_side ?? '-'}</td>
                            </tr>
                        ))}
                    </tbody>
                </table>
            )}
        </div>
    );
};
