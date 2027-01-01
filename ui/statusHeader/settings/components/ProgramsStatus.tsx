/**
 * @fileoverview ProgramsStatus: shows which image programs (Siril, GraXpert and StarNet) are on this computer.
 * A missing program is a status, not an error: its row is a warning chip with a link to the download page.
 */

import React from 'react';
import { useQuery } from '@tanstack/react-query';
import { ExternalLink } from '../../../common/components/ExternalLink';
import { StatusChip } from '../../../common/components/StatusChip';
import { callBackend } from '../../../common/services/backendApi';
import { SettingsRow } from './SettingsRow';

/** The query key of the program report. */
export const PROGRAMS_QUERY_KEY = ['outsidePrograms'] as const;

/**
 * Shows one row for each program.
 *
 * @return The rows, or nothing while the backend has not answered.
 */
export const ProgramsStatus: React.FC = () => {
    const { data } = useQuery({
        queryKey: PROGRAMS_QUERY_KEY,
        // A report that cannot be read is a status, not an error to raise.
        queryFn: async () => {
            try {
                return await callBackend('system:programs', {}, { silent: true });
            } catch {
                return null;
            }
        },
        retry: false,
        refetchOnWindowFocus: true,
    });
    if (!data) return null;
    const isAnyMissing = data.some((program) => !program.is_found);
    return (
        <>
            {data.map((program) => (
                <SettingsRow key={program.name} label={program.name} hint={program.purpose}>
                    <div className="settings__row-start">
                        {!program.is_found && <ExternalLink href={program.download_url}>Get {program.name}</ExternalLink>}
                        <StatusChip status={program.is_found ? 'ok' : 'warning'} label={program.is_found ? 'Installed' : 'Not found'} />
                    </div>
                </SettingsRow>
            ))}
            {isAnyMissing && (
                <div className="settings__help">
                    On Windows, Astrometrics looks for Siril when it starts, and uses the GraXpert and StarNet that are
                    set in Siril&apos;s preferences.
                </div>
            )}
        </>
    );
};
