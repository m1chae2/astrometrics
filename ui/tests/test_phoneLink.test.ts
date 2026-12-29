/**
 * @fileoverview Unit tests for the link in the phone's QR code.
 */

import { describe, expect, it } from 'vitest';
import { buildPhoneLink } from '../statusHeader/settings/utils/phoneLink';

describe('buildPhoneLink', () => {
    it('writes every value in order and percent-encoded', () => {
        const access = { host_name: 'My Laptop.local', address: '192.168.1.9', port: 5000 };
        expect(buildPhoneLink(access, 'ABCD-EFGH-2345')).toBe(
            'astrometrics-phone://connect?v=1&name=My%20Laptop&host=My%20Laptop.local'
            + '&address=192.168.1.9&port=5000&key=ABCD-EFGH-2345',
        );
    });

    it('leaves the address out when it is not known', () => {
        const link = buildPhoneLink({ host_name: 'obs.local', address: null, port: 5000 }, 'ABCD-EFGH-2345');
        expect(link).toBe('astrometrics-phone://connect?v=1&name=obs&host=obs.local&port=5000&key=ABCD-EFGH-2345');
    });
});
