import React from 'react';
import { Button } from '../../common/components/Button';
import './IndiPropertyItem.css';

export interface IndiSwitchPropertyProps {
    name: string;
    label?: string;
    elements?: Record<string, unknown>;
    perm?: string;
    /** True while the app may not command the equipment, or while a past night is shown. */
    disabled?: boolean;
    /** The one switch that stays on while the others are greyed, such as CONNECT during a session. */
    enabledElement?: string;
    onApply: (elName: string, val: string) => void;
}

/**
 * IndiSwitchProperty Component
 *
 * Handles rendering and toggling of INDI Switch properties.
 * The switches are greyed while `disabled`, because a toggle would change the live device.
 */
export const IndiSwitchProperty: React.FC<IndiSwitchPropertyProps> = ({
    name,
    label,
    elements,
    perm,
    disabled = false,
    enabledElement,
    onApply,
}) => {
    const canEdit = perm !== 'ro';
    const safeName = name.replace(/\s+/g, '-');
    const elKeys = elements ? Object.keys(elements) : [];

    return (
        <div id={`indi-prop-${safeName}`} className="indi-property">
            <div id={`label-prop-${safeName}`} className="indi-property__label">{label || name}</div>
            <div id={`indi-switch-grid-${safeName}`} className="indi-property__switches">
                {elKeys.map(el => {
                    const isOn = elements![el] === 'On' || elements![el] === true;
                    const safeEl = el.replace(/\s+/g, '-');
                    const isOff = disabled && el !== enabledElement;
                    return (
                        <Button
                            key={el}
                            id={`btn-switch-${safeName}-${safeEl}`}
                            variant={isOn ? 'primary' : 'secondary'}
                            size="small"
                            onClick={() => canEdit && !isOff && onApply(el, 'On')}
                            disabled={isOff}
                        >
                            {el}
                        </Button>
                    );
                })}
            </div>
        </div>
    );
};
