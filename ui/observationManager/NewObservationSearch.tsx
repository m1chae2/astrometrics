/**
 * @file NewObservationSearch.tsx
 * @description The search box of the "New Observation" button: type part of a name and pick one of the
 * library's targets. Reuses the shared target list hook, so it searches the same list as the
 * other displays.
 */
import React from 'react';
import { TextInput } from '../common/components/TextInput';
import { useTargetListLogic } from '../common/hooks/useTargetListLogic';
import { EmptyState } from '../common/components/EmptyState';
import './observationLibrary.css';
import { Button } from '../common/components/Button';

/** The most matching targets shown at once; the rest appear as the user types more. */
const MAX_SEARCH_RESULTS = 50;

export interface NewObservationSearchProps {
    /** Called with the target id the user picked. */
    onPick: (targetId: string) => void;
    /** Called when the user closes the search without picking. */
    onClose: () => void;
}

/**
 * Shows a search box and the matching library targets.
 * @param props See {@link NewObservationSearchProps}.
 * @return The search element.
 */
export const NewObservationSearch: React.FC<NewObservationSearchProps> = ({ onPick, onClose }) => {
    const noop = React.useCallback(() => undefined, []);
    const { items, filterText, setFilterText, isLoading, isError, refetchTargets } = useTargetListLogic(
        undefined, '', '', noop, undefined, undefined, false, true
    );
    const shown = items.slice(0, MAX_SEARCH_RESULTS);

    return (
        <div className="observation-search" role="search" aria-busy={isLoading}>
            <div className="observation-search__bar">
                <TextInput
                    type="search"
                    width="fill"
                    size="small"
                    aria-label="Search library targets"
                    placeholder="Search library targets"
                    value={filterText}
                    autoFocus
                    onChange={(event) => setFilterText(event.target.value)}
                    onKeyDown={(event) => { if (event.key === 'Escape') onClose(); }}
                />
                <Button size="small" onClick={onClose}>Cancel</Button>
            </div>
            {isLoading && <EmptyState variant="loading" message="Loading targets" />}
            {!isLoading && isError && (
                <div className="observation-library__error" role="alert">
                    <span>Could not load the target list.</span>
                    <Button size="small" onClick={refetchTargets}>Try again</Button>
                </div>
            )}
            {!isLoading && !isError && shown.length === 0 && (
                <EmptyState message="No library target matches. Use Add Target to add one." />
            )}
            <ul className="observation-search__results">
                {shown.map((item) => (
                    <li key={item.id}>
                        <Button variant="ghost" className="observation-search__result" onClick={() => onPick(item.id)}>
                            {item.label}
                        </Button>
                    </li>
                ))}
            </ul>
        </div>
    );
};
