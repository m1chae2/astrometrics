import { Checkbox } from '../../../common/components/Checkbox';
import { TextInput } from '../../../common/components/TextInput';
import { SettingsRow } from './SettingsRow';
import { ObservatorySourceControl } from './ObservatorySourceControl';
import { ConfigData } from '../utils/configUtils';

interface ObservatoryFormProps {
    configData: ConfigData;
    handleConfigChange: (section: string, key: string, value: string) => void;
    loadingConfig?: boolean;
    controllerModeEnabled: boolean;
    isChangingControlMode: boolean;
    onSetControlMode: (enterController: boolean) => void;
    /** True while the form has changes that are not saved. */
    hasUnsavedChanges?: boolean;
}

const TELESCOPE_SECTION = 'Observatory.Telescope';
const CONSTRAINTS_SECTION = 'Observatory.Constraints';
const FILTERS_SECTION = 'Observatory.Filters';

export const ObservatoryForm: React.FC<ObservatoryFormProps> = ({
    configData,
    handleConfigChange,
    loadingConfig = false,
    controllerModeEnabled,
    isChangingControlMode,
    onSetControlMode,
    hasUnsavedChanges = false,
}) => {
    return (
        <div className="settings__form">
            <h3>Observatory</h3>

            <div className="settings__divider">
                <h4>Telescope Connection</h4>
                <ObservatorySourceControl hasUnsavedChanges={hasUnsavedChanges} />
                <SettingsRow label="Mount Hostname" isInput>
                    <TextInput
                        value={String(configData[TELESCOPE_SECTION]?.['hostname'] ?? '')}
                        onChange={(e) => handleConfigChange(TELESCOPE_SECTION, 'hostname', e.target.value)}
                        disabled={loadingConfig}
                    />
                </SettingsRow>
                <SettingsRow label="INDI Port" isInput>
                    <TextInput
                        value={String(configData[TELESCOPE_SECTION]?.['indi_port'] ?? '')}
                        onChange={(e) => handleConfigChange(TELESCOPE_SECTION, 'indi_port', e.target.value)}
                        disabled={loadingConfig}
                    />
                </SettingsRow>
                <label className="settings__field">
                    <span className="settings__label">Remote Pictures Path</span>
                    <TextInput
                        value={String(configData[TELESCOPE_SECTION]?.['remote_pictures_path'] ?? '')}
                        onChange={(e) => handleConfigChange(TELESCOPE_SECTION, 'remote_pictures_path', e.target.value)}
                        disabled={loadingConfig}
                    />
                </label>
            </div>

            <div className="settings__divider">
                <h4>Altitude Constraints</h4>
                <SettingsRow label="Minimum Altitude (deg)" isInput>
                    <TextInput
                        value={String(configData[CONSTRAINTS_SECTION]?.['min_altitude'] ?? '')}
                        onChange={(e) => handleConfigChange(CONSTRAINTS_SECTION, 'min_altitude', e.target.value)}
                        disabled={loadingConfig}
                    />
                </SettingsRow>
                <SettingsRow label="Maximum Altitude (deg)" isInput>
                    <TextInput
                        value={String(configData[CONSTRAINTS_SECTION]?.['max_altitude'] ?? '')}
                        onChange={(e) => handleConfigChange(CONSTRAINTS_SECTION, 'max_altitude', e.target.value)}
                        disabled={loadingConfig}
                    />
                </SettingsRow>
            </div>

            <div className="settings__divider">
                <h4>Filters</h4>
                <SettingsRow label="Available Filters" hint="Separated by commas" isInput>
                    <TextInput
                        value={String(configData[FILTERS_SECTION]?.['available'] ?? '')}
                        onChange={(e) => handleConfigChange(FILTERS_SECTION, 'available', e.target.value)}
                        disabled={loadingConfig}
                    />
                </SettingsRow>
            </div>

            <div className="settings__divider">
                <h4>Safety</h4>
                <div>
                    <Checkbox
                        className="settings__field settings__field--row"
                        label="Allow Telescope Commands"
                        checked={controllerModeEnabled} onChange={(e) => onSetControlMode(e.target.checked)} disabled={loadingConfig || isChangingControlMode}
                    />
                    <div className="settings__help settings__help--checkbox">When off, the app only watches the telescope.</div>
                </div>
            </div>
        </div>
    );
};
