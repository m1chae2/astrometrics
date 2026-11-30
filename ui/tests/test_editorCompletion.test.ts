/**
 * @fileoverview Tests for the Editor's completion mapping: where the list starts and how the
 * backend's strings become options.
 */
import { describe, it, expect } from 'vitest';
import { findCompletionRequest, toCompletionOptions } from '../commandConsole/editorCompletion';

describe('findCompletionRequest', () => {
  it('starts the list after the last dot', () => {
    const request = findCompletionRequest('x = astrometrics.tar', 20);
    expect(request).toEqual({ expression: 'astrometrics.tar', from: 17 });
  });

  it('starts at the cursor right after a dot', () => {
    expect(findCompletionRequest('astrometrics.', 13)).toEqual({ expression: 'astrometrics.', from: 13 });
  });

  it('returns null when no name is before the cursor', () => {
    expect(findCompletionRequest('print(', 6)).toBeNull();
  });
});

describe('toCompletionOptions', () => {
  it('keeps the last segment, marks callables and drops repeats', () => {
    const options = toCompletionOptions(['astrometrics.targets', 'astrometrics.get_star(', 'astrometrics.targets']);
    expect(options.map(({ label, type }) => ({ label, type }))).toEqual([
      { label: 'targets', type: 'variable' },
      { label: 'get_star', type: 'function' },
    ]);
  });

  it('ranks the console names above Python\'s own words', () => {
    const [option] = toCompletionOptions(['astrometrics']);
    expect(option.boost).toBeGreaterThan(0);
  });
});
