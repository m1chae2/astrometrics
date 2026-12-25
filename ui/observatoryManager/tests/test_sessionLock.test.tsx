/**
 * @file test_sessionLock.test.tsx
 * @description Tests of the mount controls while a session locks them: the arrows and Unpark are off,
 * and Park and STOP stay on.
 */
import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { DirectionalControl } from '../panels/DirectionalControl';
import { ParkButtons } from '../panels/ParkButtons';

describe('mount controls while a session runs', () => {
    it('keeps STOP on while the arrows are off', async () => {
        const onStop = vi.fn();
        render(
            <DirectionalControl
                disabled stopDisabled={false} onStop={onStop} onStartMove={vi.fn()} onStopMove={vi.fn()}
                slewRate={1} onSetSlewRate={vi.fn()}
            />
        );
        expect(screen.getByRole('button', { name: 'Move north' })).toBeDisabled();
        await userEvent.click(screen.getByRole('button', { name: 'STOP' }));
        expect(onStop).toHaveBeenCalledTimes(1);
    });

    it('keeps Park on while Unpark is off', () => {
        render(<ParkButtons isParked={false} disabled parkDisabled={false} onPark={vi.fn()} onUnpark={vi.fn()} />);
        expect(screen.getByRole('button', { name: 'Park' })).toBeEnabled();
        expect(screen.getByRole('button', { name: 'Unpark' })).toBeDisabled();
    });
});
