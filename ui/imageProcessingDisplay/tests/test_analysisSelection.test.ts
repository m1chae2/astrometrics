/**
 * @fileoverview Tests for choosing which files and stack an Analyze click sends. Every analysis
 * names the stack chosen in the stack chooser: image stages need an image stack, and spectroscopy
 * needs a spectrum stack.
 */

import { describe, expect, it } from 'vitest';
import {
    AnalysisSelectionInput,
    IMAGE_STACK_CHOSEN_REASON,
    NO_ASTROMETRY_SOURCE_REASON,
    NO_IMAGING_SOURCE_REASON,
    NO_SPECTRAL_SOURCE_REASON,
    NO_RAW_SPECTRAL_FRAMES_REASON,
    SPECTRUM_STACK_CHOSEN_REASON,
    chooseAnalysisSelection,
    chooseStageSelection,
    describeStageAvailability,
} from '../utils/analysisSelection';

const IMAGE_STACK = '/stacks/Vega/Vega_L_Stacked.fits';
const SECOND_IMAGE_STACK = '/stacks/Vega/Vega_R_Stacked.fits';
const SPECTRUM_STACK = '/stacks/Vega/Vega_SPEC_Stacked.fits';

/** A target with a spectrum stack only, the spectrum chosen. */
const spectrumOnly: AnalysisSelectionInput = {
    filterType: 'SPEC',
    stackPath: SPECTRUM_STACK,
    stackIsSpectrum: true,
    stacks: [{ stackedImage: SPECTRUM_STACK, isSpectrum: true }],
    checkedFiles: new Set<string>(),
    selectedFile: null,
    filteredFilePaths: ['/lights/Vega/raw_001.fits', '/lights/Vega/raw_002.fits'],
};

/** A target with two image stacks of one setup (L and R) and a spectrum, the image L stack chosen. */
const imageChosen: AnalysisSelectionInput = {
    ...spectrumOnly,
    filterType: 'L',
    stackPath: IMAGE_STACK,
    stackIsSpectrum: false,
    stacks: [
        { stackedImage: IMAGE_STACK, isSpectrum: false },
        { stackedImage: SECOND_IMAGE_STACK, isSpectrum: false },
        { stackedImage: SPECTRUM_STACK, isSpectrum: true },
    ],
};

/** A target with no stack at all. */
const noStacks: AnalysisSelectionInput = {
    ...spectrumOnly,
    filterType: 'L',
    stackPath: null,
    stackIsSpectrum: false,
    stacks: [],
};

describe('chooseAnalysisSelection', () => {
    it('analyzes the chosen image stack and names it, whatever is ticked or previewed', () => {
        const selection = chooseAnalysisSelection({
            ...imageChosen,
            checkedFiles: new Set(['/lights/Vega/raw_001.fits']),
            selectedFile: '/lights/Vega/raw_002.fits',
            selectedFileFilter: 'L',
        });
        expect(selection).toEqual({ paths: [IMAGE_STACK], stackPath: IMAGE_STACK, filterType: 'L' });
    });

    it('names the chosen stack, so two filters on one setup never collide', () => {
        const second = chooseAnalysisSelection({ ...imageChosen, stackPath: SECOND_IMAGE_STACK, filterType: 'R' });
        expect(second?.stackPath).toBe(SECOND_IMAGE_STACK);
        expect(second?.paths).toEqual([SECOND_IMAGE_STACK]);
    });

    it('analyzes the chosen spectrum stack alone, even when raw frames are ticked or previewed', () => {
        const selection = chooseAnalysisSelection({
            ...spectrumOnly,
            checkedFiles: new Set(['/lights/Vega/raw_001.fits']),
            selectedFile: '/lights/Vega/raw_002.fits',
            selectedFileFilter: 'SPEC',
        });
        expect(selection).toEqual({ paths: [SPECTRUM_STACK], stackPath: SPECTRUM_STACK, filterType: 'SPEC' });
    });

    it('uses the selected file, not the ticked files, when there is no stack', () => {
        const selection = chooseAnalysisSelection({
            ...noStacks,
            checkedFiles: new Set(['/lights/Vega/raw_001.fits']),
            selectedFile: '/lights/Vega/raw_002.fits',
            selectedFileFilter: 'L',
        });
        expect(selection?.paths).toEqual(['/lights/Vega/raw_002.fits']);
        expect(selection?.stackPath).toBeUndefined();
    });

    it('is off with no stack and no selected file, even when files are in view', () => {
        expect(chooseAnalysisSelection(noStacks)).toBeNull();
    });
});

