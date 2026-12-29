/**
 * @fileoverview Decides which files an "Analyze" click sends to the backend.
 *
 * Every analysis names one stack: the stack chosen in the stack chooser. Photometry and astrometry
 * need an image stack. Spectroscopy needs a spectrum stack (a stack whose filter is a grating) and
 * also needs the target to have an image stack to take its astrometry from. A stage whose stack is
 * missing is off: a single frame is never analyzed in place of a stack.
 *
 * Spectroscopy measures a stacked spectral image, which has the best signal-to-noise ratio, and
 * sets the baseline for the target's dispersion geometry, wavelengths, absorption features and
 * spectral type.
 */

/** Filter names that mean the frames are spectroscopy frames. */
const SPECTRAL_FILTER_TYPES = ['SPEC', 'Spectroscopy', 'Star Analyzer 200'];

/** What an analysis run should be given. */
export interface AnalysisSelection {
    /** Paths of the files to analyze. */
    paths: string[];
    /** The stacked file the run is for (sent as `stack_path`), or undefined when it is not a stack run. */
    stackPath?: string;
    /** Filter type to tell the backend, or undefined to let it decide. */
    filterType?: string;
    /** Stages to run by name. Left out to let the backend choose from the files. */
    stages?: AnalysisStage[];
}

/** Everything the choice depends on. */
export interface AnalysisSelectionInput {
    /** The filter shared by the files in view, or null when mixed or none. */
    filterType: string | null;
    /** Path of the stack chosen in the stack chooser, or null when the target has no stack. */
    stackPath: string | null;
    /** Whether the chosen stack is a spectrum (its filter is a grating). */
    stackIsSpectrum: boolean;
    /** The stacks of the target: the path of each and whether it is a spectrum. */
    stacks: ReadonlyArray<{ stacked_image: string; is_spectrum?: boolean }>;
    /** Paths the user ticked in the file list. */
    checkedFiles: ReadonlySet<string>;
    /** Paths of every file in the current view. */
    filteredFilePaths: readonly string[];
}

/**
 * Says whether a filter name means spectroscopy.
 * @param filterType The filter name, or null.
 * @returns True for a spectroscopy filter.
 */
export function isSpectralFilter(filterType: string | null | undefined): boolean {
    return filterType !== null && filterType !== undefined && SPECTRAL_FILTER_TYPES.includes(filterType);
}

/** The analysis stages the Analyze Target menu can run by name. */
export type AnalysisStage = 'astrometry' | 'photometry' | 'spectroscopy';

/** The kind of frame an analysis stage works on. */
export type AnalysisFrameKind = 'imaging' | 'spectral';

/** Whether one menu stage can run now, and why not when it cannot. */
export interface StageAvailability {
    /** True when the stage can be started. */
    enabled: boolean;
    /** The reason the stage is off, as text. Empty when the stage is on. */
    reason: string;
}

/** The reason shown when an image stage is asked while the chosen stack is a spectrum. */
export const SPECTRUM_STACK_CHOSEN_REASON = 'The chosen stack is a spectrum. Choose an image stack first';

/** The reason shown when spectroscopy is asked while the chosen stack is an image. */
export const IMAGE_STACK_CHOSEN_REASON = 'The chosen stack is an image. Choose a spectrum stack first';

/** The reason shown when the main Analyze Target click has no stack. */
export const NO_SOURCE_TO_ANALYZE_REASON = 'Stack the frames first';

/** The reason shown when astrometry or photometry has nothing to work on. */
export const NO_IMAGING_SOURCE_REASON = 'Stack the luminance frames first';

/** The reason shown when spectroscopy has no spectral image to work on. */
export const NO_SPECTRAL_SOURCE_REASON = 'Stack the spectral frames first';

/** The reason shown when spectroscopy cannot get the astrometry it needs first. */
export const NO_ASTROMETRY_SOURCE_REASON =
    'Spectroscopy needs astrometry first. Stack the luminance frames first';

/**
 * Gives the chosen stack when it is of the kind an analysis needs. A stack of the other kind is never used.
 *
 * @param input The current selection state.
 * @param kind The kind of frame the analysis works on.
 * @returns The stack's path, or null when there is nothing to analyze.
 */
