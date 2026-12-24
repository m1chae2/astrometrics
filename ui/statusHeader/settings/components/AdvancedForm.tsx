import { Checkbox } from '../../../common/components/Checkbox';
import { PopoverSelect } from '../../../common/components/PopoverSelect';
import { TextInput } from '../../../common/components/TextInput';
import { ConfigData } from '../utils/configUtils';
import { OfflineCatalogStatusLine } from './OfflineCatalogStatusLine';

interface AdvancedFormProps {
    configData: ConfigData;
    handleConfigChange: (section: string, key: string, value: string) => void;
    loadingConfig?: boolean;
}

const SIRIL_SECTION = 'Processing.Siril';
const PARALLELISM_SECTION = 'Processing.Parallelism';
const CATALOGS_SECTION = 'Catalogs';
const SIMBAD_SERVER_OPTIONS = [
    { id: 'simbad.harvard.edu', label: 'Harvard (simbad.harvard.edu)' },
    { id: 'simbad.cds.unistra.fr', label: 'Strasbourg (simbad.cds.unistra.fr)' },
];
const VIZIER_SERVER_OPTIONS = [
    { id: 'vizier.cfa.harvard.edu', label: 'Harvard (vizier.cfa.harvard.edu)' },
    { id: 'vizier.cds.unistra.fr', label: 'Strasbourg (vizier.cds.unistra.fr)' },
];

export const AdvancedForm: React.FC<AdvancedFormProps> = ({
    configData,
    handleConfigChange,
    loadingConfig = false,
}) => {
    return (
        <div className="settings__form">
            <h3>Advanced</h3>

            <div className="settings__divider">
                <h4>Siril</h4>
                <label className="settings__field">
                    <span className="settings__label">Stack Weight</span>
                    <TextInput
                        value={String(configData[SIRIL_SECTION]?.['stack_weight'] ?? '')}
                        onChange={(e) => handleConfigChange(SIRIL_SECTION, 'stack_weight', e.target.value)}
                        disabled={loadingConfig}
                    />
                    <div className="settings__help">Only for a Flatpak install of Siril, for example wfwhm.</div>
                </label>
            </div>

            <div className="settings__divider">
                <h4>Catalogs</h4>
                <OfflineCatalogStatusLine />
                <div className="settings__field settings__field--spaced">
                    <Checkbox
                        className="settings__field settings__field--row"
                        label="Ask SIMBAD online during analysis"
                        checked={configData[CATALOGS_SECTION]?.['ask_simbad_online'] === 'true'}
                        onChange={(e) => handleConfigChange(CATALOGS_SECTION, 'ask_simbad_online', e.target.checked ? 'true' : 'false')}
                        disabled={loadingConfig}
                    />
                    <div className="settings__help settings__help--checkbox">When off, analysis uses the offline catalogs.</div>
                </div>
                <div className="settings__field settings__field--spaced">
                    <span className="settings__label">SIMBAD Server</span>
                    <PopoverSelect
                        label="SIMBAD Server"
                        options={SIMBAD_SERVER_OPTIONS}
                        selectedId={String(configData[CATALOGS_SECTION]?.['simbad_preferred_server'] || 'simbad.harvard.edu')}
                        onSelect={(id) => handleConfigChange(CATALOGS_SECTION, 'simbad_preferred_server', id ?? 'simbad.harvard.edu')}
                        disabled={loadingConfig}
                    />
                </div>
                <div className="settings__field settings__field--spaced">
                    <span className="settings__label">VizieR Server</span>
                    <PopoverSelect
                        label="VizieR Server"
                        options={VIZIER_SERVER_OPTIONS}
                        selectedId={String(configData[CATALOGS_SECTION]?.['vizier_preferred_server'] || 'vizier.cfa.harvard.edu')}
                        onSelect={(id) => handleConfigChange(CATALOGS_SECTION, 'vizier_preferred_server', id ?? 'vizier.cfa.harvard.edu')}
                        disabled={loadingConfig}
                    />
                </div>
            </div>

            <div className="settings__divider">
                <h4>Parallelism</h4>
                <label className="settings__field">
                    <span className="settings__label">Workers per Job</span>
                    <TextInput
                        value={String(configData[PARALLELISM_SECTION]?.['workers_per_job'] ?? '')}
                        onChange={(e) => handleConfigChange(PARALLELISM_SECTION, 'workers_per_job', e.target.value)}
                        disabled={loadingConfig}
                    />
                    <div className="settings__help">A number, or auto.</div>
                </label>
                <label className="settings__field">
                    <span className="settings__label">Worker Niceness</span>
                    <TextInput
                        value={String(configData[PARALLELISM_SECTION]?.['worker_niceness'] ?? '')}
                        onChange={(e) => handleConfigChange(PARALLELISM_SECTION, 'worker_niceness', e.target.value)}
                        disabled={loadingConfig}
                    />
                </label>
                <label className="settings__field">
                    <span className="settings__label">Max Concurrent Jobs</span>
                    <TextInput
                        value={String(configData[PARALLELISM_SECTION]?.['max_concurrent_jobs'] ?? '')}
                        onChange={(e) => handleConfigChange(PARALLELISM_SECTION, 'max_concurrent_jobs', e.target.value)}
                        disabled={loadingConfig}
                    />
                </label>
            </div>
        </div>
    );
};
