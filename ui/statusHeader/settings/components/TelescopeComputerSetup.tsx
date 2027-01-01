/**
 * @fileoverview TelescopeComputerSetup: the settings row for the step of the telescope computer's setup that
 * needs the user's password. The row shows only while such a step is missing. It opens a terminal, or where
 * none can open, shows the command to copy.
 */

import React, { useEffect, useState } from 'react';
import { Button } from '../../../common/components/Button';
import { ComputerSetup, getComputerSetup, openComputerSetup } from '../../../common/services/computerSetupService';
import { SettingsRow } from './SettingsRow';

/**
 * Shows the row, or nothing when no step is missing.
 * @return The row.
 */
export const TelescopeComputerSetup: React.FC = () => {
    const [setup, setSetup] = useState<ComputerSetup | null>(null);

    useEffect(() => {
        let isMounted = true;
        /** Asks again, as after a step was done in the terminal. */
        const load = () => {
            getComputerSetup()
                .then((result) => { if (isMounted) setSetup(result); })
                .catch(() => { /* The row stays as it was while the backend cannot be asked. */ });
        };
        load();
        window.addEventListener('focus', load);
        return () => {
            isMounted = false;
            window.removeEventListener('focus', load);
        };
    }, []);

    const command = setup?.command;
    if (!command) {
        return null;
    }
    return (
        <SettingsRow label="Telescope computer setup">
            {setup.can_open_terminal ? (
                // A failed call has already shown its message.
                <Button fit onClick={() => { openComputerSetup().catch(() => undefined); }}>
                    Open setup terminal
                </Button>
            ) : (
                <div className="settings__command">
                    <code>{command}</code>
                    <Button fit onClick={() => { void navigator.clipboard.writeText(command); }}>Copy</Button>
                </div>
            )}
        </SettingsRow>
    );
};
