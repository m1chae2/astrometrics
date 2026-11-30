/**
 * @file scriptState.ts
 * @description Tells whether the script in the Command Console's Editor has unsaved changes, and
 * keeps the unsaved edits of scripts you switched away from, until you save them or close the app.
 */

/**
 * Tells whether the editor holds changes that are not saved.
 *
 * The saved text is what was last loaded into the editor (a script, an example, the starting
 * template or an empty new script) or last written by Save. A new script that is still empty
 * and the unedited template are not modified.
 *
 * @param editorCode The text in the editor now.
 * @param savedCode The text last loaded or saved.
 * @returns True when the two differ.
 */
export function isScriptModified(editorCode: string, savedCode: string): boolean {
  return editorCode !== savedCode;
}

/** The key of the draft for the new script that was never saved (it has no list id). */
export const NEW_SCRIPT_DRAFT_ID = 'new-script';

/** What the Editor held for one script: enough to put it back exactly as it was left. */
export interface ScriptDraft {
  /** The text in the editor when the script was left. */
  code: string;
  /** The text last loaded or saved, the base the edits are measured against. */
  savedCode: string;
  /** The name that was typed in the toolbar. */
  scriptName: string;
}

/** The unsaved edits kept in memory, by list id (or `NEW_SCRIPT_DRAFT_ID`). */
export type ScriptDrafts = Readonly<Record<string, ScriptDraft>>;

/**
 * Keeps the edits of the script you are leaving, when it has any.
 *
 * A script with no unsaved edits leaves no draft, and any older draft under its key is dropped.
 * The new script that was never saved is kept only when it holds some text.
 *
 * @param drafts The drafts kept so far.
 * @param openItemId The list id of the script being left, or undefined for the new script.
 * @param current What the editor holds now.
 * @returns The drafts after leaving the script. The input is not changed.
 */
export function stashDraft(
  drafts: ScriptDrafts,
  openItemId: string | undefined,
  current: ScriptDraft,
): ScriptDrafts {
  const key = openItemId ?? NEW_SCRIPT_DRAFT_ID;
  const hasEdits = isScriptModified(current.code, current.savedCode)
    && (openItemId !== undefined || current.code.trim() !== '');
  if (hasEdits) return { ...drafts, [key]: current };
  return removeDraft(drafts, key);
}

/**
 * Drops the draft under one key, for example after Save or when the draft is put back in the editor.
 *
 * @param drafts The drafts kept so far.
 * @param key The list id (or `NEW_SCRIPT_DRAFT_ID`).
 * @returns The drafts without that key. The input is not changed.
 */
export function removeDraft(drafts: ScriptDrafts, key: string): ScriptDrafts {
  if (!(key in drafts)) return drafts;
  const { [key]: _removed, ...rest } = drafts;
  return rest;
}

/**
 * Lists the list ids that have unsaved edits: every kept draft, plus the open script when the
 * editor holds changes.
 *
 * @param drafts The drafts kept for the scripts that are not open.
 * @param openItemId The list id of the open script, if it came from the list.
 * @param isOpenModified True when the editor holds unsaved changes.
 * @returns The set of ids for the Modified badges.
 */
export function modifiedItemIds(
  drafts: ScriptDrafts,
  openItemId: string | undefined,
  isOpenModified: boolean,
): ReadonlySet<string> {
  const ids = new Set(Object.keys(drafts));
  if (isOpenModified && openItemId !== undefined) ids.add(openItemId);
  return ids;
}
