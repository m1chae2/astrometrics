/**
 * @file SunQuestionDialog.tsx
 * @description The one box for the questions about the Sun: whether to begin in daylight, and whether a
 * solar filter is on both telescopes. It is mounted once, in the app.
 */
import React, { useSyncExternalStore } from 'react';
import { ConfirmDialog } from './ConfirmDialog';
import { followSunQuestion, openSunQuestion } from '../utils/sunQuestion';

const DAYLIGHT_QUESTION = 'The Sun is up. Begin imaging now?';
const FILTER_QUESTION = 'Is a solar filter on both telescopes?';

/**
 * Shows the open question, if any.
 * @return The box, or nothing.
 */
export const SunQuestionDialog: React.FC = () => {
    const question = useSyncExternalStore(followSunQuestion, openSunQuestion);
    if (!question) return null;
    const { daylight, solarFilter } = question.needs;
    return (
        <ConfirmDialog
            open
            title={daylight ? DAYLIGHT_QUESTION : FILTER_QUESTION}
            message={daylight && solarFilter ? FILTER_QUESTION : ''}
            confirmLabel={solarFilter ? 'Filters are on' : 'Begin now'}
            onConfirm={() => question.answer(true)}
            onCancel={() => question.answer(false)}
        />
    );
};
