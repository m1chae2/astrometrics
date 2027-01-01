/**
 * @file ExposureRows.tsx
 * @description The exposure rows of a queue card, one short line each, such as "5 × 300 s L". A row
 * that can be changed is a button that loads it into the Image Planner. The Darks card uses them too.
 */
import React from 'react';
import { Button } from '../common/components/Button';
import type { ExposureLine } from './observationModel';

/** The most rows of one column of a card. */
const COLUMN_ROWS = 3;

/**
 * Names the classes of a card's rows: from the fourth row on they stand in two columns.
 * @param count How many places are filled.
 * @return The class names.
 */
export const exposureRowsClass = (count: number) => (
    count > COLUMN_ROWS ? 'exposure-rows exposure-rows--two' : 'exposure-rows'
);

interface Props {
    lines: ExposureLine[];
    /** The target, for the rows' names. */
    target: string;
    /** Loads the row into the Image Planner. Omit when the plan cannot change. */
    onPick?: (index: number) => void;
    /** The row loaded now, or null. */
    pickedIndex?: number | null;
    /** Shown in the place after the last line, such as the count of the rest. */
    more?: React.ReactNode;
}

/**
 * Shows the rows.
 * @param props See {@link Props}.
 * @return The list.
 */
export const ExposureRows: React.FC<Props> = ({ lines, target, onPick, pickedIndex = null, more = null }) => (
    <ul className={exposureRowsClass(lines.length + (more ? 1 : 0))} aria-label={`Exposures of ${target}`}>
        {lines.map(({ text, index, isFixed }) => (
            <li key={index} className="exposure-rows__row">
                {onPick && !isFixed ? (
                    <Button
                        variant="ghost"
                        size="small"
                        className="exposure-rows__pick"
                        aria-label={`Edit row ${index + 1} of ${target}: ${text}`}
                        aria-pressed={pickedIndex === index}
                        onClick={(event) => { event.stopPropagation(); onPick(index); }}
                    >
                        {text}
                    </Button>
                ) : <span className="exposure-rows__text">{text}</span>}
            </li>
        ))}
        {more && <li className="exposure-rows__row">{more}</li>}
    </ul>
);
