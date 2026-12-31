/**
 * @file StackSummaryPanel.tsx
 * @description The stack details of the Image Processing Display's Data tab: one list of labels and
 * values (the day the stack was made with the caller's buttons, the caller's rows, then the total
 * exposure), a table of its exposure groups with the calibration frames that fit each, and the names
 * of what is wrong with it, when anything is. The backend gives the rows and the names.
 */
import React from 'react';
import { useQuery } from '@tanstack/react-query';
import type { GroupCalibration, StackSummaryAnswer } from '../../common/types/backendTypes';
import { fetchStackSummary } from '../../common/services/imaging/stackReviewService';
import { formatTotalExposure } from '../../common/utils/totalTime';
import { formatExposureSeconds } from '../utils/stackFormatting';

import { DetailList, DetailRow } from '../../common/components/DetailList';
import { Skeleton } from '../../common/components/Skeleton';
import { WarningList } from '../../common/components/WarningList';

/** Which stack to summarize. */
export type StackSummaryKind = 'imaging' | 'spectral';

interface StackSummaryPanelProps {
    /** The selected target's id. With none, the panel shows nothing. */
    targetId: string | null;
    /** The file of the stack to describe. With none, the panel shows nothing. */
    stackPath?: string | null;
    /** Whether the stack is an image (default) or a spectrum. It only words the loading and error lines. */
    kind?: StackSummaryKind;
    /** Changes when a stack finishes or the library reloads, so the panel reads again. */
    refreshKey?: string | number;
    /** The stack's total exposure in seconds, from its own file header, or `null` when not known. */
    exposureS?: number | null;
    /** Buttons for the stack, at the right of the row with the day. The row is there as soon as they are. */
    actions?: React.ReactNode;
    /** `DetailRow` elements listed above the day, such as a chooser of the stack. */
    chooser?: React.ReactNode;
    /** `DetailRow` elements listed between the day and the exposure. */
    children?: React.ReactNode;
}

/** The columns of the table of exposure groups. */
const COLUMNS = ['Exposure', 'Frames used', 'Darks', 'Flats', 'Bias'];

/**
 * Writes the day a stack was made, such as "Nov 24, 2026".
 * @param madeAt The time the stack was made, as the backend sends it.
 * @return The day, or the text as sent when it is no time.
 */
const stackedOn = (madeAt: string): string => {
    const when = new Date(madeAt);
    return Number.isNaN(when.getTime()) ? madeAt : when.toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' });
};

/**
 * One calibration cell of the table. No fitting frame reads "None"; "None" and a count of frames
 * taken at another setting are in the warning color.
 */
const CalibrationCell: React.FC<{ part: GroupCalibration | null | undefined }> = ({ part }) => {
    if (!part) return <td>—</td>;
    const isToCheck = part.count === 0 || part.near;
    return <td className={isToCheck ? 'data-table__warning' : undefined}>{part.count === 0 ? 'None' : part.count}</td>;
};

/**
 * Shows one stack's details for one target.
 * A target with no saved stack summary is a normal case, not an error.
 */
export const StackSummaryPanel: React.FC<StackSummaryPanelProps> = ({
    targetId, stackPath = null, kind = 'imaging', refreshKey, exposureS = null, actions, chooser, children,
}) => {
    const label = kind === 'spectral' ? 'spectral stack' : 'imaging stack';
    const { data: summary, isLoading, isError } = useQuery<StackSummaryAnswer | null>({
        queryKey: ['stackSummary', { target_id: targetId, stack_path: stackPath }, refreshKey ?? ''],
        queryFn: () => fetchStackSummary(targetId as string, stackPath as string),
        enabled: Boolean(targetId) && Boolean(stackPath),
        // A finished stack changes `refreshKey`, so 30 s is safe.
        staleTime: 30_000,
    });

    if (!targetId) return null;
    const exposure = exposureS !== null && exposureS > 0 ? formatTotalExposure(exposureS) : null;
    const rows = summary?.group_rows ?? [];
    const warnings = summary?.warnings ?? [];

    return (
        <div className="stack-summary stack-summary--block" data-testid={`${kind}-stack-summary`}>
            <DetailList>
                {chooser}
                {(summary || actions) && (
                    <DetailRow label="Stacked">
                        <div className="stack-summary__stacked">
                            <span>{summary ? stackedOn(summary.made_at) : '—'}</span>
                            {actions && <span className="stacked-image-panel__actions">{actions}</span>}
                        </div>
                    </DetailRow>
                )}
                {children}
                {exposure && <DetailRow label="Exposure">{exposure}</DetailRow>}
            </DetailList>
            {isLoading && <Skeleton variant="keyValue" count={3} label={`Loading the ${label} summary`} />}
            {isError && (
                <div className="stack-summary--error" role="alert">
                    Could not load the {label} summary.
                </div>
            )}
            {rows.length > 0 && (
                <table className="data-table data-table--plain">
                    <thead>
                        <tr>
                            {COLUMNS.map((column) => <th key={column} scope="col">{column}</th>)}
                        </tr>
                    </thead>
                    <tbody>
                        {rows.map((row, index) => (
                            // Two groups can have one exposure, so the place in the list is part of the key.
                            <tr key={`${row.exposure_s}-${index}`}>
                                <td>{row.exposure_s != null ? formatExposureSeconds(row.exposure_s) : '—'}</td>
                                <td className={row.frames_used === 0 ? 'data-table__muted' : undefined}>
                                    {row.frames_given != null
                                        ? `${row.frames_used} of ${row.frames_given}`
                                        : row.frames_used ?? '—'}
                                </td>
                                <CalibrationCell part={row.darks} />
                                <CalibrationCell part={row.flats} />
                                <CalibrationCell part={row.bias} />
                            </tr>
                        ))}
                    </tbody>
                </table>
            )}
            <WarningList warnings={warnings} />
        </div>
    );
};
