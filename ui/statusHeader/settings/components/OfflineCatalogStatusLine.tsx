/**
 * @fileoverview OfflineCatalogStatusLine: one status line in Settings that says which offline catalogs
 * (star types, star names, variable stars, Siril's Gaia stars and the Gaia stars saved by the app) are on
 * this computer. A missing catalog is a status, not an error: the chip is a warning and the hint says
 * which script to run.
 */

import React from 'react';
import { useQuery } from '@tanstack/react-query';
import { StatusChip } from '../../../common/components/StatusChip';
import { callBackend } from '../../../common/services/backendApi';
import type { OfflineCatalogEntry } from '../../../common/types/backendTypes';

/** The query key of the offline catalog report. */
export const OFFLINE_CATALOG_QUERY_KEY = ['offlineCatalogStatus'] as const;

/**
 * Describes one catalog for the details list, for example "Skiff: present, 2026-12-17, 97,000 rows".
 *
 * @param entry One catalog of the report.
 * @return The text.
 */
export function describeCatalog(entry: OfflineCatalogEntry): string {
    if (!entry.present) return `${entry.label}: missing`;
    const parts = ['present'];
    if (entry.file_date) parts.push(entry.file_date);
    if (entry.row_count != null) parts.push(`${entry.row_count.toLocaleString('en-US')} records`);
    return `${entry.label}: ${parts.join(', ')}`;
}

/**
 * Shows the offline catalog status line.
 *
 * @return The line: a chip that counts the catalogs present, with the list in its popover, and the hint
 *     when one is missing. A report that cannot be read shows a neutral chip.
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
        return <StatusChip status="neutral" label="Offline catalogs: status unavailable" />;
    }
    if (!data) {
        return <StatusChip status="neutral" label="Offline catalogs: checking" />;
    }

    const presentCount = data.catalogs.filter((entry) => entry.present).length;
    const total = data.catalogs.length;
    const allPresent = presentCount === total;
    const details = (
        <ul>
            {data.catalogs.map((entry) => (
                <li key={entry.key}>{describeCatalog(entry)}</li>
            ))}
        </ul>
    );
    return (
        <div className="settings__field settings__field--spaced">
            <span className="settings__label">Offline catalogs</span>
            <StatusChip
                status={allPresent ? 'ok' : 'warning'}
                label={`${presentCount} of ${total} present`}
                details={details}
            />
            {!allPresent && data.hint ? <div className="settings__help">{data.hint}</div> : null}
        </div>
    );
};
