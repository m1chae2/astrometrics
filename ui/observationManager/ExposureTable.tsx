/**
 * @file ExposureTable.tsx
 * @description The exposure rows of an opened observation, as a table: Type, Filter, Count, Exposure and
 * Delay, then a pencil that loads the row into the Image Planner and a button that removes it. A click
 * on a row loads it too.
 */
import React from 'react';
import { Button } from '../common/components/Button';
import type { ExposureRequest, FrameType } from '../common/types/backendTypes';
import { filterLabel, labelFromFrameType } from './observationModel';
import '../common/styles/tables.css';

interface Props {
    rows: ExposureRequest[];
    /** The target, for the table's and the buttons' names. */
    target: string;
    /** Loads the row into the Image Planner. Omit when the plan cannot change. */
    onEdit?: (index: number) => void;
    /** Removes the row. Omit when the plan cannot change. */
    onRemove?: (index: number) => void;
    /** The row loaded into the Image Planner, or null. */
    pickedIndex?: number | null;
}

/**
 * Shows the table.
 * @param props See {@link Props}.
 * @return The table.
 */
export const ExposureTable: React.FC<Props> = ({ rows, target, onEdit, onRemove, pickedIndex = null }) => (
    <table className="data-table exposure-table" aria-label={`Exposures of ${target}`}>
        <thead>
            <tr>
                <th>Type</th>
                <th>Filter</th>
                <th className="exposure-table__number">Count</th>
                <th className="exposure-table__number">Exposure</th>
                <th className="exposure-table__number">Delay</th>
                {(onEdit || onRemove) && <th className="exposure-table__actions" aria-label="Actions" />}
            </tr>
        </thead>
        <tbody>
            {rows.map((row, index) => (
                <tr
                    key={index}
                    className={onEdit ? 'exposure-table__row' : undefined}
                    data-picked={pickedIndex === index ? 'true' : undefined}
                    onClick={onEdit ? (event) => { event.stopPropagation(); onEdit(index); } : undefined}
                >
                    <td>{labelFromFrameType((row.frameType ?? 'LIGHT') as FrameType)}</td>
                    <td>{filterLabel(String(row.filter ?? ''))}</td>
                    <td className="exposure-table__number">{row.count}</td>
                    <td className="exposure-table__number">{row.exposureS} s</td>
                    <td className="exposure-table__number">{row.delayS ?? 0} s</td>
                    {(onEdit || onRemove) && (
                        <td className="exposure-table__actions">
                            {onEdit && (
                                <Button
                                    variant="ghost"
                                    size="square"
                                    className="exposure-rows__button"
                                    aria-label={`Edit row ${index + 1} of ${target}`}
                                    onClick={(event) => { event.stopPropagation(); onEdit(index); }}
                                >
                                    <span aria-hidden="true">✎</span>
                                </Button>
                            )}
                            {onRemove && (
                                <Button
                                    variant="ghost"
                                    size="square"
                                    className="exposure-rows__button"
                                    aria-label={`Remove row ${index + 1} of ${target}`}
                                    onClick={(event) => { event.stopPropagation(); onRemove(index); }}
                                >
                                    <span aria-hidden="true">✕</span>
                                </Button>
                            )}
                        </td>
                    )}
                </tr>
            ))}
        </tbody>
    </table>
);
