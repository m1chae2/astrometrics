/**
 * @fileoverview DefaultConfigurationControl: the "Default setup" row. One picker lists the stored
 * observatory configurations (camera, telescope and focal length). The pick is saved at once.
 */

import React from 'react';
import { PopoverSelect, type PopoverSelectOption } from '../../../common/components/PopoverSelect';
import { SettingsRow } from './SettingsRow';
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
        label: configuration.name || `${configuration.camera}@${configuration.focal_length_mm}mm`,
    }));

    return (
        <>
            <SettingsRow label="Default setup">
                <PopoverSelect
                    label="Default setup"
                    options={options}
                    selectedId={choices?.default_id ?? null}
                    onSelect={(id) => { if (id) void choose(id); }}
                    placeholder={choices ? 'Choose a setup' : 'Loading'}
                    disabled={!choices || saving || options.length === 0}
                    fill
                />
            </SettingsRow>
            {error && <div className="settings__help" role="alert">{error}</div>}
        </>
    );
};
