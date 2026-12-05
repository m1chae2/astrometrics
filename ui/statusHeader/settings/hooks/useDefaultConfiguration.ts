/**
 * @fileoverview Hook for the "Default configuration" setting: the stored observatory configuration the app
 * uses where information is missing and opens its screens on.
 */

import { useCallback, useState } from 'react';
import { useBackendFetch } from '../../../common/hooks/useBackendFetch';
import type { ObservatoryConfigurationChoices } from '../../../common/services/backendApi';
import {
    listObservatoryConfigurations,
    setDefaultObservatoryConfiguration,
} from '../../../common/services/observatoryService';

/** What the hook offers the Settings screen. */
export interface DefaultConfigurationControl {
    /** The stored configurations and the default's id, or null until the backend answers. */
    choices: ObservatoryConfigurationChoices | null;
    /** The text of the last failed read or save, or null. */
    error: string | null;
    /** True while a new default is being saved. */
    saving: boolean;
    /** Saves a configuration as the default, then reads the list again. */
    choose: (configurationId: string) => Promise<void>;
}

/**
 * Reads the stored configurations and saves the default one.
 *
 * @param enabled False to skip the read (for a hidden panel).
 * @return The choices and the action.
 */
export function useDefaultConfiguration(enabled = true): DefaultConfigurationControl {
    const [reloadKey, setReloadKey] = useState(0);
    const [saving, setSaving] = useState(false);
    const [saveError, setSaveError] = useState<string | null>(null);
    const { data, error } = useBackendFetch<ObservatoryConfigurationChoices>(
        (signal) => listObservatoryConfigurations({ signal }),
        [reloadKey, enabled],
        { enabled, errorMessage: 'Failed to load the observatory configurations' },
    );

    const choose = useCallback(async (configurationId: string) => {
        setSaveError(null);
        setSaving(true);
        try {
            const saved = await setDefaultObservatoryConfiguration(configurationId);
            if (!saved) setSaveError('That configuration is not stored.');
            setReloadKey((key) => key + 1);
        } catch (failure) {
            setSaveError(failure instanceof Error ? failure.message : String(failure));
        } finally {
            setSaving(false);
        }
    }, []);

    return { choices: data, error: saveError ?? error, saving, choose };
}
