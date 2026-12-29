/**
 * @file test_jobEndWatcher.test.ts
 * @description Tests the one way Image Processing follows a job to its end: `isJobEnded` names the
 * final states the backend writes, and `useJobEndWatcher` follows a job by its id or by a finder
 * (for a job that has no id yet) and calls back once when it ends.
 */
import { act, renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { isJobEnded } from '../utils/jobStatus';
import { announceJobEnded } from '../../services/imaging/followJob';
import { socketClient } from '../../utils/socketClient';
import { useJobEndWatcher } from '../hooks/useJobEndWatcher';

const fetchJobMock = vi.fn();
vi.mock('../../services/imaging/stackReviewService', () => ({
    fetchJob: (...args: unknown[]) => fetchJobMock(...args),
}));

describe('isJobEnded', () => {
    /** The three final states the backend's job store writes end a job; a running one does not. */
    it('treats completed, failed and cancelled as ended', () => {
        expect(['completed', 'failed', 'cancelled'].map(isJobEnded)).toEqual([true, true, true]);
        expect(isJobEnded('started')).toBe(false);
        expect(isJobEnded(null)).toBe(false);
        expect(isJobEnded(undefined)).toBe(false);
    });

    /** The backend spells it "cancelled"; the one-l spelling is not one of its states. */
    it('does not accept the one-l spelling', () => {
        expect(isJobEnded('canceled')).toBe(false);
    });
});

describe('useJobEndWatcher', () => {
    beforeEach(() => {
        fetchJobMock.mockReset();
    });

    /** A job id is read at once, and the callback gets the ended job. */
    it('follows a job by its id', async () => {
        fetchJobMock.mockResolvedValue({ id: 'j1', status: 'failed', message: 'no frames' });
        const onEnded = vi.fn();
        renderHook(() => useJobEndWatcher('j1', onEnded));
        await waitFor(() => expect(onEnded).toHaveBeenCalledTimes(1));
        expect(fetchJobMock).toHaveBeenCalledWith('j1');
        expect(onEnded.mock.calls[0][0].status).toBe('failed');
    });

    /** The backend's one message ends the watch; other jobs' ends do not. */
    it('takes the end from the message, without asking again', async () => {
        fetchJobMock.mockResolvedValue({ id: 'j1', status: 'started' });
        const onEnded = vi.fn();
        renderHook(() => useJobEndWatcher('j1', onEnded));
        await act(async () => announceJobEnded({ id: 'j9', job_type: 'stacking', status: 'completed' } as never));
        expect(onEnded).not.toHaveBeenCalled();
        const ended = { id: 'j1', job_type: 'stacking', status: 'completed' } as never;
        act(() => { announceJobEnded(ended); announceJobEnded(ended); });
        expect(onEnded).toHaveBeenCalledTimes(1);
        expect(fetchJobMock).toHaveBeenCalledTimes(1);
    });

    /** The message is lost while the connection is down. */
    it('reads the job again when the connection is back', async () => {
        fetchJobMock.mockResolvedValueOnce({ id: 'j1', status: 'started' }).mockResolvedValue({ id: 'j1', status: 'failed' });
        const onEnded = vi.fn();
        renderHook(() => useJobEndWatcher('j1', onEnded));
        await act(async () => { (socketClient as unknown as { emit: (name: string) => void }).emit('connected'); });
        await waitFor(() => expect(onEnded).toHaveBeenCalledTimes(1));
    });

    /** A finder is used for a job with no id yet; it looks again when a job ends. */
    it('follows a job found by a finder', async () => {
        const finder = vi.fn()
            .mockResolvedValueOnce(undefined)
            .mockResolvedValue({ id: 'j2', status: 'completed' });
        const onEnded = vi.fn();
        renderHook(() => useJobEndWatcher(finder, onEnded));
        await act(async () => announceJobEnded({ id: 'j2', job_type: 'preview', status: 'completed' } as never));
        await waitFor(() => expect(onEnded).toHaveBeenCalledTimes(1));
        expect(fetchJobMock).not.toHaveBeenCalled();
    });

    /** Nothing to watch reads nothing. */
    it('reads nothing when there is no job', () => {
        renderHook(() => useJobEndWatcher(null, vi.fn()));
        expect(fetchJobMock).not.toHaveBeenCalled();
    });
});
