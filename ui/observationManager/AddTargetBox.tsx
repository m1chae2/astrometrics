/**
 * @file AddTargetBox.tsx
 * @description The box of the "Add Target" button: type a name and pick one of the library's targets, or
 * add the typed name as a new one. The backend says first whether the name means a target that is in the
 * library already, so a second name never makes a double, and whether its position is known. Only when it
 * is not does the box ask for the coordinates.
 */
import React, { useState } from 'react';
import { TextInput } from '../common/components/TextInput';
import { Button } from '../common/components/Button';
import { EmptyState } from '../common/components/EmptyState';
import { useTargetListLogic } from '../common/hooks/useTargetListLogic';
import { emitToast } from '../common/utils/emitToast';
import { callBackend } from '../common/services/backendApi';
import { validateDeclination, validateRightAscension } from '../common/utils/coordinateValidation';
import { targetKey } from './observationModel';
import './observationLibrary.css';

/** The most matching targets shown at once; the rest appear as the user types more. */
const MAX_SEARCH_RESULTS = 50;

export interface AddTargetBoxProps {
    /** Called with a library target to open or plan. */
    onPick: (targetId: string) => void;
    /** Adds a new target; rejects when it could not be added. */
    onCreate: (name: string, ra?: string, dec?: string) => Promise<void>;
    /** Called when the user closes the box without picking. */
    onClose: () => void;
}

/**
 * Shows the name field, the matching targets and the entry for a new one.
 * @param props See {@link AddTargetBoxProps}.
 * @return The box.
 */
export const AddTargetBox: React.FC<AddTargetBoxProps> = ({ onPick, onCreate, onClose }) => {
    const noop = React.useCallback(() => undefined, []);
    const { items, filterText, setFilterText, isLoading, isError, refetchTargets } = useTargetListLogic(
        undefined, '', '', noop, undefined, undefined, false, true
    );
    const [state, setState] = useState<'typing' | 'looking' | 'failed' | 'unknown'>('typing');
    const [ra, setRa] = useState('');
    const [dec, setDec] = useState('');
    const shown = items.slice(0, MAX_SEARCH_RESULTS);
    const name = filterText.trim();
    const match = name ? items.find((item) => targetKey(item.id) === targetKey(name)) : undefined;

    /** Adds the typed name, or opens the target it means. */
    const addName = async () => {
        if (!name || state === 'looking') return;
        if (match) {
            onPick(match.id);
            return;
        }
        setState('looking');
        try {
            const answer = await callBackend('target:lookup', { name }, { silent: true });
            if (answer.target_id) onPick(answer.target_id);
            else if (answer.found) await onCreate(name);
            else setState('unknown');
        } catch {
            setState('failed');
        }
    };

    /** Adds the typed name at the typed coordinates. */
    const addAtPosition = async (event: React.FormEvent) => {
        event.preventDefault();
        const problem = validateRightAscension(ra) ?? validateDeclination(dec);
        if (problem) {
            emitToast(problem, 'error');
            return;
        }
        setState('looking');
        try {
            await onCreate(name, ra.trim(), dec.trim());
        } catch (error) {
            emitToast(error instanceof Error ? error.message : 'Could not add the target', 'error');
            setState('unknown');
        }
    };

    /** Closes on Escape. */
    const handleEscape = (event: React.KeyboardEvent) => {
        if (event.key === 'Escape') onClose();
    };

    let newWord = 'New';
    if (state === 'looking') newWord = 'Looking up';
    if (state === 'failed') newWord = 'Try again';

    return (
        <div className="observation-search" role="search" aria-busy={isLoading || state === 'looking'}>
            <div className="observation-search__bar">
                <TextInput
                    type="search"
                    width="fill"
                    size="small"
                    aria-label="Target name"
                    placeholder="Target name"
                    value={filterText}
                    autoFocus
                    onChange={(event) => { setFilterText(event.target.value); setState('typing'); }}
                    onKeyDown={(event) => {
                        handleEscape(event);
                        if (event.key === 'Enter') void addName();
                    }}
                />
                <Button size="small" onClick={onClose}>Cancel</Button>
            </div>
            {state === 'unknown' ? (
                <form className="observation-search__position" onSubmit={addAtPosition}>
                    <span role="status">Not found. Enter its coordinates.</span>
                    <TextInput
                        className="observation-search__coordinate" size="small" aria-label="RA"
                        placeholder="RA, such as 05h 35m 17s" autoFocus value={ra}
                        onChange={(event) => setRa(event.target.value)} onKeyDown={handleEscape}
                    />
                    <TextInput
                        className="observation-search__coordinate" size="small" aria-label="Dec"
                        placeholder="Dec, such as -05d 23m 28s" value={dec}
                        onChange={(event) => setDec(event.target.value)} onKeyDown={handleEscape}
                    />
                    <Button variant="primary" size="small" fit type="submit" disabled={!ra.trim() || !dec.trim()}>
                        Add Target
                    </Button>
                </form>
            ) : (
                <>
                    {isLoading && <EmptyState variant="loading" message="Loading targets" />}
                    {!isLoading && isError && (
                        <div className="observation-library__error" role="alert">
                            <span>Could not load the target list.</span>
                            <Button size="small" onClick={refetchTargets}>Try again</Button>
                        </div>
                    )}
                    <ul className="observation-search__results">
                        {shown.map((item) => (
                            <li key={item.id}>
                                <Button variant="ghost" className="observation-search__result" onClick={() => onPick(item.id)}>
                                    {item.label}
                                </Button>
                            </li>
                        ))}
                        {name && !match && !isLoading && (
                            <li>
                                <Button
                                    variant="ghost"
                                    className="observation-search__result"
                                    disabled={state === 'looking'}
                                    onClick={() => { void addName(); }}
                                >
                                    {name} <span className="observation-search__new">{newWord}</span>
                                </Button>
                            </li>
                        )}
                    </ul>
                </>
            )}
        </div>
    );
};
