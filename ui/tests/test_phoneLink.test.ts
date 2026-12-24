/**
 * @fileoverview Unit tests for the link in the phone's QR code.
 */

import { describe, expect, it } from 'vitest';
import { buildPhoneLink } from '../statusHeader/settings/utils/phoneLink';

describe('buildPhoneLink', () => {
    it('writes every value in order and percent-encoded', () => {
        const access = { hostName: 'My Laptop.local', address: '192.168.1.9', port: 5001 };
        expect(buildPhoneLink(access, 'ABCD-EFGH-2345', 'a-b_c')).toBe(
            'astrometrics-phone://connect?v=2&name=My%20Laptop&host=My%20Laptop.local'
            + '&address=192.168.1.9&port=5001&key=ABCD-EFGH-2345&fp=a-b_c',
        );
    });

    it('leaves the address out when it is not known', () => {
        const link = buildPhoneLink({ hostName: 'obs.local', address: null, port: 5001 }, 'ABCD-EFGH-2345', 'a-b_c');
        expect(link).toBe('astrometrics-phone://connect?v=2&name=obs&host=obs.local&port=5001&key=ABCD-EFGH-2345&fp=a-b_c');
    });
});
