/**
 * @file StackingGainSection.tsx
 * @description The "Do more frames help?" block of the Frame Analysis Data tab. The backend says in one
 * sentence what one more hour gives the shown stack, and sends the chart, or why there is none, and says
 * below the chart when a measurement shows less than the forecast. The
 * Measure button measures the curve from the stack's frames as a background job, with a Cancel button
 * while it runs. A color stack or a spectrum shows nothing.
 */
import React, { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Button } from '../../common/components/Button';
import { useJobEndWatcher } from '../../common/fitsViewer/hooks/useJobEndWatcher';
import { cancelProcessing } from '../../common/services/imaging/processingService';
import { fetchStackingGain, startStackingGainMeasurement } from '../../common/services/imaging/stackReviewService';
import { StackingGainPlot } from './StackingGainPlot';

interface StackingGainSectionProps {
    /** The selected target's id. With none, the block shows nothing. */
    targetId: string | null;
    /** The file of the image stack on screen, or an empty text when there is none. */
    stackPath: string;
    /** Changes when a stack finishes, so the answer is read again. */
    refreshKey?: string | number;
}

/**
 * Shows whether more frames still help the stack on screen.
 * @param props See {@link StackingGainSectionProps}.
 * @return The block, or `null` when the stack shows nothing.
 */
export const StackingGainSection: React.FC<StackingGainSectionProps> = ({ targetId, stackPath, refreshKey }) => {
    // The job started here and why it failed, each kept with the stack it belongs to.
    const [started, setStarted] = useState<{ stackPath: string; jobId: string } | null>(null);
    const [failure, setFailure] = useState<{ stackPath: string; message: string } | null>(null);
    const { data, refetch } = useQuery({
        queryKey: ['stacking-gain', targetId, stackPath, refreshKey],
        queryFn: () => fetchStackingGain(targetId as string, stackPath),
        enabled: Boolean(targetId && stackPath),
        staleTime: 30_000,
        // The chart stays while the same stack is read again.
        placeholderData: (previous) => (previous?.stack_path === stackPath ? previous : undefined),
    });
    const jobId = data?.running_job_id ?? (started?.stackPath === stackPath ? started.jobId : null);

    useJobEndWatcher(jobId, (job) => {
        setStarted(null);
        if (job.status === 'failed') setFailure({ stackPath, message: job.message ?? 'The job failed.' });
        void refetch();
    });

    if (!stackPath || !data || (!data.sentence && !data.chart)) return null;

    /**
     * Starts the measurement.
     * @return Nothing, once the backend has answered.
     */
    const measure = async (): Promise<void> => {
        setFailure(null);
        try {
            const reply = await startStackingGainMeasurement(data.target_id, stackPath);
            if (reply.status === 'running' && reply.job_id) setStarted({ stackPath, jobId: reply.job_id });
            await refetch();
        } catch (error) {
            setFailure({ stackPath, message: error instanceof Error ? error.message : String(error) });
        }
    };

    return (
        <div className="stacked-image-panel-container" data-testid="stacking-gain">
            <div className="stack-summary">
                <span className="stacked-image-panel__label">Do more frames help?</span>
                <p className="stacking-gain__sentence">{data.sentence}</p>
                {data.chart ? <StackingGainPlot chart={data.chart} /> : null}
                {data.measured_sentence ? <p className="stacking-gain__sentence">{data.measured_sentence}</p> : null}
                {jobId ? (
                    <div className="stacking-gain__actions">
                        <Button variant="secondary" size="small" fit pending disabled>Measuring…</Button>
                        <Button variant="danger" size="small" fit onClick={() => cancelProcessing(data.target_id, jobId)}>
                            Cancel
                        </Button>
                    </div>
                ) : null}
                {!jobId && data.can_measure ? (
                    <div className="stacking-gain__actions">
                        <Button variant="secondary" size="small" fit onClick={measure}>Measure</Button>
                    </div>
                ) : null}
                {failure?.stackPath === stackPath ? (
                    <div className="stack-summary--error" role="alert">Could not measure: {failure.message}</div>
                ) : null}
                {(data.notes ?? []).map((note) => (
                    <p key={note} className="stacking-gain__sentence stack-summary--muted">{note}</p>
                ))}
            </div>
        </div>
    );
};
