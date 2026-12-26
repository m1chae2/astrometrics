/**
 * @file test_buttonPending.test.tsx
 * @description Tests of the white button: from a click until its command is applied.
 */
import React, { useState } from 'react';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { Button, PENDING_ACTION_TIMEOUT_MS, PENDING_SHOW_DELAY_MS } from '../Button';

const button = () => screen.getByRole('button');
const isWhite = () => button().className.includes('--pending') && button().getAttribute('aria-busy') === 'true';
const click = () => fireEvent.click(button());
/** Lets time pass and promises settle. */
const wait = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });

/** A command that settles when the test says. */
function command() {
    let settle!: (value: unknown) => void;
    let fail!: (reason: unknown) => void;
    const promise = new Promise((resolve, reject) => { settle = resolve; fail = reject; });
    return { onClick: vi.fn(() => promise), settle, fail };
}

describe('a button whose command is under way', () => {
    beforeEach(() => { vi.useFakeTimers(); });
    afterEach(() => { vi.useRealTimers(); });

    it('is white until the promise settles, and takes no second click', async () => {
        const { onClick, settle } = command();
        render(<Button onClick={onClick}>Set</Button>);
        click();
        await wait(PENDING_SHOW_DELAY_MS);
        expect(isWhite()).toBe(true);
        click();
        expect(onClick).toHaveBeenCalledTimes(1);
        await act(async () => { settle(true); });
        expect(isWhite()).toBe(false);
    });

    it('does not flash for fast work', async () => {
        const { onClick, settle } = command();
        render(<Button onClick={onClick}>Set</Button>);
        click();
        await wait(PENDING_SHOW_DELAY_MS / 2);
        expect(isWhite()).toBe(false);
        await act(async () => { settle(true); });
        await wait(PENDING_SHOW_DELAY_MS);
        expect(isWhite()).toBe(false);
    });

    it.each([
        ['says false', (c: ReturnType<typeof command>) => c.settle(false)],
        ['fails', (c: ReturnType<typeof command>) => c.fail(new Error('refused'))],
    ])('stops at once when the command %s, also with a state to follow', async (_, refuse) => {
        const refused = command();
        render(<Button pressed={false} onClick={refused.onClick}>On</Button>);
        click();
        await wait(PENDING_SHOW_DELAY_MS);
        await act(async () => { refuse(refused); });
        expect(isWhite()).toBe(false);
    });

    it('stays white after the promise until the button is on, and not again when it goes off', async () => {
        const { onClick, settle } = command();
        const { rerender } = render(<Button pressed={false} onClick={onClick}>On</Button>);
        click();
        await act(async () => { settle(true); });
        await wait(PENDING_SHOW_DELAY_MS);
        expect(isWhite()).toBe(true);
        rerender(<Button pressed onClick={onClick}>On</Button>);
        expect(isWhite()).toBe(false);
        rerender(<Button pressed={false} onClick={onClick}>On</Button>);
        expect(isWhite()).toBe(false);
    });

    it('gives up after the time limit when the state never follows', async () => {
        render(<Button pressed={false} onClick={() => undefined}>On</Button>);
        click();
        await wait(PENDING_SHOW_DELAY_MS);
        expect(isWhite()).toBe(true);
        await wait(PENDING_ACTION_TIMEOUT_MS);
        expect(isWhite()).toBe(false);
    });

    it('can be given longer for a command that takes minutes', async () => {
        const { onClick } = command();
        render(<Button pressed={false} pendingLimitMs={60000} onClick={onClick}>On</Button>);
        click();
        await wait(PENDING_ACTION_TIMEOUT_MS * 2);
        expect(isWhite()).toBe(true);
        await wait(60000);
        expect(isWhite()).toBe(false);
    });

    it('shows nothing for a switch that changes at once', async () => {
        const Toggle = () => {
            const [isOn, setIsOn] = useState(false);
            return <Button pressed={isOn} onClick={() => setIsOn(!isOn)}>Grid</Button>;
        };
        render(<Toggle />);
        click();
        await wait(PENDING_SHOW_DELAY_MS);
        expect(isWhite()).toBe(false);
    });

    it('lets a stop button be pressed again while it is white', async () => {
        const { onClick } = command();
        render(<Button repeatable onClick={onClick}>Stop</Button>);
        click();
        await wait(PENDING_SHOW_DELAY_MS);
        expect(isWhite()).toBe(true);
        click();
        expect(onClick).toHaveBeenCalledTimes(2);
    });
});
