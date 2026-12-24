/**
 * @fileoverview The link a phone reads from the QR code, so that nothing has to be typed on it.
 */

import { PhoneAccess } from '../../../common/services/phoneAccessService';

/**
 * Builds the link the phone app is set up with. Every value is percent-encoded (a space is `%20`).
 * The link holds the key: never log it or put it in a title or a text alternative.
 *
 * @param access The connection details. The address is left out when it is not known.
 * @param key The phone key, as XXXX-XXXX-XXXX.
 * @param fingerprint The SHA-256 of the computer's certificate, which the phone checks.
 * @return The `astrometrics-phone://connect` link.
 */
export function buildPhoneLink(access: Pick<PhoneAccess, 'hostName' | 'address' | 'port'>, key: string, fingerprint: string): string {
    const values: [string, string][] = [
        ['v', '2'],
        ['name', access.hostName.replace(/\.local$/, '')],
        ['host', access.hostName],
        ...(access.address ? [['address', access.address] as [string, string]] : []),
        ['port', String(access.port)],
        ['key', key],
        ['fp', fingerprint],
    ];
    const query = values.map(([name, value]) => `${name}=${encodeURIComponent(value)}`).join('&');
    return `astrometrics-phone://connect?${query}`;
}
