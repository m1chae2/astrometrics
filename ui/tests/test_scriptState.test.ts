/**
 * @fileoverview Tests for the Editor's unsaved-changes check.
 */
import { describe, it, expect } from 'vitest';
import { isScriptModified } from '../commandConsole/scriptState';

describe('isScriptModified', () => {
  it('is false for text that matches what was loaded or saved', () => {
    expect(isScriptModified('print(1)', 'print(1)')).toBe(false);
  });

  it('is false for a new empty script', () => {
    expect(isScriptModified('', '')).toBe(false);
  });

  it('is true once the text differs', () => {
    expect(isScriptModified('print(2)', 'print(1)')).toBe(true);
    expect(isScriptModified('x = 1', '')).toBe(true);
  });
});
