/**
 * @file ObservationNote.tsx
 * @description The one text about an observation, in a quiet field under its exposures: the user's note,
 * or, until the user writes one, why the app suggested it, which can be edited like any text. The reason
 * itself is never stored, so a newer reason still shows until the user writes something. There is no Save
 * button: the text is saved when the field is left, goes away or its display is switched. Escape brings
 * back the saved text. A text that could not be saved stays in the field, also after it was closed.
 */
import React, { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { TextInput } from '../common/components/TextInput';
import { useIsDisplayActive } from '../common/context/DisplayActiveContext';
import './ObservationNote.css';

/** Texts that could not be saved, by observation, so that closing a row does not lose them. */
const unsavedTexts = new Map<string, string>();

interface Props {
    observationId: string;
    /** The observation's target, for the name of the field. */
    target: string;
    /** The text the user saved, or empty. */
    note: string;
    /** Why the app suggested the observation, as the library writes it, or nothing. */
    reason?: string | null;
    /** Saves the user's text; resolves to false when it was refused. */
    onSave: (note: string) => Promise<boolean>;
    /** True while the observation cannot be changed: the text is only read. */
    readOnly?: boolean;
}

/**
 * Shows the field.
 * @param props See {@link Props}.
 * @return The field.
 */
export const ObservationNote: React.FC<Props> = ({
    observationId, target, note, reason = null, onSave, readOnly = false,
}) => {
    const shown = note || reason || '';
    /** What was typed and is not saved yet, or null to show the saved text. */
    const [typed, setTyped] = useState<string | null>(() => unsavedTexts.get(observationId) ?? null);
    const typedRef = useRef(typed);
    /** The text the field showed when typing began. */
    const startedFromRef = useRef(shown);
    /** The value being saved, so that it is not sent twice. */
    const sentRef = useRef<string | null>(null);
    const latest = useRef({ note, reason, shown, onSave });
    const fieldRef = useRef<HTMLTextAreaElement>(null);
    const isDisplayActive = useIsDisplayActive();

    /** Keeps the typed text in the state that draws it and in the ref that saves it. */
    const keep = (text: string | null) => {
        typedRef.current = text;
        setTyped(text);
        if (text === null) unsavedTexts.delete(observationId);
    };

    /** What the field holds for a typed text: nothing when it is the app's reason, which is never stored. */
    const storedFor = (text: string) => (text === (latest.current.reason ?? '').trim() ? '' : text);

    /** Saves what was typed, when it is another text than the one shown before. */
    const commit = () => {
        if (typedRef.current === null) return;
        const text = typedRef.current.trim();
        const value = storedFor(text);
        if (text === startedFromRef.current.trim() || value === latest.current.note) {
            keep(null);
            return;
        }
        if (sentRef.current === value) return;
        sentRef.current = value;
        void latest.current.onSave(value).then((isSaved) => {
            sentRef.current = null;
            if (!isSaved) {
                unsavedTexts.set(observationId, text);
                return;
            }
            unsavedTexts.delete(observationId);
            startedFromRef.current = value || (latest.current.reason ?? '');
        });
    };
    const commitRef = useRef(commit);
    useLayoutEffect(() => {
        latest.current = { note, reason, shown, onSave };
        commitRef.current = commit;
    });

    // Once the saved note is what was typed, the field shows the saved text again. Never while it is being typed in.
    useLayoutEffect(() => {
        const text = typedRef.current;
        if (text !== null && document.activeElement !== fieldRef.current && storedFor(text.trim()) === note) keep(null);
        // eslint-disable-next-line react-hooks/exhaustive-deps -- only a newly saved note matters
    }, [note]);

    // A switched display hides the field without leaving it.
    useEffect(() => {
        if (!isDisplayActive) commitRef.current();
    }, [isDisplayActive]);

    // A closed row, or another observation in the planner, takes the field away.
    useEffect(() => () => commitRef.current(), []);

    return (
        <TextInput
            multiline
            quiet
            autoHeight
            ref={fieldRef}
            rows={1}
            className="observation-note"
            aria-label={`Note for ${target}`}
            placeholder="Note"
            readOnly={readOnly}
            value={typed ?? shown}
            onChange={(event) => {
                if (typedRef.current === null) startedFromRef.current = latest.current.shown;
                keep(event.target.value);
            }}
            onBlur={commit}
            onKeyDown={(event) => {
                if (event.key !== 'Escape' || typedRef.current === null) return;
                // Escape takes back the typing only, not also a row being edited behind it.
                event.preventDefault();
                event.stopPropagation();
                keep(null);
            }}
            // The field stands in a card, which a click would choose.
            onClick={(event) => event.stopPropagation()}
        />
    );
};
