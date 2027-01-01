/**
 * @file test_observationNote.test.tsx
 * @description Tests of the note field: what it shows (the user's note, else why the app suggested it), when
 * and what it saves (on leaving, closing and switching displays, never the unchanged reason), Escape, a
 * refused save and a list that is read again while typing.
 */
import React from 'react';
import { describe, it, expect, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ObservationNote } from '../ObservationNote';
import { DisplayActiveContext } from '../../common/context/DisplayActiveContext';

const reason = 'Another 90 min of exposure would give the image 20-30% less noise. It has 90 min now.';

/** Each test writes about its own observation, because a refused text is kept by observation. */
let count = 0;

type Props = React.ComponentProps<typeof ObservationNote>;

/** Renders the field with a save that works, between two buttons to move the focus to. */
function renderNote(overrides: Partial<Props> = {}) {
    const props: Props = {
        observationId: `n${++count}`, target: 'M 81', note: '', onSave: vi.fn(async () => true), ...overrides,
    };
    const element = (next: Props, isActive: boolean) => (
        <DisplayActiveContext.Provider value={isActive}>
            <button type="button">Before</button>
            <ObservationNote {...next} />
            <button type="button">After</button>
        </DisplayActiveContext.Provider>
    );
    const view = render(element(props, true));
    return {
        ...view,
        onSave: props.onSave,
        props,
        update: (changes: Partial<Props>, isActive = true) => view.rerender(element({ ...props, ...changes }, isActive)),
    };
}

/** The field. */
const field = () => screen.getByRole('textbox', { name: 'Note for M 81' });
/** Moves the focus off the field. */
const leave = () => userEvent.click(screen.getByRole('button', { name: 'After' }));

describe('ObservationNote', () => {
    it('is empty but for the word Note when there is nothing to show, and has no buttons of its own', () => {
        renderNote();
        expect(field()).toHaveValue('');
        expect(field()).toHaveAttribute('placeholder', 'Note');
        expect(screen.getAllByRole('button')).toHaveLength(2);
    });

    it('shows why the app suggested it until the user writes something', () => {
        const { update } = renderNote({ reason });
        expect(field()).toHaveValue(reason);
        update({ note: 'Mine' });
        expect(field()).toHaveValue('Mine');
    });

    it('never stores the reason as it stands, so a newer one still shows', async () => {
        const { onSave, update } = renderNote({ reason });
        await userEvent.click(field());
        await leave();
        await userEvent.type(field(), '!');
        await userEvent.type(field(), '{Backspace}');
        await leave();
        expect(onSave).not.toHaveBeenCalled();
        update({ reason: 'It has 25 min now.' });
        expect(field()).toHaveValue('It has 25 min now.');
    });

    it('saves a changed text when the field is left, once', async () => {
        const { onSave, update } = renderNote({ reason });
        await userEvent.type(field(), ' Try in spring.');
        expect(onSave).not.toHaveBeenCalled();
        await leave();
        await userEvent.click(field());
        await leave();
        expect(onSave).toHaveBeenCalledTimes(1);
        expect(onSave).toHaveBeenCalledWith(`${reason} Try in spring.`);
        update({ note: `${reason} Try in spring.` });
        expect(field()).toHaveValue(`${reason} Try in spring.`);
    });

    it('makes a new line with Enter', async () => {
        const { onSave } = renderNote();
        await userEvent.type(field(), 'One{Enter}Two');
        await leave();
        expect(onSave).toHaveBeenCalledWith('One\nTwo');
    });

    it('brings the reason back when the user clears a text of their own', async () => {
        const { onSave, update } = renderNote({ reason, note: 'Mine' });
        await userEvent.clear(field());
        await leave();
        expect(onSave).toHaveBeenCalledWith('');
        update({ note: '' });
        expect(field()).toHaveValue(reason);
    });

    it('shows the reason again, and saves nothing, when the user clears the reason itself', async () => {
        const { onSave } = renderNote({ reason });
        await userEvent.clear(field());
        await leave();
        expect(field()).toHaveValue(reason);
        expect(onSave).not.toHaveBeenCalled();
    });

    it('brings back the saved text with Escape', async () => {
        const { onSave } = renderNote({ note: 'Saved' });
        await userEvent.type(field(), ' and more{Escape}');
        expect(field()).toHaveValue('Saved');
        await leave();
        expect(onSave).not.toHaveBeenCalled();
    });

    it('saves what was typed when its display is switched and when it is closed', async () => {
        const switched = renderNote();
        await userEvent.type(field(), 'Switched');
        switched.update({}, false);
        expect(switched.onSave).toHaveBeenCalledWith('Switched');
        switched.unmount();
        const closed = renderNote();
        await userEvent.type(field(), 'Closed');
        closed.unmount();
        expect(closed.onSave).toHaveBeenCalledTimes(1);
        expect(closed.onSave).toHaveBeenCalledWith('Closed');
    });

    it('keeps a refused text in the field, also after it was closed, and saves it at the next leave', async () => {
        const onSave = vi.fn(async () => false);
        const first = renderNote({ onSave });
        await userEvent.type(field(), 'Kept');
        await leave();
        await waitFor(() => expect(onSave).toHaveBeenCalledTimes(1));
        expect(field()).toHaveValue('Kept');
        first.unmount();
        await waitFor(() => expect(onSave).toHaveBeenCalledTimes(2));
        const again = renderNote({ observationId: first.props.observationId });
        expect(field()).toHaveValue('Kept');
        await userEvent.click(field());
        await leave();
        expect(again.onSave).toHaveBeenCalledWith('Kept');
    });

    it('does not overwrite what is being typed when the lists are read again', async () => {
        const { update } = renderNote({ reason });
        await userEvent.clear(field());
        await userEvent.type(field(), 'Half a sent');
        update({ note: 'From another window', reason: 'It has 25 min now.' });
        expect(field()).toHaveValue('Half a sent');
        expect(field()).toHaveFocus();
    });

    it('only shows the text while the observation cannot be changed', async () => {
        const { onSave } = renderNote({ note: 'Sent already', readOnly: true });
        await userEvent.type(field(), 'x');
        await leave();
        expect(field()).toHaveValue('Sent already');
        expect(onSave).not.toHaveBeenCalled();
    });
});
