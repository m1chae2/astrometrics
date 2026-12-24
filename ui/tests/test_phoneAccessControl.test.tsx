/**
 * @fileoverview Unit tests for the "Phone" part of the General settings.
 */

import React from 'react';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { PhoneAccessControl } from '../statusHeader/settings/components/PhoneAccessControl';
import { createPhoneKey, getPhoneAccess, removePhoneKey } from '../common/services/phoneAccessService';

vi.mock('../common/services/phoneAccessService', () => ({
    getPhoneAccess: vi.fn(),
    createPhoneKey: vi.fn(),
    removePhoneKey: vi.fn(),
}));

const WITHOUT_KEY = {
    key: null, hostName: 'obs.local', address: '192.168.1.9', port: 5001, fingerprint: 'a-b_c', isOpen: false, problem: null,
};
const WITH_KEY = { ...WITHOUT_KEY, key: 'ABCD-EFGH-2345', isOpen: true };

describe('PhoneAccessControl', () => {
    beforeEach(() => vi.mocked(getPhoneAccess).mockResolvedValue(WITHOUT_KEY));
    afterEach(() => {
        cleanup();
        vi.clearAllMocks();
    });

    it('creates a key, shows the code and removes it', async () => {
        vi.mocked(createPhoneKey).mockResolvedValue(WITH_KEY);
        vi.mocked(removePhoneKey).mockResolvedValue(WITHOUT_KEY);
        render(<PhoneAccessControl />);

        fireEvent.click(await screen.findByRole('button', { name: 'Create key' }));
        const code = await screen.findByRole('img', { name: 'QR code that sets up the phone app' });
        // The key is in the code only: not in a title, a label or the text.
        expect(code.outerHTML).not.toContain('ABCD-EFGH-2345');
        expect(code.querySelector('title')).toBeNull();
        expect(screen.queryByText('ABCD-EFGH-2345')).toBeNull();
        expect(screen.getByText(/firewall/)).toBeTruthy();
        expect(screen.getByText(/old code stop working/)).toBeTruthy();
        fireEvent.click(screen.getByRole('button', { name: 'Remove key' }));
        expect(await screen.findByRole('button', { name: 'Create key' })).toBeTruthy();
    });

    it('shows the problem and no code while the phone port is closed', async () => {
        const problem = 'Port 5001 is used by another program.';
        vi.mocked(getPhoneAccess).mockResolvedValue({ ...WITH_KEY, isOpen: false, problem, address: null });
        render(<PhoneAccessControl />);
        expect(await screen.findByText(problem)).toBeTruthy();
        expect(screen.queryByRole('img')).toBeNull();
        expect(screen.getByRole('button', { name: 'New key' })).toBeTruthy();
    });
});
