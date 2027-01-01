import React, { useEffect, useRef } from 'react';
import { UpdatingBar } from '../../common/components/Skeleton';
import '../imageProcessingDisplay.css';
import { Button } from '../../common/components/Button';

import { Skeleton } from '../../common/components/Skeleton';
/**
 * Component for displaying real-time processing logs.
 */
export interface ProcessingStatusProps {
    isProcessing: boolean;
    /** The status of the selected job's own record ("running", "completed", ...), when there is one. */
    jobStatus?: string | null;
    /** Whether a job is selected, so the panel never says that none is. */
    hasSelectedJob?: boolean;
    logLines: string[];
    onCancel?: () => void;
    onClear?: () => void;
}

/** What the log panel's header shows: the title, and whether the job is running. */
export interface ProcessingHeader {
    title: string;
    isRunning: boolean;
    isSuccess: boolean;
}

const RUNNING_JOB_STATUSES = ['running', 'started', 'pending', 'queued'];

/**
 * Chooses the header of the log panel from the job's own status. Without a job's record it only says
 * whether something runs or a log is shown.
 */
export function chooseProcessingHeader(
    isProcessing: boolean,
    jobStatus: string | null | undefined,
    hasLog: boolean,
): ProcessingHeader {
    const status = jobStatus?.toLowerCase();
    if (status && RUNNING_JOB_STATUSES.includes(status)) {
        return { title: 'Processing Active', isRunning: true, isSuccess: false };
    }
    // A job that is over reads as it ended, whatever else still runs.
    if (status === 'completed') return { title: 'Processing Successful', isRunning: false, isSuccess: true };
    if (status === 'failed') return { title: 'Processing Failed', isRunning: false, isSuccess: false };
    if (status === 'cancelled') return { title: 'Cancelled', isRunning: false, isSuccess: false };

    if (isProcessing) return { title: 'Processing Active', isRunning: true, isSuccess: false };
    return { title: hasLog ? 'Processing Complete' : 'Idle', isRunning: false, isSuccess: false };
}

export const ProcessingStatus: React.FC<ProcessingStatusProps> = ({
    isProcessing,
    jobStatus,
    hasSelectedJob = false,
    logLines,
    onCancel,
    onClear
}) => {
    const containerRef = useRef<HTMLDivElement>(null);
    const bottomRef = useRef<HTMLDivElement>(null);

    // Ensure logs start at the bottom immediately on mount and on update
    useEffect(() => {
        if (containerRef.current) {
            containerRef.current.scrollTop = containerRef.current.scrollHeight;
        } else if (bottomRef.current) {
            bottomRef.current.scrollIntoView({ behavior: 'auto' });
        }
    }, [logLines]);

    // Always rendered -- this is a persistent terminal, not a transient
    // "processing in progress" banner. It's empty when idle/nothing
    // selected, shows the tail of a job selected from Recent Jobs, or
    // streams live output for whichever job is currently active
    // (including one started outside the UI, e.g. from a script).
    const { title, isRunning, isSuccess } = chooseProcessingHeader(isProcessing, jobStatus, logLines.length > 0);

    // What the empty panel says. A selected job that has ended without a log line has nothing to add to
    // its header, so the panel stays empty.
    let waiting = 'No job selected.';
    if (hasSelectedJob) waiting = isRunning ? 'Waiting for output...' : '';
    else if (isProcessing) waiting = 'Waiting for output...';

    return (
        <div className={`processing-status-panel ${isSuccess ? 'processing-status-panel--success' : ''}`}>
            <div className="processing-status-header">
                <div className="processing-status-title">
                    {isRunning && <UpdatingBar label="Processing" inline />}
                    {title}
                </div>
                <div className="processing-status-actions">
                    {isProcessing && onCancel && (
                        <Button
                            variant="danger"
                            size="small"
                            onClick={onCancel}
                        >
                            Cancel
                        </Button>
                    )}

                </div>
            </div>
            <div className="processing-status-body" ref={containerRef}>
                {logLines.length === 0 && waiting && (
                    <div className="processing-status-body__waiting">{waiting}</div>
                )}
                {logLines.map((line, index) => (
                    <div key={index}>{line}</div>
                ))}
                <div ref={bottomRef} />
            </div>
        </div>
    );
};
