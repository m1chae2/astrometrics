/**
 * @file StarShapesSummary.tsx
 * @description The "Frame status timeline" block of the Frame Analysis Data tab. It shows when each frame
 * of the selected target was taken and what happened to it (included, flagged, or set aside and why), and
 * nothing else. The times and statuses are those the File Browser lists. A target with nothing to show gets
 * a short status, not an error.
 */
import React, { useMemo } from 'react';
import type { FrameStatus, FrameStatusReport } from '../../common/types/backendTypes';
import type { FrameStatusInfo } from '../../common/utils/frameStatus';
import { StarShapeChart, buildStarShapeChart } from './StarShapeChart';

/** Said when the target has no frame with a time. */
export const NOT_MEASURED_NOTE = 'No frames to show for this target yet.';

/** The empty list, kept as one array so the chart is not worked out again for a new one. */
const NO_FRAMES: FrameStatus[] = [];

interface StarShapesSummaryProps {
    /** The frame picked in the File Browser, or `null`. */
    selectedPath: string | null;
    /** The backend's per-frame statuses (including set-aside frames), or `null` until read. */
    frameReport: FrameStatusReport | null;
    /** The File Browser's status of each frame by path. */
    frameStatuses?: ReadonlyMap<string, FrameStatusInfo>;
    /** The exposure of each frame in seconds, by path, or `undefined` when not known. */
    exposureS?: ReadonlyMap<string, number>;
    /** Called with a frame's path when its mark is clicked. */
    onSelectFrame: (path: string) => void;
}

/**
 * Shows the frame status timeline, or a short status when there are no frames.
 * @param props See {@link StarShapesSummaryProps}.
 * @return The block, or `null` until the target's frames are read.
 */
export const StarShapesSummary: React.FC<StarShapesSummaryProps> = ({ selectedPath, frameReport, frameStatuses, exposureS, onSelectFrame }) => {
    const frames = frameReport?.frames ?? NO_FRAMES;
    const hasFrames = useMemo(() => buildStarShapeChart(frames, null, frameStatuses).drawnCount > 0, [frames, frameStatuses]);
    if (!frameReport) return null;
    return (
        <div className="stacked-image-panel-container" data-testid="star-shapes-summary">
            <div className="stack-summary">
                <span className="stacked-image-panel__label">Frame status timeline</span>
                {hasFrames ? (
                    <StarShapeChart
                        selectedPath={selectedPath}
                        frames={frames}
                        statuses={frameStatuses}
                        exposureS={exposureS}
                        onSelectFrame={onSelectFrame}
                    />
                ) : (
                    <p data-testid="star-shape-status">{NOT_MEASURED_NOTE}</p>
                )}
            </div>
        </div>
    );
};
