/**
 * @fileoverview Tests for the Editor's unsaved-changes check and the kept drafts.
 */
import { describe, it, expect } from 'vitest';
import {
  isScriptModified, modifiedItemIds, NEW_SCRIPT_DRAFT_ID, removeDraft, stashDraft,
} from '../commandConsole/scriptState';
import { buildUserScriptRows } from '../commandConsole/ScriptList';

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

describe('script drafts', () => {
  const base = { savedCode: 'a = 1', scriptName: 'one.py' };

  it('keeps the edits when you switch away and gives them back', () => {
    const kept = stashDraft({}, 'script:one.py', { ...base, code: 'a = 2' });
    expect(kept['script:one.py']).toEqual({ ...base, code: 'a = 2' });
    expect(isScriptModified(kept['script:one.py'].code, kept['script:one.py'].savedCode)).toBe(true);
    expect(removeDraft(kept, 'script:one.py')).toEqual({});
  });

  it('leaves no draft for an unmodified script and drops an older one', () => {
    expect(stashDraft({}, 'script:one.py', { ...base, code: 'a = 1' })).toEqual({});
    const older = { 'script:one.py': { ...base, code: 'a = 2' } };
    expect(stashDraft(older, 'script:one.py', { ...base, code: 'a = 1' })).toEqual({});
  });

  it('clears the draft on Save', () => {
    const kept = stashDraft({}, 'script:one.py', { ...base, code: 'a = 2' });
    expect(removeDraft(kept, 'script:one.py')['script:one.py']).toBeUndefined();
  });

  it('keeps the new script only when it has text', () => {
    expect(stashDraft({}, undefined, { code: '  \n', savedCode: '', scriptName: '' })).toEqual({});
    const kept = stashDraft({}, undefined, { code: 'x = 1', savedCode: '', scriptName: '' });
    expect(Object.keys(kept)).toEqual([NEW_SCRIPT_DRAFT_ID]);
  });

  it('lists every drafted item and the open one when modified', () => {
    let drafts = stashDraft({}, 'script:one.py', { ...base, code: 'a = 2' });
    drafts = stashDraft(drafts, 'recipe:demo', { code: 'b', savedCode: 'c', scriptName: 'demo.py' });
    expect([...modifiedItemIds(drafts, 'script:two.py', true)].sort())
      .toEqual(['recipe:demo', 'script:one.py', 'script:two.py']);
    expect([...modifiedItemIds(drafts, 'script:two.py', false)].sort())
      .toEqual(['recipe:demo', 'script:one.py']);
  });

  it('puts a Modified badge on every drafted row', () => {
    const scripts = [{ filename: 'one.py', name: 'one' }, { filename: 'two.py', name: 'two' }] as never;
    const rows = buildUserScriptRows(scripts, '', new Set(['script:one.py']));
    expect(rows.find((row) => row.label === 'one')?.badges?.[0].label).toBe('Modified');
    expect(rows.find((row) => row.label === 'two')?.badges).toBeUndefined();
  });
});