export function chooseSource(input: AnalysisSelectionInput, kind: AnalysisFrameKind): string | null {
    return input.stackPath && input.stackIsSpectrum === (kind === 'spectral') ? input.stackPath : null;
}

/**
 * Says why a stage has no source: the chosen stack is of the other kind (and the target has a stack
 * of the needed kind to choose instead), or there is nothing yet.
 *
 * @param input The current selection state.
 * @param kind The kind of frame the stage works on.
 * @param noSourceReason The reason to give when the target simply has nothing of that kind.
 * @returns The reason text.
 */
function reasonForNoSource(input: AnalysisSelectionInput, kind: AnalysisFrameKind, noSourceReason: string): string {
    const wantSpectrum = kind === 'spectral';
    const hasStackOfKind = input.stacks.some((stack) => Boolean(stack.is_spectrum) === wantSpectrum);
    if (input.stackPath && input.stackIsSpectrum !== wantSpectrum && hasStackOfKind) {
        return wantSpectrum ? IMAGE_STACK_CHOSEN_REASON : SPECTRUM_STACK_CHOSEN_REASON;
    }
    return noSourceReason;
}

/**
 * Says which menu stages can run now.
 *
 * Astrometry and photometry need an imaging stack. Spectroscopy needs a spectral stack, and also
 * needs astrometry to be able to run.
 *
 * @param input The current selection state.
 * @returns For each stage, whether it is on and the reason when it is off.
 */
export function describeStageAvailability(input: AnalysisSelectionInput): Record<AnalysisStage, StageAvailability> {
    const canRunAstrometry = chooseSource(input, 'imaging') !== null;
    const hasSpectralSource = chooseSource(input, 'spectral') !== null;
    // Spectroscopy takes its astrometry from an image stack.
    const hasImagingSource = input.stacks.some((stack) => !stack.is_spectrum);
    const imagingState: StageAvailability = canRunAstrometry
        ? { enabled: true, reason: '' }
        : { enabled: false, reason: reasonForNoSource(input, 'imaging', NO_IMAGING_SOURCE_REASON) };
    let spectroscopyState: StageAvailability = { enabled: true, reason: '' };
    if (!hasSpectralSource) {
        spectroscopyState = { enabled: false, reason: reasonForNoSource(input, 'spectral', NO_SPECTRAL_SOURCE_REASON) };
    } else if (!hasImagingSource) {
        spectroscopyState = { enabled: false, reason: NO_ASTROMETRY_SOURCE_REASON };
    }
    return {
        astrometry: imagingState,
        photometry: imagingState,
        spectroscopy: spectroscopyState,
    };
}

/**
 * Chooses the file for one named stage of the Analyze Target menu.
 *
 * @param input The current selection state.
 * @param stage The stage the user picked.
 * @returns The file, stack and filter type to send, or null when the stage cannot run.
 */
export function chooseStageSelection(input: AnalysisSelectionInput, stage: AnalysisStage): AnalysisSelection | null {
    if (!describeStageAvailability(input)[stage].enabled) return null;
    if (stage === 'spectroscopy') {
        const source = chooseSource(input, 'spectral');
        return source ? { paths: [source], stackPath: source, filterType: 'SPEC' } : null;
    }
    const source = chooseSource(input, 'imaging');
    const filterType = isSpectralFilter(input.filterType) ? undefined : input.filterType || undefined;
    return source ? { paths: [source], stackPath: source, filterType } : null;
}

/**
 * Chooses the files for the main "Analyze Target" click. It names no stages: the backend chooses them
 * from the kind of the stack.
 *
 * The chosen stack is analyzed: an image stack gets photometry, a spectrum stack gets spectroscopy.
 * With no stack, nothing is returned and the action is off. The backend reports a stage it had to skip in the job message.
 *
 * @param input The current selection state.
 * @returns The files, stack and filter type to analyze, or null when there is nothing to analyze.
 */
export function chooseAnalysisSelection(input: AnalysisSelectionInput): AnalysisSelection | null {
    if (!input.stackPath) return null;
    return {
        paths: [input.stackPath],
        stackPath: input.stackPath,
        filterType: input.stackIsSpectrum ? 'SPEC' : (isSpectralFilter(input.filterType) ? undefined : input.filterType || undefined),
    };
}
