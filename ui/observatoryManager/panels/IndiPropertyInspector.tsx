/**
 * @file IndiPropertyInspector.tsx
 * @description The settings of one device. The main ones are shown; the others are under "Advanced".
 */

import React, { useState } from 'react';
import { Button } from '../../common/components/Button';
import { IndiPropertyData } from '../../common/types/indiTypes';
import { IndiPropertyItem } from './IndiPropertyItem';
import '../../common/styles/scrollbars.css';
import './IndiPropertyInspector.css';

/** The group that devices give their everyday settings. */
const MAIN_GROUP = 'Main Control';

/** Properties of {@link IndiPropertyInspector}. */
export interface IndiPropertyInspectorProps {
    properties: Record<string, IndiPropertyData>;
    selectedDevice: string;
    /** Whether the values can only be read. */
    disabled?: boolean;
    /** True while a session holds the equipment: a disconnected device can still be connected. */
    connectAllowed?: boolean;
    onApply: (device: string, prop: string, val: string, element?: string) => void;
}

/**
 * IndiPropertyInspector Component
 *
 * Renders a list of INDI properties for a selected device.
 * Dynamically renders components based on property type (Text, Number, Switch, Light).
 * Give it the device as its `key`, so "Advanced" starts closed for each device.
 */
export const IndiPropertyInspector: React.FC<IndiPropertyInspectorProps> = ({
    properties,
    selectedDevice,
    disabled,
    connectAllowed,
    onApply,
}) => {
    const [isAdvancedOpen, setIsAdvancedOpen] = useState(false);
    const propKeys = Object.keys(properties);

    if (propKeys.length === 0) {
        return (
            <div id="indi-no-properties" className="indi-properties__empty">
                No properties found for this device.
            </div>
        );
    }

    const isDisconnected = properties['CONNECTION']?.elements?.['CONNECT'] === 'Off';

    /** Draws one setting. */
    const renderProperty = (key: string) => {
        const p = properties[key];
        return (
            <IndiPropertyItem
                key={key}
                name={key}
                type={p.type || 'Text'}
                label={p.label || key}
                value={p.value}
                elements={p.elements}
                perm={p.perm}
                disabled={disabled}
                enabledElement={connectAllowed && isDisconnected && key === 'CONNECTION' ? 'CONNECT' : undefined}
                onApply={(val, element) => onApply(selectedDevice, key, val, element)}
            />
        );
    };

    /** Gives the group of a setting; one with no group counts as main. */
    const groupOf = (key: string): string => (properties[key]['group'] as string | undefined) || MAIN_GROUP;

    // A device that names no main group has nothing to choose by, so everything is shown.
    const hasMainGroup = propKeys.some((key) => properties[key]['group'] === MAIN_GROUP);
    const mainKeys = hasMainGroup ? propKeys.filter((key) => groupOf(key) === MAIN_GROUP) : propKeys;
    const advancedKeys = hasMainGroup ? propKeys.filter((key) => groupOf(key) !== MAIN_GROUP) : [];
    const advancedGroups = [...new Set(advancedKeys.map(groupOf))];

    return (
        <div id="indi-property-list" className="indi-properties">
            {mainKeys.map(renderProperty)}
            {advancedKeys.length > 0 && (
                <Button variant="ghost" aria-expanded={isAdvancedOpen} onClick={() => setIsAdvancedOpen(!isAdvancedOpen)}>
                    Advanced
                </Button>
            )}
            {isAdvancedOpen && advancedGroups.map((group) => (
                <section key={group}>
                    <h4 className="indi-properties__group">{group}</h4>
                    {advancedKeys.filter((key) => groupOf(key) === group).map(renderProperty)}
                </section>
            ))}
        </div>
    );
};
