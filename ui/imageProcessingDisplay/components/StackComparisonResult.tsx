/**
 * @file StackComparisonResult.tsx
 * @description What comparing the stack on screen with the one it replaced found, one plain sentence
 * for each number. It shows nothing until a comparison is run from the Stack Frames menu, and
 * nothing for another stack. A number that could not be measured says so and gives the reason. A
 * target with no previous stack says that instead.
 */
import React from 'react';
import { UpdatingBar } from '../../common/components/Skeleton';
import type { StackComparisonReportView } from '../../common/services/imaging/stackReviewService';
import type { StackComparison } from '../hooks/useStackComparison';

/** Said when the target has no kept previous stack. */
export const NO_PREVIOUS_STACK = 'There is no previous stack to compare with.';

/**
 * Collects the notes that say how each stack's noise was found.
 * @param report The comparison report.
 * @return One line for each note, labelled with the stack it belongs to.
 */
export const collectComparisonNotes = (report: StackComparisonReportView): string[] => {
    const comparison = report.comparison;
    if (!comparison) return [];
    return [
        ...(comparison.before.notes ?? []).map((note) => `Previous stack: ${note}`),
        ...(comparison.after.notes ?? []).map((note) => `Current stack: ${note}`),
    ];
};

interface StackComparisonResultProps {
    /** The comparison last run. */
    comparison: StackComparison;
    /** The file of the stack on screen. */
    stackPath: string;
}

/**
 * Shows the result of comparing the stack on screen, when it was compared.
 * @param props See {@link StackComparisonResultProps}.
 * @return The block, or `null` when this stack was not compared.
 */
export const StackComparisonResult: React.FC<StackComparisonResultProps> = ({ comparison, stackPath }) => {
    const { state, busy } = comparison;
    if (!stackPath || comparison.stackPath !== stackPath || state.phase === 'idle' || state.phase === 'cancelled') {
        return null;
    }
    const report = state.phase === 'done' ? state.result : null;
    const notes = report ? collectComparisonNotes(report) : [];

    return (
        <div className="stacked-image-panel-container" data-testid="stack-comparison">
            <div className="stack-summary stack-comparison">
                <span className="stacked-image-panel__label">Compare with the previous stack</span>
                <div className="stack-comparison__status" role="status" aria-live="polite">
                    {busy && (
                        <span>
                            Measuring both stacks. If a stack must be plate solved,
                            this can take about ten minutes.
                            <UpdatingBar label="Measuring both stacks" inline />
                        </span>
                    )}
                    {report && !report.comparison && (
                        <div>
                            <div>{NO_PREVIOUS_STACK}</div>
                            {(report.notes ?? []).map((note) => (
                                <div key={note} className="stack-summary--muted">{note}</div>
                            ))}
                        </div>
                    )}
                    {report?.comparison && (
                        <div>
                            <ul>
                                {report.comparison.summary.map((line) => (
                                    <li key={line}>{line}</li>
                                ))}
                            </ul>
                            {notes.length > 0 && (
                                <details className="stack-summary__details">
                                    <summary>How the noise was found</summary>
                                    <ul>
                                        {notes.map((note) => (
                                            <li key={note}>{note}</li>
                                        ))}
                                    </ul>
                                </details>
                            )}
                        </div>
                    )}
                </div>
                {state.phase === 'failed' && (
                    <div className="stack-summary--error" role="alert">
                        Could not compare the stacks: {state.message}
                    </div>
                )}
            </div>
        </div>
    );
};
