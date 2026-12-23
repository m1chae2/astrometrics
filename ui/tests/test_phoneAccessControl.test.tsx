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
    key: null, hostName: 'obs.local', address: '192.168.1.9', port: 5000, isNetworkOpen: true,
};
const WITH_KEY = { ...WITHOUT_KEY, key: 'ABCD-EFGH-2345' };

describe('PhoneAccessControl', () => {
    beforeEach(() => vi.mocked(getPhoneAccess).mockResolvedValue(WITHOUT_KEY));
    afterEach(() => {
        cleanup();
        vi.clearAllMocks();
    });

    it('creates a key, shows the details and removes it', async () => {
        vi.mocked(createPhoneKey).mockResolvedValue(WITH_KEY);
        vi.mocked(removePhoneKey).mockResolvedValue(WITHOUT_KEY);
        render(<PhoneAccessControl />);

        fireEvent.click(await screen.findByRole('button', { name: 'Create key' }));
        expect(await screen.findByText('ABCD-EFGH-2345')).toBeTruthy();
        expect(screen.getByText('obs.local')).toBeTruthy();
        expect(screen.getByText('192.168.1.9')).toBeTruthy();
        expect(screen.getByText('5000')).toBeTruthy();
        expect(screen.getByText(/old one stop working/)).toBeTruthy();
        expect(screen.queryByText(/not open to the network/)).toBeNull();

        fireEvent.click(screen.getByRole('button', { name: 'Remove key' }));
        expect(await screen.findByRole('button', { name: 'Create key' })).toBeTruthy();
    });

    it('says when the backend is closed to the network', async () => {
        vi.mocked(getPhoneAccess).mockResolvedValue({ ...WITH_KEY, isNetworkOpen: false, address: null });
        render(<PhoneAccessControl />);
        expect(await screen.findByText(/not open to the network/)).toBeTruthy();
        expect(screen.getByRole('button', { name: 'New key' })).toBeTruthy();
    });
});
