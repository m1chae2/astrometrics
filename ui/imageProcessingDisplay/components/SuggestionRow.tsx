/**
 * @file SuggestionRow.tsx
 * @description The "Suggestion" row of the Image Processing Display's Data tab. It says in one line how much
 * one more hour of pictures helps the target. A target with no suggestion has no row.
 */
import React from 'react';
import { useQuery } from '@tanstack/react-query';
import { callBackend } from '../../common/services/backendApi';
import { OBSERVATIONS_QUERY_KEY } from '../../common/queries/observationQueryKeys';
import { suggestionGainText } from '../../common/utils/suggestionText';
import { Suggestion } from '../../common/types/backendTypes';

interface SuggestionRowProps {
    /** The selected target's id. With none, the row shows nothing. */
    targetId: string | null;
}

/**
 * Writes the row's one line: the gain of an hour, in the same words as the Planetarium card. An estimate
 * is marked as the best case. With no known gain it gives the library's reason.
 * @param suggestion The suggestion of an observation.
 * @return The line.
 */
function suggestionLine(suggestion: Suggestion): string {
    const gain = suggestionGainText(suggestion);
    if (!gain) return suggestion.reason;
    if (suggestion.confidence === 'partly_measured') return gain;
    return `At best, ${gain.charAt(0).toLowerCase()}${gain.slice(1)}`;
}

/**
 * Shows the target's suggestion, if it has one. The `observations:changed` event reads it again.
 * @param props See {@link SuggestionRowProps}.
 * @return The row, or null.
 */
export const SuggestionRow: React.FC<SuggestionRowProps> = ({ targetId }) => {
    const { data } = useQuery({
        queryKey: [...OBSERVATIONS_QUERY_KEY, 'suggestion-of', targetId],
        queryFn: () => callBackend(
            'plan:list_observations', { target: targetId as string, status: 'suggested', limit: 1 }, { silent: true }
        ),
        enabled: Boolean(targetId),
        staleTime: 30_000,
    });
    const suggestion = data?.[0]?.suggestion;
    if (!suggestion) return null;
    return (
        <div className="suggestion-row">
            <span className="stacked-image-panel__label">Suggestion:</span>
            <span className="suggestion-row__text">{suggestionLine(suggestion)}</span>
        </div>
    );
};
