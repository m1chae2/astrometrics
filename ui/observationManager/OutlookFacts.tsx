/**
 * @file OutlookFacts.tsx
 * @description What the exposures of the opened observation would add to its target, under their table:
 * the time the stack holds, the time it would hold, and how much less noise it would have. The backend
 * works the numbers out; a phone shows the same.
 */
import React from 'react';
import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { callBackend } from '../common/services/backendApi';
import type { ExposureRequest, OutlookLine } from '../common/types/backendTypes';
import { formatTotalTime } from './ImagingCard';
import { filterLabel } from './observationModel';

/** Writes the result of one line, or null where none is said. */
export function resultText(line: OutlookLine): string | null {
    if (line.result === 'first') return 'First pictures';
    if (line.result === 'under') return `Under ${line.high}% less noise`;
    if (line.result === 'range') return `${line.low}–${line.high}% less noise`;
    return null;
}

interface Props {
    observationId: string;
    /** The rows as shown now. */
    exposures: ExposureRequest[];
}

/**
 * Shows the facts.
 * @param props See {@link Props}.
 * @return The row of facts, or nothing until it is known.
 */
export const OutlookFacts: React.FC<Props> = ({ observationId, exposures }) => {
    const { data } = useQuery({
        queryKey: ['outlook', observationId, exposures],
        queryFn: () => callBackend('plan:get_outlook', { observation_id: observationId, exposures }, { silent: true }),
        placeholderData: keepPreviousData,
    });
    const lines = data?.lines ?? [];
    if (lines.length === 0) return null;
    const hasResult = lines.some((line) => resultText(line) !== null);
    return (
        <table className="data-table outlook-facts" aria-label="What these exposures add">
            <thead>
                <tr>
                    {lines.length > 1 && <th>Filter</th>}
                    <th className="exposure-table__number">You have</th>
                    <th className="exposure-table__number">With this</th>
                    {hasResult && <th>Result</th>}
                </tr>
            </thead>
            <tbody>
                {lines.map((line) => (
                    <tr key={line.filter ?? ''}>
                        {lines.length > 1 && <td>{filterLabel(line.filter ?? '')}</td>}
                        <td className="exposure-table__number">
                            {line.have_s ? formatTotalTime(line.have_s) : '–'}
                        </td>
                        <td className="exposure-table__number">{formatTotalTime(line.with_s)}</td>
                        {hasResult && <td>{resultText(line)}</td>}
                    </tr>
                ))}
            </tbody>
        </table>
    );
};
