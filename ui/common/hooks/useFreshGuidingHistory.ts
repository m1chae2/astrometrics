/**
 * @file useFreshGuidingHistory.ts
 * @description Gives the guiding samples only while they are live. The backend keeps sending the last
 * samples after guiding stops or the telescope disconnects, so old samples must not be shown as live.
 * While the guider is still at work but has no new sample, as with a lost star, the last ones stay.
 */

import { useEffect, useState } from 'react';
import type { GuidingSample } from '../types/backendTypes';

/**
 * Oldest age, in seconds, that the newest guiding sample may have and still count as live. The guider
 * adds a sample every few seconds at most (one guide exposure), so after 60 s it has clearly stopped or
 * lost its star.
 */
export const GUIDING_SAMPLE_MAX_AGE_SECONDS = 60;

/** How often, in milliseconds, the age of the newest sample is checked again. */
const AGE_CHECK_INTERVAL_MS = 5000;

/** The answer when no sample is live. One list, so callers see no change between reads. */
const NO_SAMPLES: GuidingSample[] = [];

/**
 * Says which guiding samples to show as live.
 * @param history Guiding samples, oldest first. `time` is in seconds since 1970.
 * @param isConnected False when the telescope is known to be disconnected.
 * @param isAtWork True while the guider calibrates, settles or looks for a lost star.
 * @return All the samples, or none when disconnected or when the newest one is too old.
 */
export function useFreshGuidingHistory(
    history: GuidingSample[] | undefined, isConnected: boolean, isAtWork: boolean = false,
): GuidingSample[] {
    const [nowMilliseconds, setNowMilliseconds] = useState<number>(() => Date.now());
    const newestTime = Number(history?.[history.length - 1]?.time);
    const isFresh = isConnected && nowMilliseconds / 1000 - newestTime <= GUIDING_SAMPLE_MAX_AGE_SECONDS;

    // A new sample arrived, so read the clock again before judging its age. This follows the sample's time,
    // not the list, which a caller may build anew on every draw.
    useEffect(() => {
        setNowMilliseconds(Date.now());
    }, [newestTime]);

    useEffect(() => {
        if (!isFresh) return undefined;
        const timer = setInterval(() => setNowMilliseconds(Date.now()), AGE_CHECK_INTERVAL_MS);
        return () => clearInterval(timer);
    }, [isFresh]);

    return (isFresh || (isConnected && isAtWork)) && history ? history : NO_SAMPLES;
}
