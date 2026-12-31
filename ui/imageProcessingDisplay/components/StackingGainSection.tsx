/**
 * @file StackingGainSection.tsx
 * @description The "Signal and exposure" block of the Frame Analysis Data tab. It shows the chart of the
 * stack on screen under its heading, or one sentence on why there is no chart. A color stack or a spectrum
 * shows nothing.
 */
import React from 'react';
import { useQuery } from '@tanstack/react-query';
import { fetchStackingGain } from '../../common/services/imaging/stackReviewService';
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
 * Shows the signal and exposure chart of the stack on screen.
 * @param props See {@link StackingGainSectionProps}.
 * @return The block, or `null` when the stack shows nothing.
 */
export const StackingGainSection: React.FC<StackingGainSectionProps> = ({ targetId, stackPath, refreshKey }) => {
    const { data } = useQuery({
        queryKey: ['stacking-gain', targetId, stackPath, refreshKey],
        queryFn: () => fetchStackingGain(targetId as string, stackPath),
        enabled: Boolean(targetId && stackPath),
        staleTime: 30_000,
        // The chart stays while the same stack is read again.
        placeholderData: (previous) => (previous?.stack_path === stackPath ? previous : undefined),
    });

    if (!stackPath || !data || (!data.chart && !data.reason)) return null;
    return (
        <div className="stacked-image-panel-container" data-testid="stacking-gain">
            <div className="stack-summary">
                <span className="stacked-image-panel__label">Signal and exposure</span>
                {data.chart
                    ? <StackingGainPlot chart={data.chart} />
                    : <p className="stacking-gain__reason">{data.reason}</p>}
            </div>
        </div>
    );
};
