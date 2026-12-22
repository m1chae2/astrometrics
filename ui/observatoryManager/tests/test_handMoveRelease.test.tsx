/**
 * @fileoverview Tests that a quick tap on an arrow button always ends with a stop. The press and the
 * release are two requests, so the release can reach the backend first.
 */

import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, renderHook } from '@testing-library/react';

const { answers, moveTelescope } = vi.hoisted(() => {
  const waiting: Array<() => void> = [];
  return {
    answers: waiting,
    // A press is answered only when the test says so. A release is answered at once.
    moveTelescope: vi.fn((_direction: string, start: boolean) =>
      start ? new Promise<boolean>((resolve) => { waiting.push(() => resolve(true)); }) : Promise.resolve(true)),
  };
});

vi.mock('../../common/services/telescope/motionService', () => ({
  parkTelescope: vi.fn(), unparkTelescope: vi.fn(), slewToTarget: vi.fn(), setTelescopeTracking: vi.fn(),
  abortTelescopeMotion: vi.fn(async () => true), setTelescopeSlewRate: vi.fn(), moveTelescope,
}));

import { useObservatoryControl } from '../hooks/useObservatoryControl';

/**
 * Renders the hook and returns its command handlers.
 * @return The handlers.
 */
const renderHandlers = () => renderHook(() => useObservatoryControl(vi.fn())).result.current.handlers;

describe('hand move release', () => {
  beforeEach(() => {
    answers.length = 0;
    moveTelescope.mockClear();
  });

  /** The release went out before the press was answered, so it is sent again afterwards. */
  it('sends the release again when the press is answered after it', async () => {
    const handlers = renderHandlers();
    const press = handlers.onStartMove('N');
    await act(async () => { await handlers.onStopMove('N'); });
    await act(async () => { answers[0](); await press; });
    expect(moveTelescope.mock.calls).toEqual([['N', true], ['N', false], ['N', false]]);
  });

  /** The STOP button counts as a release too. */
  it('sends a release when STOP was pressed before the press was answered', async () => {
    const handlers = renderHandlers();
    const press = handlers.onStartMove('E');
    await act(async () => { await handlers.onStop(); });
    await act(async () => { answers[0](); await press; });
    expect(moveTelescope.mock.calls).toEqual([['E', true], ['E', false]]);
  });

  /** A move that is still held goes on. */
  it('sends no release while the button is held', async () => {
    const handlers = renderHandlers();
    const press = handlers.onStartMove('S');
    await act(async () => { answers[0](); await press; });
    expect(moveTelescope.mock.calls).toEqual([['S', true]]);
  });

  /** An old move is ended even though another direction is held now. */
  it('ends the first move when another direction was pressed since', async () => {
    const handlers = renderHandlers();
    const first = handlers.onStartMove('N');
    await act(async () => { await handlers.onStopMove('N'); });
    void handlers.onStartMove('E');
    await act(async () => { answers[0](); await first; });
    expect(moveTelescope.mock.calls).toEqual([['N', true], ['N', false], ['E', true], ['N', false]]);
  });
});
