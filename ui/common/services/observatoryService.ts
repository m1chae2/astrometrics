/**
 * @fileoverview Service for the observatory-wide monitoring/controller mode
 * toggle -- the real backing for the retired "Safe Mode" config checkbox.
 * Aligns with the Google TypeScript Style Guide.
 */

import { callBackend, SafetyModeResult, ObservatoryConfigurationChoices } from './backendApi';
import type { ObservatorySourceState } from '../types/backendTypes';
export type { ObservatorySourceState } from '../types/backendTypes';

/**
 * Moves every hardware-facing capability toward DELEGATED ("monitoring
 * mode"): watches and computes against every capability, issuing nothing.
 * Always fully succeeds.
 * @param evidenceNote Optional human-readable note recorded on the transition.
 * @return Which capabilities reached DELEGATED (always all of them).
 */
export async function enterMonitoringMode(evidenceNote = ''): Promise<SafetyModeResult> {
    return callBackend('observatory:enter_monitoring_mode', { reason: evidenceNote });
}

/**
 * Moves every hardware-facing capability toward AUTHORITATIVE ("controller
 * mode"). A capability not yet eligible (a correction capability not
 * already shadowed, or capture before its dependencies are authoritative)
 * is reported in the result's `rejected` map rather than silently skipped
 * or forced -- callers must surface that to the user, not swallow it.
 * @param evidenceNote Optional human-readable note recorded on each
 *     successful transition.
 * @return Which capabilities reached AUTHORITATIVE, and why any that
 *     didn't were rejected.
 */
export async function enterControllerMode(evidenceNote = ''): Promise<SafetyModeResult> {
    return callBackend('observatory:enter_controller_mode', { reason: evidenceNote });
}

/** Where the app gets its observatory from. */
/** `no_telescope` is a state, not a choice: the chosen simulator failed to start and the app has no telescope. */
export type ObservatorySource = 'real' | 'simulated' | 'no_telescope';

/** How the backend was launched: the world it runs in, from the config's [Launch] section. */
export interface ObservatoryLaunch {
    /** The chip text, for example "SIMULATOR" or "SIMULATOR FAILED". */
    label: string;
    /** True when the app is on the real telescope hardware. */
    live_hardware: boolean;
    /** True when the library is a throwaway copy. */
    disposable_library: boolean;
    /** True when nothing leaves this computer. */
    offline: boolean;
    /** Config keys the app will not let the user change. */
    locked_keys: string[];
}


/**
 * Says whether the launch is not on live hardware, so the app shows a chip for it.
 * @param state The backend's report.
 * @return True when there is a launch and it is not on live hardware.
 */
export function isNotLiveLaunch(state: ObservatorySourceState | null | undefined): boolean {
    return !!state?.launch && !state.launch.live_hardware;
}

/**
 * Lists the simulator commands that stay off, in plain words, for a tooltip or a reason text.
 * @param state The backend's report.
 * @return A sentence such as "Still off: autofocus (needs a focus model).", or an empty text.
 */
export function describeCommandsStillOff(state: ObservatorySourceState | undefined): string {
    const off = Object.entries(state?.commands?.off ?? {});
    if (off.length === 0) return '';
    const words = off.map(([name, reason]) => `${name.toLowerCase().replace(/_/g, ' ')} (${reason})`);
    return `Still off: ${words.join('; ')}.`;
}

/**
 * Asks which observatory source the backend is using.
 * @return The source state.
 */
export async function getObservatorySource(): Promise<ObservatorySourceState> {
    // Quiet: the header asks again until the backend answers, and a backend that is still starting is a status.
    return callBackend('observatory:get_source', {}, { silent: true, maxRetries: 0 });
}

/**
 * Saves a new observatory source. The backend starts again to use it, so the caller must wait for it to come back.
 * @param source The new source.
 * @return Whether the backend is restarting, and the source it saved.
 */
export async function setObservatorySource(source: ObservatorySource): Promise<{ restarting: boolean; source: string }> {
    return callBackend('observatory:set_source', { source });
}

/**
 * Starts the setup of the simulator, which goes on in the background. The source report says how far it is.
 * @return How far the setup is.
 */
export async function setUpSimulator(): Promise<ObservatorySourceState['setup']> {
    return callBackend('observatory:set_up_simulator', {});
}

/** Seconds between looks at the backend while it restarts. */
const RESTART_POLL_MS = 1000;
/** Longest wait for the backend to come back, in milliseconds. */
const RESTART_TIMEOUT_MS = 180000;

/**
 * Waits until the backend has restarted and answers again.
 *
 * It first waits for the old backend to go away (a call fails), then for the new one to answer. If the old one
 * never goes away within the first seconds (nothing was restarting), it returns as soon as a call succeeds.
 * @param isRestarting True when the backend was told to restart.
 * @return True when the backend answers again, false if it did not within the time limit.
 */
export async function waitForBackendRestart(isRestarting: boolean): Promise<boolean> {
    const started = Date.now();
    let sawDown = !isRestarting;
    while (Date.now() - started < RESTART_TIMEOUT_MS) {
        await new Promise((resolve) => setTimeout(resolve, RESTART_POLL_MS));
        try {
            const state = await callBackend('observatory:get_source', {}, { silent: true, maxRetries: 0, timeoutMs: 3000 });
            if ((sawDown || Date.now() - started > 8000) && state.ready !== false) {
                // Back, and the simulated telescope (if any) is up or has failed.
                return Boolean(state);
            }
        } catch {
            sawDown = true;
        }
    }
    return false;
}

/**
 * Lists the stored observatory configurations and says which one is the default.
 * @param options Optional abort signal.
 * @return The configurations and the default's id.
 */
export async function listObservatoryConfigurations(options?: { signal?: AbortSignal }): Promise<ObservatoryConfigurationChoices> {
    return callBackend('observatory:list_configurations', {}, options);
}

/**
 * Makes a stored configuration the default one. It becomes the equipment on the telescope too, when the settings list it.
 * @param configurationId The configuration's id.
 * @return True when the default was saved.
 */
export async function setDefaultObservatoryConfiguration(configurationId: string): Promise<boolean> {
    return callBackend('observatory:set_default_configuration', { configuration_id: configurationId });
}
