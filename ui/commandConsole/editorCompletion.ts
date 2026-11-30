/**
 * @file editorCompletion.ts
 * @description Name completion for the Command Console's Editor. It asks the same backend
 * call as the Terminal's Tab key (`terminal:completions`), so `astrometrics.` lists the members
 * of the live console object. The names come from the running console, so names that only the
 * unrun script defines do not appear until the script has run.
 */
import type { Completion, CompletionContext, CompletionResult } from '@codemirror/autocomplete';
import { callBackend } from '../common/services/backendApi';

/** The dotted name just before the cursor, such as `astrometrics.tar` or `np.`. */
const DOTTED_NAME_PATTERN = /[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]*)*$/;

/** The part the user is typing now: the last name after the final dot. */
const LAST_SEGMENT_PATTERN = /[A-Za-z0-9_]*$/;

/** A completion request: the text to send to the backend and where the list starts. */
export interface CompletionRequest {
  /** The dotted expression before the cursor. */
  expression: string;
  /** The position in the document where the last name segment starts. */
  from: number;
}

/**
 * Finds the dotted expression before the cursor.
 *
 * @param lineTextBeforeCursor The current line's text up to the cursor.
 * @param cursorPosition The cursor's position in the whole document.
 * @returns The request, or null when the cursor is not after a name.
 */
export function findCompletionRequest(
  lineTextBeforeCursor: string,
  cursorPosition: number,
): CompletionRequest | null {
  const match = DOTTED_NAME_PATTERN.exec(lineTextBeforeCursor);
  if (!match) return null;
  const expression = match[0];
  const lastSegment = LAST_SEGMENT_PATTERN.exec(expression)?.[0] ?? '';
  return { expression, from: cursorPosition - lastSegment.length };
}

/**
 * Turns the backend's strings into CodeMirror options. The backend returns whole expressions
 * (`astrometrics.targets`) and adds `(` to callables, so each option keeps only the last
 * name segment and is marked as a function when it had the `(`.
 *
 * @param candidates The strings the backend returned.
 * @returns The completion options, without repeats.
 */
export function toCompletionOptions(candidates: string[]): Completion[] {
  const seen = new Set<string>();
  const options: Completion[] = [];
  for (const candidate of candidates) {
    const isCallable = candidate.endsWith('(');
    const name = (isCallable ? candidate.slice(0, -1) : candidate).split('.').pop() ?? '';
    if (!name || seen.has(name)) continue;
    seen.add(name);
    // Names from the live console rank above Python's own words, so `ast` offers `astrometrics` first.
    options.push({ label: name, type: isCallable ? 'function' : 'variable', boost: CONSOLE_NAME_BOOST });
  }
  return options;
}

/** How strongly the console's names are ranked above Python's own words (CodeMirror allows -99 to 99). */
const CONSOLE_NAME_BOOST = 50;

/** The fewest letters of a plain name (no dot) before the console is asked while you type. */
const MINIMUM_NAME_LETTERS = 2;

/**
 * The CodeMirror completion source. It runs after a dot, after a plain name of at least two
 * letters, or on Ctrl+Space. A failed request gives no options and logs nothing.
 *
 * @param context The editor state and cursor.
 * @returns The options, or null for none.
 */
export async function completeFromConsole(context: CompletionContext): Promise<CompletionResult | null> {
  const line = context.state.doc.lineAt(context.pos);
  const request = findCompletionRequest(line.text.slice(0, context.pos - line.from), context.pos);
  if (!request) return null;
  const isPlainName = !request.expression.includes('.');
  if (isPlainName && !context.explicit && request.expression.length < MINIMUM_NAME_LETTERS) return null;
  try {
    const candidates = await callBackend('terminal:completions', { text: request.expression });
    const options = toCompletionOptions(candidates ?? []);
    if (options.length === 0) return null;
    return { from: request.from, options, validFor: /^[A-Za-z0-9_]*$/ };
  } catch {
    return null;
  }
}
