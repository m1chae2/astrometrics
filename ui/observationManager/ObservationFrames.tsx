/**
 * @file ObservationFrames.tsx
 * @description The pictures of one finished observation, in a table that looks as the File Browser of
 * Image Processing does: name, date, camera, filter, exposure and status. A click on a column's name
 * sorts by it. Until the pictures are read, and when there are none on the disk, the plan's table
 * stands there instead.
 */
import React, { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { callBackend } from '../common/services/backendApi';
import { StatusChip } from '../common/components/StatusChip';
import { qualityQueryKeys } from '../common/queries/qualityQueryKeys';
import { buildFrameStatusLookup } from '../common/utils/frameStatus';
import type { Observation, ListedFile } from '../common/types/backendTypes';

/** The file list writes whole seconds, the observation parts of one. */
const DATE_TOLERANCE_MS = 1000;

/** How long a list that was read counts as fresh, in milliseconds. */
const FRESH_MS = 60_000;

type SortField = 'name' | 'date' | 'camera' | 'filter' | 'exposure_s';

const COLUMNS: { field: SortField; label: string }[] = [
    { field: 'name', label: 'Filename' },
    { field: 'date', label: 'Date' },
    { field: 'camera', label: 'Camera' },
    { field: 'filter', label: 'Filter' },
    { field: 'exposure_s', label: 'Exp (s)' },
];

/**
 * Picks the pictures taken during an observation.
 * @param files The target's files. Their dates are local times, such as "2026-12-29 21:53:56".
 * @param observation The observation, with when its first and last pictures were taken.
 * @return Its files.
 */
export function filesOfObservation(files: ListedFile[], observation: Observation): ListedFile[] {
    const { started_at: startedAt, ended_at: endedAt } = observation.captured ?? {};
    if (!startedAt || !endedAt) return [];
    const from = Date.parse(startedAt) - DATE_TOLERANCE_MS;
    const to = Date.parse(endedAt) + DATE_TOLERANCE_MS;
    const filters = new Set((observation.plan?.exposures ?? []).map((row) => String(row.filter ?? '')));
    return files.filter((file) => {
        const takenAt = Date.parse((file.date ?? '').replace(' ', 'T'));
        return takenAt >= from && takenAt <= to
            && (filters.size === 0 || !file.filter || file.filter === 'None' || isPlanned(file.filter, filters));
    });
}

/**
 * Says whether a file's filter is one of the plan's. A file says "SPEC" and "L" where a plan may hold
 * the filter's full name.
 * @param filter The file's filter.
 * @param planned The plan's filters.
 * @return True when it is.
 */
function isPlanned(filter: string, planned: ReadonlySet<string>): boolean {
    const isGrating = (name: string) => /spec|analy[sz]er/i.test(name);
    return [...planned].some((name) => (isGrating(name) === isGrating(filter)));
}

/**
 * Shows the pictures of a finished observation.
 * @param props ``observation`` is the finished observation; ``fallback`` stands there without pictures.
 * @return The table, or the fallback.
 */
export const ObservationFrames: React.FC<{ observation: Observation; fallback: React.ReactNode }> = ({
    observation, fallback,
}) => {
    const targetId = observation.target_id;
    const [sort, setSort] = useState<{ field: SortField; isDown: boolean }>({ field: 'date', isDown: true });
    const { data: list } = useQuery({
        queryKey: ['observation-frames', targetId],
        queryFn: () => callBackend('target:get_files', { target_id: targetId }, { silent: true }),
        staleTime: FRESH_MS,
    });
    const { data: report } = useQuery({
        queryKey: qualityQueryKeys.frameStatuses(targetId),
        queryFn: () => callBackend('target:get_frame_statuses', { target_id: targetId }, { silent: true }),
        staleTime: FRESH_MS,
    });
    const statuses = useMemo(() => buildFrameStatusLookup(report ?? null), [report]);
    const files = useMemo(() => filesOfObservation(list?.files ?? [], observation), [list, observation]);
    const sorted = useMemo(() => {
        const sign = sort.isDown ? -1 : 1;
        return [...files].sort((first, second) => {
            const one = first[sort.field] ?? '';
            const other = second[sort.field] ?? '';
            if (typeof one === 'number' && typeof other === 'number') return sign * (one - other);
            return sign * String(one).localeCompare(String(other), undefined, { numeric: true });
        });
    }, [files, sort]);
    if (files.length === 0) return <>{fallback}</>;

    return (
        <div className="observation-frames" role="group" aria-label={`Pictures of ${targetId}`} tabIndex={0}>
            <table className="data-table data-table--plain">
                <thead>
                    <tr>
                        {COLUMNS.map(({ field, label }) => (
                            <th
                                key={field}
                                className="observation-frames__header"
                                aria-sort={sort.field !== field ? undefined : sort.isDown ? 'descending' : 'ascending'}
                                onClick={(event) => {
                                    event.stopPropagation();
                                    setSort({ field, isDown: sort.field === field ? !sort.isDown : false });
                                }}
                            >
                                {label}{sort.field === field ? (sort.isDown ? ' ▼' : ' ▲') : ''}
                            </th>
                        ))}
                        <th>Status</th>
                    </tr>
                </thead>
                <tbody>
                    {sorted.map((file) => {
                        const status = statuses.get(file.path);
                        return (
                            <tr key={file.path}>
                                <td className="observation-frames__name">{file.name}</td>
                                <td>{file.date}</td>
                                <td>{file.camera}</td>
                                <td>{file.filter}</td>
                                <td>{file.exposure_s ?? ''}</td>
                                <td>{status && <StatusChip status={status.tone} label={status.label} />}</td>
                            </tr>
                        );
                    })}
                </tbody>
            </table>
        </div>
    );
};
