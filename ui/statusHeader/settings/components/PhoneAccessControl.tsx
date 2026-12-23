/**
 * @fileoverview PhoneAccessControl: the "Phone" part of the General settings. It creates, shows and
 * removes the key that lets a phone watch the telescope and the jobs. A phone cannot change anything.
 */

import React, { useCallback, useEffect, useState } from 'react';
import { Button } from '../../../common/components/Button';
import {
    createPhoneKey,
    getPhoneAccess,
    PhoneAccess,
    removePhoneKey,
} from '../../../common/services/phoneAccessService';

/**
 * Shows the "Phone" settings. Without a key it offers to create one. With a key it shows what to type
 * into the phone, and offers a new key or no key.
 * @return The section.
 */
export const PhoneAccessControl: React.FC = () => {
    const [access, setAccess] = useState<PhoneAccess | null>(null);
    const [failed, setFailed] = useState(false);
    const [busy, setBusy] = useState(false);

    useEffect(() => {
        let isMounted = true;
        getPhoneAccess()
            .then((result) => { if (isMounted) setAccess(result); })
            .catch(() => { if (isMounted) setFailed(true); });
        return () => { isMounted = false; };
    }, []);

    /** Runs a change of the key and shows its result. A failure is reported by `callBackend`. */
    const change = useCallback(async (request: () => Promise<PhoneAccess>) => {
        setBusy(true);
        try {
            setAccess(await request());
        } catch {
            // The failed call has already shown its message.
        } finally {
            setBusy(false);
        }
    }, []);

    return (
        <div className="settings__divider">
            <h4>Phone</h4>
            {!access && (
                <p className="settings__help-text">
                    {failed ? 'The phone settings could not be read.' : 'Reading the phone settings...'}
                </p>
            )}
            {access && !access.isNetworkOpen && (
                <p className="settings__help-text">
                    The backend is not open to the network, so a phone cannot connect now. Start the app
                    with its LAN option to open it.
                </p>
            )}
            {access && !access.key && (
                <>
                    <p className="settings__help-text">
                        A phone with the key can see the telescope status and running jobs, and cannot
                        change anything.
                    </p>
                    <div className="settings__action-row">
                        <Button fit disabled={busy} onClick={() => change(createPhoneKey)}>Create key</Button>
                    </div>
                </>
            )}
            {access?.key && (
                <>
                    <p className="settings__help-text">
                        Type these into the phone app. A new key makes the old one stop working.
                    </p>
                    <dl className="settings__details">
                        <dt>Host name</dt>
                        <dd>{access.hostName}</dd>
                        <dt>Address</dt>
                        <dd>{access.address ?? 'No network address'}</dd>
                        <dt>Port</dt>
                        <dd>{access.port}</dd>
                        <dt>Key</dt>
                        <dd>{access.key}</dd>
                    </dl>
                    <div className="settings__action-row">
                        <Button fit disabled={busy} onClick={() => change(createPhoneKey)}>New key</Button>
                        <Button fit variant="danger" disabled={busy} onClick={() => change(removePhoneKey)}>
                            Remove key
                        </Button>
                    </div>
                </>
            )}
        </div>
    );
};
