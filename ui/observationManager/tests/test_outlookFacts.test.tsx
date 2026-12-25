/**
 * @file test_outlookFacts.test.tsx
 * @description Tests of the facts under an opened observation's table.
 */
import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { OutlookFacts, resultText } from '../OutlookFacts';
import { callBackend } from '../../common/services/backendApi';

vi.mock('../../common/services/backendApi', () => ({ callBackend: vi.fn() }));

describe('OutlookFacts', () => {
    it.each([
        [{ with_s: 60, result: 'range', low: 20, high: 30 }, '20–30% less noise'],
        [{ with_s: 60, result: 'under', high: 10 }, 'Under 10% less noise'],
        [{ with_s: 60, result: 'first' }, 'First pictures'],
        [{ with_s: 60, result: null }, null],
    ])('writes the result %o', (line, expected) => {
        expect(resultText(line)).toBe(expected);
    });

    it('shows the two times, and no result column where none is said', async () => {
        vi.mocked(callBackend).mockResolvedValue({ lines: [{ filter: 'Luminance', have_s: 600, with_s: 1260 }] } as never);
        render(
            <QueryClientProvider client={new QueryClient()}>
                <OutlookFacts observationId="p1" exposures={[]} />
            </QueryClientProvider>
        );
        expect(await screen.findByText('10 min')).toBeInTheDocument();
        expect(screen.getByText('21 min')).toBeInTheDocument();
        expect(screen.getByRole('table')).not.toHaveTextContent('Result');
    });
});
