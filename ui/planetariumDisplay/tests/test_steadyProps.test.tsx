/**
 * @fileoverview Checks that a memoized component renders again only when the data it is given
 * differs, and that its callbacks still reach the newest function.
 */

import React from 'react';
import { describe, expect, it } from 'vitest';
import { act, render } from '@testing-library/react';
import { showsTheSame, useForwardedCallbacks } from '../utils/steadyProps';

describe('showsTheSame', () => {
  /** Lists, sets and plain records are compared by what they hold; other things by identity. */
  it('compares what would be shown', () => {
    expect(showsTheSame({ items: [{ id: 'a', badges: [{ label: 'S' }] }] }, { items: [{ id: 'a', badges: [{ label: 'S' }] }] })).toBe(true);
    expect(showsTheSame({ items: [{ id: 'a' }] }, { items: [{ id: 'b' }] })).toBe(false);
    expect(showsTheSame({ items: [] }, { items: [], page: 1 })).toBe(false);
    expect(showsTheSame(new Set(['a']), new Set(['a']))).toBe(true);
    expect(showsTheSame(new Set(['a']), new Set(['b']))).toBe(false);
    expect(showsTheSame(new Date(0), new Date(0))).toBe(false);
  });
});

describe('useForwardedCallbacks', () => {
  /** New objects and functions with the same data do not render the child; a call reaches the newest one. */
  it('keeps a memoized child still and its callbacks current', () => {
    const calls: string[] = [];
    let renders = 0;
    let press: () => void = () => undefined;
    let retry: () => void = () => undefined;

    /** The memoized child, which records its renders and keeps its callbacks. */
    const Child = React.memo((props: { label: string; onPress: () => void; list: { retry: () => void } }) => {
      renders += 1;
      press = props.onPress;
      retry = props.list.retry;
      return <span>{props.label}</span>;
    }, showsTheSame);

    /** A parent that builds its props anew on every render. */
    const Parent = ({ label, turn }: { label: string; turn: number }) => (
      <Child {...useForwardedCallbacks({
        label, onPress: () => { calls.push(`press ${turn}`); }, list: { retry: () => { calls.push(`retry ${turn}`); } },
      })}
      />
    );

    const view = render(<Parent label="one" turn={1} />);
    view.rerender(<Parent label="one" turn={2} />);
    expect(renders).toBe(1);
    act(() => { press(); retry(); });
    expect(calls).toEqual(['press 2', 'retry 2']);
    view.rerender(<Parent label="two" turn={3} />);
    expect(renders).toBe(2);
    expect(view.container.textContent).toBe('two');
  });
});
