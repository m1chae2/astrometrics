/**
 * @file StartLine.tsx
 * @description The Image Planner's "Start" line for the picked observation: Soonest, Start at or Finish
 * by, the last two with a time of the coming night. A time is saved when the field is left or Enter is
 * pressed. A time that has passed is refused under the field; the backend refuses one outside the night.
 */
import React, { useEffect, useState } from 'react';
import { ParameterRow } from '../common/components/ControlLayoutComponents';
import { PopoverSelect } from '../common/components/PopoverSelect';
import { TextInput } from '../common/components/TextInput';
import { ObservationTiming } from '../common/types/backendTypes';
import { fieldTime, nightMoment } from './startTime';

const TIMING_OPTIONS: { id: ObservationTiming; label: string }[] = [
    { id: ObservationTiming.SOONEST, label: 'Soonest' },
    { id: ObservationTiming.START_AT, label: 'Start at' },
    { id: ObservationTiming.FINISH_BY, label: 'Finish by' },
];

interface Props {
    timing: ObservationTiming;
    /** The plan's time, or null with Soonest. */
    timingAt: string | null;
    /** Saves both together; Soonest sends no time. */
    onChange: (timing: ObservationTiming, timingAt: string | null) => void;
}

/**
 * Shows the Start line.
 * @param props See {@link Props}.
 * @return The line.
 */
export const StartLine: React.FC<Props> = ({ timing, timingAt, onChange }) => {
    /** The choice on screen: a timed one is saved only once it has a time. */
    const [picked, setPicked] = useState<ObservationTiming>(timing);
    const [time, setTime] = useState(fieldTime(timingAt));
    const [refusal, setRefusal] = useState<string | null>(null);
    useEffect(() => {
        setPicked(timing);
        setTime(fieldTime(timingAt));
        setRefusal(null);
    }, [timing, timingAt]);

    /** Saves the time in the field with the picked choice, unless it has passed or nothing changed. */
    const save = (choice: ObservationTiming, value: string) => {
        const now = Date.now();
        const moment = nightMoment(value, now);
        if (choice === ObservationTiming.SOONEST || !moment) return;
        if (choice === timing && value === fieldTime(timingAt)) return;
        if (Date.parse(moment) <= now) {
            setRefusal('That time has passed');
            return;
        }
        setRefusal(null);
        onChange(choice, moment);
    };

    /** Takes the choice. Soonest saves at once. */
    const handleSelect = (id: string | null) => {
        const choice = (id ?? ObservationTiming.SOONEST) as ObservationTiming;
        setPicked(choice);
        setRefusal(null);
        if (choice === ObservationTiming.SOONEST) {
            setTime('');
            if (timing !== ObservationTiming.SOONEST) onChange(ObservationTiming.SOONEST, null);
        } else {
            save(choice, time);
        }
    };

    return (
        <div className="start-line">
            <ParameterRow label="Start">
                <PopoverSelect label="Start" options={TIMING_OPTIONS} selectedId={picked} onSelect={handleSelect} fill />
                {picked !== ObservationTiming.SOONEST && (
                    <TextInput
                        type="time"
                        width="short"
                        className="start-line__time"
                        aria-label="Time"
                        value={time}
                        onChange={(event) => { setTime(event.target.value); setRefusal(null); }}
                        onBlur={() => save(picked, time)}
                        onKeyDown={(event) => { if (event.key === 'Enter') save(picked, time); }}
                    />
                )}
            </ParameterRow>
            {refusal && <span className="start-line__refusal" role="alert">{refusal}</span>}
        </div>
    );
};