describe('describeStageAvailability', () => {
    it('turns the image stages on and spectroscopy off while an image stack is chosen', () => {
        const availability = describeStageAvailability(imageChosen);
        expect(availability.astrometry.enabled).toBe(true);
        expect(availability.photometry.enabled).toBe(true);
        expect(availability.spectroscopy).toEqual({ enabled: false, reason: IMAGE_STACK_CHOSEN_REASON });
    });

    it('turns spectroscopy on and the image stages off while a spectrum stack is chosen', () => {
        const availability = describeStageAvailability({ ...imageChosen, stackPath: SPECTRUM_STACK, stackIsSpectrum: true });
        expect(availability.spectroscopy.enabled).toBe(true);
        expect(availability.astrometry).toEqual({ enabled: false, reason: SPECTRUM_STACK_CHOSEN_REASON });
        expect(availability.photometry.enabled).toBe(false);
    });

    it('gives the plain reason for the image stages when the target has only a spectrum stack', () => {
        const availability = describeStageAvailability(spectrumOnly);
        expect(availability.astrometry).toEqual({ enabled: false, reason: NO_IMAGING_SOURCE_REASON });
    });

    it('turns spectroscopy off when the target has no image to take astrometry from', () => {
        const availability = describeStageAvailability(spectrumOnly);
        expect(availability.spectroscopy).toEqual({ enabled: false, reason: NO_ASTROMETRY_SOURCE_REASON });
    });

    it('gives the plain reason for spectroscopy when the target has only image stacks', () => {
        const availability = describeStageAvailability({ ...imageChosen, stacks: imageChosen.stacks.slice(0, 2) });
        expect(availability.spectroscopy).toEqual({ enabled: false, reason: NO_SPECTRAL_SOURCE_REASON });
    });

    it('gives the plain reasons when the target has no stack at all', () => {
        const availability = describeStageAvailability(noStacks);
        expect(availability.astrometry).toEqual({ enabled: false, reason: NO_IMAGING_SOURCE_REASON });
        expect(availability.spectroscopy).toEqual({ enabled: false, reason: NO_SPECTRAL_SOURCE_REASON });
    });

    it('accepts a selected frame when the target has no stack of that kind', () => {
        const availability = describeStageAvailability({
            ...noStacks,
            selectedFile: '/lights/Vega/raw_001.fits',
            selectedFileFilter: 'L',
        });
        expect(availability.astrometry.enabled).toBe(true);
        expect(availability.spectroscopy.enabled).toBe(false);
    });

    it('does not use a selected frame when a stack of that kind exists but is not chosen', () => {
        const availability = describeStageAvailability({
            ...imageChosen,
            stackPath: SPECTRUM_STACK,
            stackIsSpectrum: true,
            selectedFile: '/lights/Vega/raw_001.fits',
            selectedFileFilter: 'L',
        });
        expect(availability.astrometry.enabled).toBe(false);
    });
});

describe('chooseStageSelection', () => {
    it('sends the chosen stack, named, for an image stage', () => {
        expect(chooseStageSelection(imageChosen, 'astrometry')).toEqual({
            paths: [IMAGE_STACK],
            stackPath: IMAGE_STACK,
            filterType: 'L',
        });
    });

    it('sends the chosen spectrum stack, named, for spectroscopy', () => {
        const input = { ...imageChosen, stackPath: SPECTRUM_STACK, stackIsSpectrum: true };
        expect(chooseStageSelection(input, 'spectroscopy')).toEqual({
            paths: [SPECTRUM_STACK],
            stackPath: SPECTRUM_STACK,
            filterType: 'SPEC',
        });
    });

    it('returns null for a stage that is off', () => {
        expect(chooseStageSelection(imageChosen, 'spectroscopy')).toBeNull();
        expect(chooseStageSelection(noStacks, 'photometry')).toBeNull();
    });
});

describe('the Spectral Variation stage', () => {
    it('follows every raw frame in view when none is ticked, naming no stack', () => {
        expect(chooseStageSelection(spectrumOnly, 'spectral_variation')).toEqual({
            paths: ['/lights/Vega/raw_001.fits', '/lights/Vega/raw_002.fits'],
            filterType: 'SPEC',
        });
    });

    it('prefers the ticked frames', () => {
        const selection = chooseStageSelection(
            { ...spectrumOnly, checkedFiles: new Set(['/lights/Vega/raw_002.fits']) },
            'spectral_variation'
        );
        expect(selection?.paths).toEqual(['/lights/Vega/raw_002.fits']);
    });

    it('is off, with a reason, for a non-spectral filter', () => {
        const input = { ...spectrumOnly, filterType: 'L' };
        expect(describeStageAvailability(input).spectral_variation).toEqual({
            enabled: false,
            reason: NO_RAW_SPECTRAL_FRAMES_REASON,
        });
        expect(chooseStageSelection(input, 'spectral_variation')).toBeNull();
    });
});
