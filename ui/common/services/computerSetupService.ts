/**
 * @fileoverview Service for the step of the telescope computer's setup that needs the user's password.
 */

import { callBackend } from './backendApi';
import type { ComputerSetup } from '../types/backendTypes';
export type { ComputerSetup } from '../types/backendTypes';

/** The backend asks the telescope computer, which takes longer over a weak link. */
const ASK_TIMEOUT_MS = 60000;

/**
 * Asks which command, if any, the setup needs the user to run.
 * @return The command and whether a terminal can open.
 */
export async function getComputerSetup(): Promise<ComputerSetup> {
    return callBackend('observatory:get_computer_setup', {}, { silent: true, timeoutMs: ASK_TIMEOUT_MS });
}

/**
 * Opens a terminal with the command, on the computer that runs the backend.
 * @return The command and whether a terminal can open.
 */
export async function openComputerSetup(): Promise<ComputerSetup> {
    return callBackend('observatory:open_computer_setup', {}, { timeoutMs: ASK_TIMEOUT_MS });
}
