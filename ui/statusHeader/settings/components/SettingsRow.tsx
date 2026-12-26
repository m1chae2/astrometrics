/**
 * @fileoverview SettingsRow: one short setting on one row, its name on the left and its control on the
 * right. Long values, such as paths, keep a box of their own under their name.
 */

import React from 'react';

export interface SettingsRowProps {
    /** The name of the setting. */
    label: string;
    /** A few words needed to fill it in, shown small under the name. Optional. */
    hint?: string;
    /** What is wrong with the value, shown under the name while it is. Optional. */
    error?: string;
    /** True when the control is a text or number box, so that a click on the name goes to the box. */
    isInput?: boolean;
    /** The control. */
    children: React.ReactNode;
}

/**
 * Shows one setting on one row.
 *
 * @param props See {@link SettingsRowProps}.
 * @return The row.
 */
export const SettingsRow: React.FC<SettingsRowProps> = ({ label, hint, error, isInput = false, children }) => {
    const Row = isInput ? 'label' : 'div';
    return (
        <Row className="settings__row">
            <span>
                <span>{label}</span>
                {hint && <span className="settings__row-hint">{hint}</span>}
                {error && <span className="settings__row-error" role="alert">{error}</span>}
            </span>
            <span className="settings__row-control">{children}</span>
        </Row>
    );
};
