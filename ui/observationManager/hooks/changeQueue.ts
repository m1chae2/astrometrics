/**
 * @file changeQueue.ts
 * @description The one line in which changes of the plan go to the backend: one at a time, in the order
 * they were made, so a second change builds on the first.
 */

/** Settles when every change sent so far has been answered. */
let last: Promise<unknown> = Promise.resolve();

/**
 * Runs a change after those before it.
 * @param change Sends the change.
 * @return Its result.
 */
export function inOrder<Result>(change: () => Promise<Result>): Promise<Result> {
    const run = last.then(change, change);
    last = run.catch(() => undefined);
    return run;
}
