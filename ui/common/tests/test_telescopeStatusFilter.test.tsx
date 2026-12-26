/**
 * @file test_telescopeStatusFilter.test.tsx
 * @description Tests that an unknown filter reads as a dash, and is never guessed.
 */
import { describe, expect, it, vi } from 'vitest';
import { renderHook } from '@testing-library/react';
import { useTelescopeStatus } from '../hooks/useTelescopeStatus';

const app = vi.hoisted(() => ({ telescope: {} as Record<string, unknown> }));
vi.mock('../context/AstrometricsContext', () => ({ useAstrometrics: () => ({ telescope: app.telescope }) }));

describe('useTelescopeStatus filter', () => {
    it.each([undefined, null, '', 'Unknown'])('reads %o as a dash', (filter) => {
        app.telescope = { filter };
        const { result } = renderHook(() => useTelescopeStatus());
        expect(result.current.telemetry.filter).toBe('-');
    });

    it('keeps a filter the telescope names', () => {
        app.telescope = { filter: 'SPEC' };
        const { result } = renderHook(() => useTelescopeStatus());
        expect(result.current.telemetry.filter).toBe('SPEC');
    });
});
