/**
 * @file WarningList.tsx
 * @description The names of what is wrong with a result, under the heading "Warnings". Each name has
 * a colored symbol before it and keeps the normal text color. With nothing wrong it draws nothing.
 */
import React from 'react';
import './WarningList.css';

/** The warning sign, asked to be drawn as text and not as a picture. */
const WARNING_SYMBOL = '⚠\uFE0E';

interface WarningListProps {
    /** A few words for each thing that is wrong, such as "Stars stretched". */
    warnings: readonly string[];
}

/**
 * A short list of warnings, or nothing when the list is empty.
 */
export const WarningList: React.FC<WarningListProps> = ({ warnings }) => {
    if (warnings.length === 0) return null;
    return (
        <div className="warning-list">
            <span className="warning-list__heading">Warnings</span>
            <ul>
                {warnings.map((warning) => (
                    <li key={warning}>
                        <span className="warning-list__symbol" aria-hidden="true">{WARNING_SYMBOL}</span>
                        {warning}
                    </li>
                ))}
            </ul>
        </div>
    );
};
