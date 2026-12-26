import { Checkbox } from '../../../common/components/Checkbox';
import { TextInput } from '../../../common/components/TextInput';
import { SettingsRow } from './SettingsRow';
import { ObservatorySourceControl } from './ObservatorySourceControl';
import { ConfigData } from '../utils/configUtils';
import { useAstrometrics } from '../../../common/context/AstrometricsContext';
import { UseCurrentLocation } from './UseCurrentLocation';
import { LOCATION_SECTION, shownSiteValue, siteErrors, type SiteKey } from '../utils/siteLocation';

interface ObservatoryFormProps {
    configData: ConfigData;
    handleConfigChange: (section: string, key: string, value: string) => void;
    loadingConfig?: boolean;
    controllerModeEnabled: boolean;
    isChangingControlMode: boolean;
    onSetControlMode: (enterController: boolean) => void;
    /** The values the user changed and has not saved. */
    configPatch?: ConfigData;
    /** True while the form has changes that are not saved. */
    hasUnsavedChanges?: boolean;
}

const TELESCOPE_SECTION = 'Observatory.Telescope';
const FILTERS_SECTION = 'Observatory.Filters';

/** The fields of the observatory's location, in order. */
const LOCATION_FIELDS: [SiteKey, string][] = [
    ['latitude', 'Latitude (°)'],
    ['longitude', 'Longitude (°)'],
    ['elevation', 'Elevation (m)'],
];

export const ObservatoryForm: React.FC<ObservatoryFormProps> = ({
    configData,
    handleConfigChange,
    loadingConfig = false,
    controllerModeEnabled,
    isChangingControlMode,
    onSetControlMode,
    hasUnsavedChanges = false,
    configPatch = {},
}) => {
    // The telescope was told where it is when the session began, so the location waits for the session to end.
    const isSessionOn = !!useAstrometrics().session?.controlsLocked;
    const locationErrors = siteErrors(configData, configPatch);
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
                <h4>Location</h4>
                {LOCATION_FIELDS.map(([key, label]) => (
                    <SettingsRow key={key} label={label} error={locationErrors[key]} isInput>
                        <TextInput
                            inputMode="decimal"
                            aria-label={label}
                            aria-invalid={!!locationErrors[key]}
                            value={shownSiteValue(configData, configPatch, key)}
                            onChange={(e) => handleConfigChange(LOCATION_SECTION, key, e.target.value)}
                            disabled={loadingConfig || isSessionOn}
                        />
                    </SettingsRow>
                ))}
                <UseCurrentLocation
                    onFill={(key, value) => handleConfigChange(LOCATION_SECTION, key, value)}
                    disabled={loadingConfig || isSessionOn}
                />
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
