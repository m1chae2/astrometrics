/**
 * @file test_nightEvents.test.ts
 * @description Tests of which gap and setup stand before a card, also for a target that runs in parts.
 */

import { describe, expect, it } from 'vitest';
import { beforeTargets } from '../nightEvents';
import type { NightEvent } from '../../common/types/backendTypes';

const event = (kind: NightEvent['kind'], state: NightEvent['state'], id?: string, duration = 60): NightEvent => (
    { kind, state, observation_id: id, duration_s: duration }
);

describe('a target that another one interrupts', () => {
    const night = (first: NightEvent['state'], other: NightEvent['state'], second: NightEvent['state']) => [
        event('setup', first === 'next' ? 'next' : 'done', 'a', 100), event('target', first, 'a'),
        event('setup', other === 'next' ? 'next' : 'done', 'b'), event('target', other, 'b'),
        event('setup', second === 'running' ? 'done' : 'next', 'a', 200), event('target', second, 'a'),
    ];

    it('shows the setup of its first part while that is to come, not the later one', () => {
        expect(beforeTargets(night('next', 'next', 'next')).get('a')?.setup?.duration_s).toBe(100);
    });

    it('keeps the running part\'s own setup while it runs', () => {
        expect(beforeTargets(night('running', 'next', 'next')).get('a')?.setup).toBeUndefined();
    });

    it('shows the setup of the second part once the first is done', () => {
        expect(beforeTargets(night('done', 'running', 'next')).get('a')?.setup?.duration_s).toBe(200);
    });
});
