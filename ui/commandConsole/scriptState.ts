/**
 * @file scriptState.ts
 * @description Tells whether the script in the Command Console's Editor has unsaved changes.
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
