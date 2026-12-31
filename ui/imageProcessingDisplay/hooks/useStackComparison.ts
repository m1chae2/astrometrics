/**
 * @file useStackComparison.ts
 * @description Compares one of a target's stacks with the stack it replaced. The Stack Frames menu
 * starts it and the Data tab shows the result. Both stacks are measured the same way, as a
 * background job that this hook follows to the end.
 */
import { useCallback, useState } from 'react';
import {
    stackComparisonReportOf,
    startStackComparison,
    type StackComparisonReportView,
} from '../../common/services/imaging/stackReviewService';
import { useReviewJob, type ReviewJobState } from './useReviewJob';

/** A comparison of one stack, and how to start one. */
export interface StackComparison {
    /** The file of the stack last compared, or "" when none was. */
    stackPath: string;
    /** Where that comparison stands, and its result. */
    state: ReviewJobState<StackComparisonReportView>;
    /** True while it is starting or running. */
    busy: boolean;
    /** Starts comparing the stack of a file with the one it replaced. */
    start: (stackPath: string) => void;
}

/**
 * Compares stacks of one target.
 * @param targetId The selected target.
 * @return The last comparison and the function that starts one.
 */
export function useStackComparison(targetId: string | null): StackComparison {
    const [stackPath, setStackPath] = useState('');
    const { state, run } = useReviewJob<StackComparisonReportView>({
        targetId: targetId ?? '',
        jobType: 'diagnostics',
        readResult: stackComparisonReportOf,
    });

    const start = useCallback((path: string) => {
        if (!targetId) return;
        setStackPath(path);
        void run(() => startStackComparison(targetId, path));
    }, [targetId, run]);

    return { stackPath, state, busy: state.phase === 'starting' || state.phase === 'running', start };
}
