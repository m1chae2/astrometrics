/**
 * @file SuggestionRow.tsx
 * @description The "Suggestion" row of the Image Processing Display's Data tab. It shows why the library
 * suggests more pictures of the target, and how much an hour helps. A target with no suggestion has no row.
 */
import React from 'react';
import { useQuery } from '@tanstack/react-query';
import { callBackend } from '../../common/services/backendApi';
import { OBSERVATIONS_QUERY_KEY } from '../../common/queries/observationQueryKeys';
import { suggestionGainText } from '../../common/utils/suggestionText';

interface SuggestionRowProps {
    /** The selected target's id. With none, the row shows nothing. */
    targetId: string | null;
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
            <span className="suggestion-row__text">{suggestion.reason} {suggestionGainText(suggestion)}</span>
        </div>
    );
};
