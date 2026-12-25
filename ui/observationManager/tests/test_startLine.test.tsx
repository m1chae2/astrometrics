/**
 * @file test_startLine.test.tsx
 * @description The Start line of the Image Planner: Soonest, Start at or Finish by, with a time of the
 * coming night; a passed time is refused under the field.
 */
import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { StartLine } from '../StartLine';
import { nightMoment } from '../startTime';
import { ObservationTiming } from '../../common/types/backendTypes';

/** 8 PM local time. */
const NOW = new Date(2026, 11, 24, 20, 0);

describe('Start line', () => {
    beforeEach(() => { vi.useFakeTimers(); vi.setSystemTime(NOW); });
    afterEach(() => { vi.useRealTimers(); });

    it('takes a time after midnight as the next morning', () => {
        expect(nightMoment('01:30', NOW.getTime())).toBe(new Date(2026, 11, 25, 1, 30).toISOString());
        expect(nightMoment('22:00', NOW.getTime())).toBe(new Date(2026, 11, 24, 22, 0).toISOString());
    });

    it.each([ObservationTiming.START_AT, ObservationTiming.FINISH_BY])(
        'saves %s with its time when the field is left', (timing) => {
            const onChange = vi.fn();
            render(<StartLine timing={timing} timingAt={null} onChange={onChange} />);
            const field = screen.getByLabelText('Time');
            fireEvent.change(field, { target: { value: '22:00' } });
            fireEvent.blur(field);
            expect(onChange).toHaveBeenCalledWith(timing, new Date(2026, 11, 24, 22, 0).toISOString());
        }
    );

    it('refuses a time that has passed', () => {
        const onChange = vi.fn();
        render(<StartLine timing={ObservationTiming.START_AT} timingAt={null} onChange={onChange} />);
        const field = screen.getByLabelText('Time');
        fireEvent.change(field, { target: { value: '19:00' } });
        fireEvent.blur(field);
        expect(screen.getByRole('alert')).toHaveTextContent('That time has passed');
        expect(onChange).not.toHaveBeenCalled();
    });

    it('shows no time field with Soonest', () => {
        render(<StartLine timing={ObservationTiming.SOONEST} timingAt={null} onChange={vi.fn()} />);
        expect(screen.queryByLabelText('Time')).not.toBeInTheDocument();
    });
});
