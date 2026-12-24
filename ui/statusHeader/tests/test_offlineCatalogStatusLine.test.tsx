/**
 * @fileoverview Tests for the Settings line that says which offline catalogs are installed.
 */

import React from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { createQueryClientTestWrapper } from '../../tests/queryClientTestWrapper';
import { OfflineCatalogStatusLine, describeCatalog } from '../settings/components/OfflineCatalogStatusLine';

const callBackendMock = vi.fn();
vi.mock('../../common/services/backendApi', () => ({
  callBackend: (...args: unknown[]) => callBackendMock(...args),
}));

const PRESENT = { key: 'skiff', label: 'Skiff', present: true, path: '/a', file_date: '2026-12-17', row_count: 1234 };
const MISSING = { key: 'vsx', label: 'VSX', present: false, path: '/b', file_date: null, row_count: null };

describe('OfflineCatalogStatusLine', () => {
  beforeEach(() => { callBackendMock.mockReset(); });

  it('describes a present catalog with its date and count and a missing one as missing', () => {
    expect(describeCatalog(PRESENT)).toBe('Skiff: present, 2026-12-17, 1,234 records');
    expect(describeCatalog(MISSING)).toBe('VSX: missing');
  });

  it('shows a warning count, and no script to run, when a catalog is missing', async () => {
    callBackendMock.mockResolvedValue({ catalogs: [PRESENT, MISSING], hint: 'Run build/linux/setup_offline_catalogs.sh' });
    const { wrapper } = createQueryClientTestWrapper();
    render(<OfflineCatalogStatusLine />, { wrapper });
    await waitFor(() => expect(screen.getByText('1 of 2 present')).toBeTruthy());
    expect(screen.queryByText(/setup_offline_catalogs/)).toBeNull();
  });

  it('shows no hint when every catalog is present', async () => {
    callBackendMock.mockResolvedValue({ catalogs: [PRESENT], hint: null });
    const { wrapper } = createQueryClientTestWrapper();
    render(<OfflineCatalogStatusLine />, { wrapper });
    await waitFor(() => expect(screen.getByText('1 of 1 present')).toBeTruthy());
    expect(screen.queryByText(/setup_offline_catalogs/)).toBeNull();
  });

  it('shows a neutral chip, not an error, when the report cannot be read', async () => {
    callBackendMock.mockRejectedValue(new Error('offline'));
    const { wrapper } = createQueryClientTestWrapper();
    render(<OfflineCatalogStatusLine />, { wrapper });
    await waitFor(() => expect(screen.getAllByText(/status unavailable/).length).toBeGreaterThan(0));
  });
});
