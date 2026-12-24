/**
 * @fileoverview PhoneAccessControl: the "Phone" part of the General settings. It creates and removes the
 * key that lets a phone watch and control the telescope, and shows it as a QR code.
 */

import React, { useCallback, useEffect, useState } from 'react';
import { QRCodeSVG } from 'qrcode.react';
import { Button } from '../../../common/components/Button';
import {
    createPhoneKey,
    getPhoneAccess,
    PhoneAccess,
    removePhoneKey,
} from '../../../common/services/phoneAccessService';
import { buildPhoneLink } from '../utils/phoneLink';

/**
 * Shows the "Phone" settings. Without a key it offers to create one. With a key it shows the code to
 * scan with the phone, and offers a new key or no key.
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
        <div className="settings__divider settings__stack">
            <h4>Phone</h4>
            {!access && (
                <p className="settings__help-text">
                    {failed ? 'The phone settings could not be read.' : 'Reading the phone settings...'}
                </p>
            )}
            {access && (
                <p className="settings__help-text">
                    Use a phone on your home network to watch the telescope and running jobs, and to move and
                    control the telescope. Anyone who has the code can do the same. The connection is
                    encrypted.
                </p>
            )}
            {access && !access.key && (
                <div className="settings__action-row">
                    <Button fit disabled={busy} onClick={() => change(createPhoneKey)}>Create key</Button>
                </div>
            )}
            {access?.key && (
                <>
                    {access.isOpen && access.fingerprint ? (
                        <>
                            <p className="settings__help-text">Scan this code with the phone app.</p>
                            {/* No title: it would show a tooltip, and the label must not hold the key. */}
                            <QRCodeSVG
                                className="settings__qr"
                                value={buildPhoneLink(access, access.key, access.fingerprint)}
                                size={180}
                                level="M"
                                marginSize={4}
                                bgColor="var(--white)"
                                fgColor="var(--black)"
                                aria-label="QR code that sets up the phone app"
                            />
                        </>
                    ) : (
                        <p className="settings__help-text">{access.problem}</p>
                    )}
                    <p className="settings__help-text">A new key makes the old code stop working. A firewall on this computer may have to allow port {access.port}.</p>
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
