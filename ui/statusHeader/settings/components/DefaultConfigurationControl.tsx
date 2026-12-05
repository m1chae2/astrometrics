/**
 * @fileoverview DefaultConfigurationControl: the "Default configuration" setting. One picker lists the stored
 * observatory configurations (camera, telescope and focal length). The pick is saved at once.
 */

import React from 'react';
import { PopoverSelect, type PopoverSelectOption } from '../../../common/components/PopoverSelect';
import { useDefaultConfiguration } from '../hooks/useDefaultConfiguration';

/**
 * Shows the picker for the default observatory configuration. The default fills in missing information
 * (a frame with no camera, a plate-solve scale) and is what the screens open on. It never picks the stack of a run.
 *
 * @return The control.
 */
export const DefaultConfigurationControl: React.FC = () => {
    const { choices, error, saving, choose } = useDefaultConfiguration();

    const options: PopoverSelectOption[] = (choices?.configurations ?? []).map((configuration) => ({
        id: configuration.id,
        label: configuration.name || `${configuration.camera}@${configuration.focalLengthMm}mm`,
        detail: `${configuration.camera} on ${configuration.telescope}, ${configuration.focalLengthMm} mm`,
    }));

    return (
        <div className="settings__group">
            <PopoverSelect
                label="Default configuration"
                options={options}
                selectedId={choices?.defaultId ?? null}
                onSelect={(id) => { if (id) void choose(id); }}
                placeholder={choices ? 'Choose a configuration' : 'Loading'}
                disabled={!choices || saving || options.length === 0}
            />
            <div className="settings__help" style={{ marginLeft: 0 }}>
                The configuration used where information is missing, and the one the screens open on.
                It is also the equipment on the telescope when the settings list it.
            </div>
            {error && <div className="settings__help" role="alert" style={{ marginLeft: 0 }}>{error}</div>}
        </div>
    );
};
