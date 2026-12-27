/**
 * @file test_observerLocation.test.tsx
 * @description Tests that no observer site is ever made up, while it loads or when it cannot be read.
 */
import { describe, expect, it, vi } from 'vitest';
import { renderHook, waitFor } from '@testing-library/react';
import { useObserverLocation } from '../hooks/useObserverLocation';
import { callBackend } from '../../common/services/backendApi';

vi.mock('../../common/services/backendApi', () => ({ callBackend: vi.fn() }));

describe('useObserverLocation', () => {
  it.each([
    ['no site is known', () => Promise.resolve(null)],
    ['the request fails', () => Promise.reject(new Error('down'))],
  ])('gives no site while it loads and when %s', async (_, answer) => {
    vi.mocked(callBackend).mockImplementation(answer as never);
    const { result } = renderHook(() => useObserverLocation());
    expect(result.current.location).toBeNull();
    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(result.current.location).toBeNull();
  });
});
