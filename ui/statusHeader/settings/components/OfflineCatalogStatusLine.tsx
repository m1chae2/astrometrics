/**
 * @fileoverview OfflineCatalogStatusLine: one status line in Settings that says which offline catalogs
 * (star types, star names, variable stars, Siril's Gaia stars and the Gaia stars saved by the app) are on
 * this computer. A missing catalog is a status, not an error: the chip is a warning.
 * How to get the catalogs is in the installation page of the manual.
 */

import React from 'react';
import { useQuery } from '@tanstack/react-query';
import { StatusChip } from '../../../common/components/StatusChip';
import { callBackend } from '../../../common/services/backendApi';
import { SettingsRow } from './SettingsRow';
import type { OfflineCatalogEntry } from '../../../common/types/backendTypes';

/** The query key of the offline catalog report. */
export const OFFLINE_CATALOG_QUERY_KEY = ['offlineCatalogStatus'] as const;

/** Plain names for the catalogs. The report's own labels name the source files. */
const CATALOG_NAMES: Record<string, string> = {
    skiff: 'Spectral types',
    iau: 'Star names',
    vsx: 'Variable stars',
    openngc: 'NGC, IC and Messier',
    openngc_addendum: 'Other deep-sky objects',
    stellarium: 'Nebula shapes',
    hipparcos: 'Hipparcos stars',
    bsc: 'Bright stars',
    siril_gaia: 'Gaia for Siril',
    gaia_tiles: 'Saved Gaia stars',
};

/**
 * Gives the plain name of a catalog.
 *
 * @param entry One catalog of the report.
 * @return The name; for a catalog without a plain name, its own label without the part in brackets.
 */
export function catalogName(entry: OfflineCatalogEntry): string {
    return CATALOG_NAMES[entry.key] ?? entry.label.replace(/\s*\([^)]*\)\s*$/, '');
}

/**
 * Shows the offline catalog status line.
 *
 * @return The line: a chip that counts the catalogs present, with the list in its popover.
 *     A report that cannot be read shows a neutral chip.
 */
export const OfflineCatalogStatusLine: React.FC = () => {
    const { data, isSuccess } = useQuery({
        queryKey: OFFLINE_CATALOG_QUERY_KEY,
        // A report that cannot be read is a status ("unavailable"), not an error to raise.
        queryFn: async () => {
            try {
                return await callBackend('system:catalog_status', {}, { silent: true });
            } catch {
                return null;
            }
        },
        retry: false,
        staleTime: 60_000,
    });

    if (isSuccess && !data) {
        return <SettingsRow label="Offline catalogs"><div className="settings__row-start"><StatusChip status="neutral" label="Unavailable" /></div></SettingsRow>;
    }
    if (!data) {
        return <SettingsRow label="Offline catalogs"><div className="settings__row-start"><StatusChip status="neutral" label="Checking" /></div></SettingsRow>;
    }

    const presentCount = data.catalogs.filter((entry) => entry.present).length;
    const total = data.catalogs.length;
    const allPresent = presentCount === total;
    const details = (
        <ul className="settings__catalogs">
            {data.catalogs.map((entry) => (
                <li key={entry.key}>
                    <span>{catalogName(entry)}</span>
                    <span className="settings__catalog-state">{entry.present ? 'Installed' : 'Missing'}</span>
                </li>
            ))}
        </ul>
    );
    return (
        <SettingsRow label="Offline catalogs">
            <div className="settings__row-start">
                <StatusChip
                    status={allPresent ? 'ok' : 'warning'}
                    label={`${presentCount} of ${total} installed`}
                    details={details}
                />
            </div>
        </SettingsRow>
    );
};
