/**
 * @fileoverview Unit tests for the Phone tab of the settings.
 */

import React from 'react';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { PhoneAccessControl } from '../statusHeader/settings/components/PhoneAccessControl';
import { SettingsLayout } from '../statusHeader/settings/SettingsLayout';
import { createPhoneKey, getPhoneAccess, removePhoneKey } from '../common/services/phoneAccessService';

vi.mock('../common/services/phoneAccessService', () => ({
    getPhoneAccess: vi.fn(),
    createPhoneKey: vi.fn(),
    removePhoneKey: vi.fn(),
}));

const WITHOUT_KEY = {
    key: null, hostName: 'obs.local', address: '192.168.1.9', port: 5000,
};
const WITH_KEY = { ...WITHOUT_KEY, key: 'ABCD-EFGH-2345' };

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
        fireEvent.click(screen.getByRole('button', { name: 'Remove key' }));
        expect(await screen.findByRole('button', { name: 'Create key' })).toBeTruthy();
    });

    /** The phone has a tab of its own. Its changes need no Save, so no Save is shown there. */
    it('is a tab of the settings, without Save and Revert', async () => {
        const setActiveConfigTab = vi.fn();
        const props = {
            open: true, closing: false, onClose: vi.fn(), configData: {}, loadingConfig: false,
            handleConfigChange: vi.fn(), setActiveConfigTab,
        } as unknown as React.ComponentProps<typeof SettingsLayout>;
        const { rerender } = render(<SettingsLayout {...props} activeConfigTab="General" />);
        expect(screen.getByRole('button', { name: 'Save' })).toBeTruthy();
        expect(screen.queryByRole('heading', { name: 'Phone' })).toBeNull();
        fireEvent.click(screen.getByRole('button', { name: 'Phone' }));
        expect(setActiveConfigTab).toHaveBeenCalledWith('Phone');

        rerender(<SettingsLayout {...props} activeConfigTab="Phone" />);
        expect(await screen.findByRole('button', { name: 'Create key' })).toBeTruthy();
        expect(screen.queryByRole('button', { name: 'Save' })).toBeNull();
        expect(screen.queryByRole('button', { name: 'Revert' })).toBeNull();
    });
});
