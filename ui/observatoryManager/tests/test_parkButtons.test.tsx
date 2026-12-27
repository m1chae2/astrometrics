/**
 * @fileoverview Tests of Park and Unpark in the title bar: they show the state the mount is in, wait until the
 * mount follows, stop waiting when nothing happened, and are off while the mount may not be commanded.
 */

import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { ParkButtons } from '../panels/ParkButtons';

const button = (name: string) => screen.getByRole('button', { name }) as HTMLButtonElement;
const isWaiting = (name: string) => button(name).getAttribute('aria-busy') === 'true';

describe('ParkButtons', () => {
    it('waits until the mount is parked', async () => {
        const onPark = vi.fn(async () => true);
        const { rerender } = render(<ParkButtons isParked={false} onPark={onPark} onUnpark={vi.fn()} />);
        expect(button('Unpark').getAttribute('aria-pressed')).toBe('true');
        await act(async () => { fireEvent.click(button('Park')); });
        expect(onPark).toHaveBeenCalledTimes(1);
        expect(isWaiting('Park')).toBe(true);
        rerender(<ParkButtons isParked onPark={onPark} onUnpark={vi.fn()} />);
        expect(isWaiting('Park')).toBe(false);
        expect(button('Park').getAttribute('aria-pressed')).toBe('true');
    });

    it('stops waiting when the mount refused or the command failed', async () => {
        const onUnpark = vi.fn().mockResolvedValueOnce(false).mockRejectedValueOnce(new Error('boom'));
        render(<ParkButtons isParked onPark={vi.fn()} onUnpark={onUnpark} />);
        for (const attempt of [1, 2]) {
            await act(async () => { fireEvent.click(button('Unpark')); });
            expect(onUnpark).toHaveBeenCalledTimes(attempt);
            expect(isWaiting('Unpark')).toBe(false);
        }
    });

    it('is off when the mount may not be commanded', () => {
        render(<ParkButtons isParked={false} onPark={vi.fn()} onUnpark={vi.fn()} disabled />);
        expect(button('Park').disabled && button('Unpark').disabled).toBe(true);
    });
});
