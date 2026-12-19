/**
 * @fileoverview The Spectrum chart of the Astronomy Manager: the star's brightness at each wavelength, with the
 * spectral lines the library found marked and labeled above the plot, and up to two thin dashed reference
 * spectra (the classifier's best match and the one nearest the catalog type) drawn over it. The chart shows
 * no hover readout. Brightness is shown normalized: each curve is scaled so its median near 5,556 Angstroms is
 * 1 (display only; nothing stored changes). A click on the star's own line adds a marker at the nearest
 * measured wavelength, a thin white line with a small label; a click near an existing marker removes it. The
 * chart keeps the user's zoom while the same star stays open.
 */

import { readThemeToken } from '../../common/utils/themeToken';
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { PlotlyTrace, buildLayout } from '../../common/utils/plotTools';
import { BasePlot } from '../../common/components/plotting/BasePlot';
import '../styles/astronomyViewer.css';

import { Spectrum } from '../../common/types/backendTypes';
import { StarReferenceSpectrumTransfer, StarSpectralFeatureTransfer } from '../../common/types/backendTypes';
import {
    assignLabelRows,
    featureWavelength,
    featureLineDash,
    featureLabelWithPartners,
    plainFeatureName,
    significantFeatures,
    unmeasuredFeaturesWithPlace,
} from '../../common/utils/starDisplayFormat';

import { Skeleton } from '../../common/components/Skeleton';
interface Props {
    astronomyData: (Spectrum & { wavelength: number[]; spectrumFlux: number[] }) | null;
    loading: boolean;
    error?: string | null;
    active?: boolean;
}

// Feature labels are printed horizontally above the plot, on rows that are stacked
// when neighbors would overlap. These sizes are in pixels.
const FEATURE_LABEL_FONT_SIZE = 12;
// About the width of one character of 12 px text.
const FEATURE_LABEL_CHARACTER_WIDTH = 7;
const FEATURE_LABEL_GAP = 6;
// The height of one row of labels, and the space between the top of the plot and the first row.
const FEATURE_LABEL_ROW_HEIGHT = 17;
const FEATURE_LABEL_FIRST_ROW_OFFSET = 10;
// The plot is wider than this on most screens. A low estimate only makes labels use an extra row
// where they would not have overlapped, and never lets two overlap.
const ASSUMED_PLOT_WIDTH = 700;
// Space kept above the plot for things other than labels, and the plot's normal top margin.
const PLOT_TOP_MARGIN = 20;
// Space kept either side of the plotted data on the x-axis, as a share of its width.
const X_AXIS_MARGIN_FRACTION = 0.02;

/**
 * The wavelengths that have a finite observed brightness. The stored grid can be wider than the
 * measurement (its brightness is NaN, sent as null, outside it), and those samples must not set the axis.
 *
 * @param astronomyData - The star's data, or null/undefined while loading.
 * @returns The finite wavelengths whose brightness is a finite number.
 */
function observedWavelengths(astronomyData: any): number[] {
    const flux: unknown[] = astronomyData?.spectrumFlux ?? [];
    return ((astronomyData?.wavelength ?? []) as unknown[]).filter(
        (value, index): value is number =>
            typeof value === 'number' && Number.isFinite(value) && typeof flux[index] === 'number' && Number.isFinite(flux[index])
    );
}
// Legend entries sit below the plot.
const LEGEND_BOTTOM_MARGIN = 50;
// Extra room that keeps the legend clear of the x-axis title, in pixels, and where the legend starts
// below the plot as a share of the plot height.
const LEGEND_AXIS_TITLE_CLEARANCE = 28;
const LEGEND_Y_OFFSET = -0.3;
// A click marker names a line when one is within one resolution element of it. This is used when the
// extraction gave no resolution; it is about what the grating and camera can separate, in Angstroms.
const DEFAULT_RESOLUTION_ELEMENT_ANGSTROM = 30;
// The click marker's label sits this far from the line, and flips to the left of the line past this
// share of the x-axis so it stays inside the plot.
const MARKER_LABEL_SHIFT_PIXELS = 4;
const MARKER_LABEL_FLIP_FRACTION = 0.7;
// Markers closer than this many samples, or this share of the visible x-axis (whichever is larger), count
// as one place: a click that near an existing marker removes it.
const MARKER_REMOVE_SAMPLE_COUNT = 2;
const MARKER_REMOVE_AXIS_FRACTION = 0.015;
// Labels of close markers are placed on this many heights so they do not sit on top of each other.
const MARKER_LABEL_ROW_COUNT = 3;
// Brightness is shown relative to its median in this window, which holds 5,556 Angstroms, the wavelength
// where the Pickles reference library is normalized.
const NORMALIZATION_WINDOW_ANGSTROM: [number, number] = [5450, 5650];

/**
 * Finds the middle value of a list of numbers.
 * @param values The numbers; must not be empty.
 * @returns The median.
 */
function medianOf(values: number[]): number {
    const sorted = [...values].sort((a, b) => a - b);
    const middle = Math.floor(sorted.length / 2);
    return sorted.length % 2 === 1 ? sorted[middle] : (sorted[middle - 1] + sorted[middle]) / 2;
}

/**
 * Finds the number to multiply a curve by so its median brightness between 5,450 and 5,650 Angstroms is 1.
 * A curve with no finite samples in that window uses the median over its whole finite range instead.
 * @param wavelengths The curve's wavelengths in Angstroms.
 * @param flux The curve's brightness at each wavelength; non-finite samples are skipped.
 * @returns The scale factor, or 1 when the curve has no usable samples or its median is not above zero.
 */
export function normalizationFactor(wavelengths: ArrayLike<unknown>, flux: ArrayLike<unknown>): number {
    const inWindow: number[] = [];
    const everywhere: number[] = [];
    for (let index = 0; index < wavelengths.length; index += 1) {
        const wavelength = wavelengths[index];
        const brightness = flux[index];
        if (typeof wavelength !== 'number' || !Number.isFinite(wavelength)) continue;
        if (typeof brightness !== 'number' || !Number.isFinite(brightness)) continue;
        everywhere.push(brightness);
        if (wavelength >= NORMALIZATION_WINDOW_ANGSTROM[0] && wavelength <= NORMALIZATION_WINDOW_ANGSTROM[1]) {
            inWindow.push(brightness);
        }
    }
    const samples = inWindow.length > 0 ? inWindow : everywhere;
    if (samples.length === 0) return 1;
    const median = medianOf(samples);
    return median > 0 ? 1 / median : 1;
}

/**
 * Multiplies every finite brightness by a factor and leaves the other entries (missing samples) as they are.
 * @param flux The brightness values.
 * @param factor The number to multiply by.
 * @returns A new list of the same length.
 */
export function scaleFlux(flux: ArrayLike<unknown>, factor: number): number[] {
    return Array.from(flux, (value) =>
        typeof value === 'number' && Number.isFinite(value) ? value * factor : (value as number)
    );
}

/**
 * Finds how far from a click an existing marker must be to count as the same place: two samples as wide as the
 * nearer gap beside the clicked sample, or a small share of the visible x-axis, whichever is larger. The sample gap is read
 * beside the clicked sample, because spectra are not evenly spaced and the smallest gap anywhere may be
 * far smaller than the gap where the user clicked.
 * @param wavelengths The spectrum's wavelengths in Angstroms.
 * @param flux The spectrum's brightness; samples with no finite brightness are skipped.
 * @param snapped The wavelength of the clicked sample.
 * @param visibleSpanAngstrom The width of the visible x-axis in Angstroms.
 * @returns The distance in Angstroms.
 */
export function markerRemovalDistance(
    wavelengths: ArrayLike<unknown>,
    flux: ArrayLike<unknown>,
    snapped: number,
    visibleSpanAngstrom: number
): number {
    let gapBelow = Infinity;
    let gapAbove = Infinity;
    for (let index = 0; index < wavelengths.length; index += 1) {
        const wavelength = wavelengths[index];
        const brightness = flux[index];
        if (typeof wavelength !== 'number' || !Number.isFinite(wavelength) || wavelength === snapped) continue;
        if (typeof brightness !== 'number' || !Number.isFinite(brightness)) continue;
        if (wavelength < snapped) gapBelow = Math.min(gapBelow, snapped - wavelength);
        else gapAbove = Math.min(gapAbove, wavelength - snapped);
    }
    const nearerGap = Math.min(gapBelow, gapAbove);
    const sampleGap = Number.isFinite(nearerGap) ? nearerGap : 0;
    return Math.max(MARKER_REMOVE_SAMPLE_COUNT * sampleGap, MARKER_REMOVE_AXIS_FRACTION * visibleSpanAngstrom);
}

/**
 * Removes the marker nearest the click when one lies within the removal distance; otherwise adds a marker.
 * A click within the distance of any marker never adds one.
 * @param markers The marked wavelengths so far.
 * @param snapped The wavelength of the clicked sample.
 * @param removalDistanceAngstrom How close an existing marker must be to be removed instead.
 * @param clickedWavelength Where the click landed in data coordinates; a marker is matched on the nearer of
 *     this and the snapped wavelength. Defaults to the snapped wavelength.
 * @param allowAdd False when the click may only remove (a click that landed on another curve).
 * @returns The new list of markers, sorted by wavelength.
 */
export function toggleMarker(
    markers: number[],
    snapped: number,
    removalDistanceAngstrom: number,
    clickedWavelength: number = snapped,
    allowAdd: boolean = true
): number[] {
    let nearestIndex = -1;
    let nearestGap = Infinity;
    markers.forEach((marked, index) => {
        const gap = Math.min(Math.abs(marked - snapped), Math.abs(marked - clickedWavelength));
        if (gap <= removalDistanceAngstrom && gap < nearestGap) {
            nearestGap = gap;
            nearestIndex = index;
        }
    });
    if (nearestIndex < 0 && !allowAdd) return markers;
    const next = nearestIndex >= 0 ? markers.filter((_, index) => index !== nearestIndex) : [...markers, snapped];
    return next.sort((a, b) => a - b);
}

/**
 * Picks a label height for each marker so labels that would overlap sit at different heights.
 * @param spans For each marker in left-to-right order, the left and right edge of its label in pixels.
 * @param rowCount How many heights are available.
 * @returns For each marker, its row number (0 is the top row).
 */
export function assignMarkerRows(spans: Array<[number, number]>, rowCount: number): number[] {
    const rightEdges: number[] = new Array(rowCount).fill(-Infinity);
    return spans.map(([left, right]) => {
        let row = rightEdges.findIndex((edge) => edge < left);
        if (row < 0) row = rightEdges.indexOf(Math.min(...rightEdges));
        rightEdges[row] = right;
        return row;
    });
}

/**
 * Finds the measured sample closest in wavelength to a clicked place.
 * @param wavelengths The spectrum's wavelengths in Angstroms.
 * @param flux The spectrum's brightness at each wavelength; samples with no finite brightness are skipped.
 * @param clickedWavelength The wavelength where the user clicked, in Angstroms.
 * @returns The wavelength of the nearest measured sample, or null when there is none.
 */
export function nearestSampleWavelength(
    wavelengths: ArrayLike<unknown>,
    flux: ArrayLike<unknown>,
    clickedWavelength: number
): number | null {
    let nearest: number | null = null;
    for (let index = 0; index < wavelengths.length; index += 1) {
        const wavelength = wavelengths[index];
        const brightness = flux[index];
        if (typeof wavelength !== 'number' || !Number.isFinite(wavelength)) continue;
        if (typeof brightness !== 'number' || !Number.isFinite(brightness)) continue;
        if (nearest === null || Math.abs(wavelength - clickedWavelength) < Math.abs(nearest - clickedWavelength)) {
            nearest = wavelength;
        }
    }
    return nearest;
}

/**
 * Writes the text of the click marker's label: the wavelength rounded to whole Angstroms, then the name of
 * the nearest drawn line when one lies within one resolution element.
 * @param wavelength The marked wavelength in Angstroms.
 * @param features The lines the chart draws.
 * @param resolutionElementAngstrom The smallest wavelength gap the instrument can separate.
 * @returns For example "6,563 Å" or "6,563 Å · Hydrogen (Hα)".
 */
export function markerLabelText(
    wavelength: number,
    features: StarSpectralFeatureTransfer[],
    resolutionElementAngstrom: number
): string {
    const rounded = Math.round(wavelength).toLocaleString('en-US');
    let nearestName: string | null = null;
    let nearestGap = Infinity;
    for (const feature of features) {
        const gap = Math.abs(featureWavelength(feature) - wavelength);
        if (gap <= resolutionElementAngstrom && gap < nearestGap) {
            nearestGap = gap;
            nearestName = plainFeatureName(String(feature.name));
        }
    }
    return nearestName ? `${rounded} Å · ${nearestName}` : `${rounded} Å`;
}

/**
 * Gives the key that tells Plotly when to forget the user's zoom: the open star and the full wavelength
 * range drawn for it. The same key keeps the zoom; a new star, or a new full range, resets the view.
 * @param starKey Identifies the open star.
 * @param fullRange The full x-axis range, or null when there is none.
 * @returns The key to give Plotly as `uirevision`.
 */
export function viewRevisionKey(starKey: string, fullRange: [number, number] | null): string {
    return fullRange ? `${starKey}|${fullRange[0]}|${fullRange[1]}` : starKey;
}

/**
 * Names a reference curve for the legend: "Best match F6V", or "Catalog F8V (F7V)" when the star's catalog
 * type differs from the reference drawn for it.
 * @param curve The reference spectrum.
 * @param catalogType The star's catalog spectral type, or an empty string when it has none.
 * @returns The legend label.
 */
export function referenceLegendName(curve: StarReferenceSpectrumTransfer, catalogType: string): string {
    if (curve.role === 'best_match') return `Best match ${curve.type}`;
    const shown = catalogType.trim();
    return shown && shown !== curve.type ? `Catalog ${curve.type} (${shown})` : `Catalog ${curve.type}`;
}

export const SpectrumViewer: React.FC<Props> = ({
    astronomyData,
    loading,
    error,
    active = false,
}) => {

    // Every named line (Balmer series, Ca II H&K, emission lines, etc.) the
    // backend tested for. Those it judged detected or possible are drawn in
    // blue; those found at a place but not measurable are drawn in red; the
    // rest are listed only in the Stellar Analysis panel.
    const testedSpectralFeatures = useMemo<StarSpectralFeatureTransfer[]>(
        () => (astronomyData?.spectroscopy?.features ?? []) as StarSpectralFeatureTransfer[],
        [astronomyData]
    );
    const probableSpectralFeatures = useMemo(
        () => significantFeatures(testedSpectralFeatures),
        [testedSpectralFeatures]
    );
    const unmeasuredSpectralFeatures = useMemo(
        () => unmeasuredFeaturesWithPlace(testedSpectralFeatures),
        [testedSpectralFeatures]
    );
    // Blue and red lines share one drawing path below; they differ only in color and wording. A line
    // outside the observed samples (first to last finite brightness) is left out, since it would only
    // stretch the x-axis into empty space.
    const markedSpectralFeatures = useMemo(() => {
        const observed = observedWavelengths(astronomyData);
        const first = observed.length > 0 ? Math.min(...observed) : -Infinity;
        const last = observed.length > 0 ? Math.max(...observed) : Infinity;
        return [...probableSpectralFeatures, ...unmeasuredSpectralFeatures].filter((feature) => {
            if (observed.length === 0) return true;
            const wavelength = featureWavelength(feature);
            return wavelength >= first && wavelength <= last;
        });
    }, [probableSpectralFeatures, unmeasuredSpectralFeatures, astronomyData]);

    const referenceSpectra = useMemo<StarReferenceSpectrumTransfer[]>(
        () => astronomyData?.spectroscopy?.referenceSpectra ?? [],
        [astronomyData]
    );

    // The wavelengths the user marked by clicking the star's line, sorted. Opening another star clears them.
    const starKey = String(astronomyData?.id ?? astronomyData?.name ?? '');
    const [markedWavelengths, setMarkedWavelengths] = useState<number[]>([]);
    useEffect(() => {
        setMarkedWavelengths([]);
    }, [starKey]);
    const rootRef = useRef<HTMLDivElement | null>(null);

    const resolutionElement =
        astronomyData?.spectroscopy?.resolutionElementAngstrom || DEFAULT_RESOLUTION_ELEMENT_ANGSTROM;

    const plotData: PlotlyTrace[] = useMemo(() => {
        if (!astronomyData) return [];
        const traces: PlotlyTrace[] = [];

        const accent = readThemeToken('--plot-accent', '#2196f3');

        // Add the main extraction's trace.
        if (Array.isArray(astronomyData.wavelength) && astronomyData.wavelength.length > 0) {
            traces.push({
                x: astronomyData.wavelength,
                y: scaleFlux(astronomyData.spectrumFlux, normalizationFactor(astronomyData.wavelength, astronomyData.spectrumFlux)),
                mode: 'lines',
                line: { color: accent, width: 3 },
                hoverinfo: 'none',
                name: 'Main Spectrum'
            });
        }

        // Thin dashed reference spectra on the same scale as the star's own, each in its own color.
        const catalogType = String(astronomyData.spectralType ?? '');
        for (const curve of referenceSpectra) {
            traces.push({
                x: curve.wavelengthsAngstrom ?? [],
                y: scaleFlux(
                    curve.flux ?? [],
                    normalizationFactor(curve.wavelengthsAngstrom ?? [], curve.flux ?? [])
                ),
                mode: 'lines',
                line: {
                    color: readThemeToken(
                        curve.role === 'best_match' ? '--plot-reference-best-match' : '--plot-reference-catalog',
                        curve.role === 'best_match' ? '#e95420' : '#26a269'
                    ),
                    width: 1,
                    dash: 'dash',
                },
                hoverinfo: 'none',
                showlegend: true,
                name: referenceLegendName(curve, catalogType),
            });
        }

        return traces;
    }, [astronomyData, referenceSpectra]);

    const layout = useMemo(() => {
        const base = buildLayout({
            xTitle: 'Wavelength (Å)',
            yTitle: 'Normalized flux'
        });
        // No hover readout anywhere on the chart.
        // The chart needs a hover mode for Plotly to send click events; every trace has hoverinfo 'none',
        // so nothing is drawn on hover.
        base.hovermode = 'closest';

        // The x-axis spans the plotted data (the spectrum and the reference curves) with a small margin,
        // not a fixed range.
        const plottedWavelengths = [
            ...observedWavelengths(astronomyData),
            ...referenceSpectra.flatMap((curve) => curve.wavelengthsAngstrom ?? []),
        ].filter((value: number) => Number.isFinite(value));
        let fullRange: [number, number] | null = null;
        if (plottedWavelengths.length > 1) {
            let lowest = Infinity;
            let highest = -Infinity;
            for (const value of plottedWavelengths) {
                if (value < lowest) lowest = value;
                if (value > highest) highest = value;
            }
            const margin = (highest - lowest) * X_AXIS_MARGIN_FRACTION;
            fullRange = [lowest - margin, highest + margin];
            base.xaxis = { ...base.xaxis, range: fullRange, autorange: false };
        }
        // Keeps the user's zoom through redraws while the same star is open (and double-click goes back to
        // the full range above). A different star changes the key, which resets the view.
        base.uirevision = viewRevisionKey(starKey, fullRange);
        if (referenceSpectra.length > 0) {
            base.showlegend = true;
            base.legend = {
                orientation: 'h',
                x: 0.5,
                xanchor: 'center',
                y: LEGEND_Y_OFFSET,
                yanchor: 'top',
                font: { size: FEATURE_LABEL_FONT_SIZE },
            };
            base.margin = { ...base.margin, b: LEGEND_BOTTOM_MARGIN + FEATURE_LABEL_ROW_HEIGHT + LEGEND_AXIS_TITLE_CLEARANCE };
        }

        const detectedColor = readThemeToken('--slate-blue-light', '#4b8ec8');
        const unmeasuredColor = readThemeToken('--plot-red', '#ff5252');
        const featureColor = (feature: StarSpectralFeatureTransfer) =>
            feature.verdict === 'not_measurable' ? unmeasuredColor : detectedColor;
        // A detected feature is drawn as a solid line. A possible one is a
        // fainter dashed line when the best-fit reference shows it too and a
        // fainter dotted line when not. A not-measurable one (a dip found at
        // a place whose depth cannot be given) is a dotted red line. The line
        // sits where the dip was actually found, which can differ a little
        // from the feature's rest wavelength.
        const featureX = featureWavelength;
        const featureShapes = markedSpectralFeatures.map((f) => ({
            type: 'line',
            x0: featureX(f),
            y0: 0,
            x1: featureX(f),
            y1: 1,
            xref: 'x',
            yref: 'paper',
            opacity: f.verdict === 'detected' ? 0.9 : 0.5,
            line: {
                color: featureColor(f),
                width: 1,
                dash: featureLineDash(f)
            }
        }));

        base.shapes = featureShapes;

        // Horizontal labels above the plot. Neighbors that would overlap go on higher rows, joined to
        // their line by a thin leader so it stays clear which line each name belongs to.
        const labelTexts = markedSpectralFeatures.map((f) => {
            // The label shows what the resolution cannot separate: it names every line this one is blended
            // with, whether or not that line is drawn (a blend partner that was not seen still blurs this one).
            const name = featureLabelWithPartners(String(f.name), f.blendedWith);
            return { plain: name, shown: f.verdict === 'detected' ? `<b>${name}</b>` : name };
        });
        const wavelengths = (astronomyData?.wavelength ?? []).filter((value: number) => Number.isFinite(value));
        const axisSpan = wavelengths.length > 1 ? Math.max(...wavelengths) - Math.min(...wavelengths) : 0;
        const labelRows = assignLabelRows(
            markedSpectralFeatures.map((f, index) => ({ x: featureX(f), text: labelTexts[index].plain })),
            axisSpan,
            ASSUMED_PLOT_WIDTH,
            FEATURE_LABEL_CHARACTER_WIDTH,
            FEATURE_LABEL_GAP
        );
        const rowsUsed = labelRows.length > 0 ? Math.max(...labelRows) + 1 : 0;
        if (rowsUsed > 0) {
            base.margin = {
                ...base.margin,
                t: PLOT_TOP_MARGIN + FEATURE_LABEL_FIRST_ROW_OFFSET + rowsUsed * FEATURE_LABEL_ROW_HEIGHT,
            };
        }

        base.annotations = markedSpectralFeatures.map((f, index) => {
            return {
                x: featureX(f),
                y: 1,
                xref: 'x',
                yref: 'paper',
                xanchor: 'center',
                yanchor: 'bottom',
                // The label sits `ay` pixels above the top of the line, joined to it by a leader.
                showarrow: true,
                arrowhead: 0,
                arrowwidth: 1,
                arrowcolor: featureColor(f),
                ax: 0,
                ay: -(FEATURE_LABEL_FIRST_ROW_OFFSET + labelRows[index] * FEATURE_LABEL_ROW_HEIGHT),
                text: labelTexts[index].shown,
                font: { color: featureColor(f), size: FEATURE_LABEL_FONT_SIZE },
            };
        });

        // The click markers: thin solid white lines across the plot, each with a small label inside its top
        // edge. Labels of close markers are put at different heights.
        if (markedWavelengths.length > 0) {
            const markerColor = readThemeToken('--white', '#ffffff');
            const spanForPixels = fullRange !== null ? fullRange[1] - fullRange[0] : 0;
            const labels = markedWavelengths.map((marked) =>
                markerLabelText(marked, markedSpectralFeatures, resolutionElement)
            );
            const flips = markedWavelengths.map(
                (marked) =>
                    fullRange !== null &&
                    (marked - fullRange[0]) / (fullRange[1] - fullRange[0]) > MARKER_LABEL_FLIP_FRACTION
            );
            const spans = markedWavelengths.map((marked, index): [number, number] => {
                const edge = spanForPixels > 0 ? ((marked - fullRange![0]) / spanForPixels) * ASSUMED_PLOT_WIDTH : 0;
                const width = labels[index].length * FEATURE_LABEL_CHARACTER_WIDTH + FEATURE_LABEL_GAP;
                return flips[index] ? [edge - width, edge] : [edge, edge + width];
            });
            const rows = assignMarkerRows(spans, MARKER_LABEL_ROW_COUNT);
            base.shapes = [
                ...featureShapes,
                ...markedWavelengths.map((marked) => ({
                    type: 'line',
                    x0: marked,
                    y0: 0,
                    x1: marked,
                    y1: 1,
                    xref: 'x',
                    yref: 'paper',
                    line: { color: markerColor, width: 1.5 },
                })),
            ];
            base.annotations = [
                ...base.annotations,
                ...markedWavelengths.map((marked, index) => ({
                    x: marked,
                    y: 1,
                    xref: 'x',
                    yref: 'paper',
                    showarrow: false,
                    xanchor: flips[index] ? 'right' : 'left',
                    yanchor: 'top',
                    xshift: flips[index] ? -MARKER_LABEL_SHIFT_PIXELS : MARKER_LABEL_SHIFT_PIXELS,
                    yshift: -rows[index] * FEATURE_LABEL_ROW_HEIGHT,
                    text: labels[index],
                    font: { color: markerColor, size: FEATURE_LABEL_FONT_SIZE },
                    bgcolor: readThemeToken('--plot-paper-bg', '#1e1e1e'),
                })),
            ];
        }

        return base;
    }, [markedSpectralFeatures, astronomyData, referenceSpectra, starKey, markedWavelengths, resolutionElement]);

    // A click on the star's own line adds a marker at the nearest measured sample, or removes the marker
    // already there. A click anywhere else changes nothing.
    const handlePlotClick = useCallback(
        (event: any) => {
            // Plotly reports the one point nearest the click. A reference curve can lie closer than the star's
            // line, so a click may report that curve: it can still remove a marker, but never adds one.
            const points: any[] = Array.isArray(event?.points) ? event.points : [];
            const ownPoint = points.find((candidate) => candidate?.curveNumber === 0 && typeof candidate.x === 'number');
            const anyPoint = ownPoint ?? points.find((candidate) => typeof candidate?.x === 'number');
            if (!anyPoint) return;
            const clickedX: number = anyPoint.x;
            const wavelengths = astronomyData?.wavelength ?? [];
            const flux = astronomyData?.spectrumFlux ?? [];
            const snapped = nearestSampleWavelength(wavelengths, flux, clickedX);
            if (snapped === null) return;
            // The visible range follows the user's zoom; Plotly keeps it on the chart's element.
            const plotElement = rootRef.current?.querySelector('.astronomy-plot') as any;
            const visibleRange: unknown = plotElement?._fullLayout?.xaxis?.range;
            const visibleSpan =
                Array.isArray(visibleRange) && visibleRange.length === 2
                    ? Math.abs(Number(visibleRange[1]) - Number(visibleRange[0]))
                    : 0;
            const removalDistance = markerRemovalDistance(wavelengths, flux, snapped, visibleSpan);
            setMarkedWavelengths((previous) => toggleMarker(previous, snapped, removalDistance, clickedX, ownPoint !== undefined));
        },
        [astronomyData]
    );

    if (loading) return <Skeleton variant="chart" label="Loading the spectrum" />;
    if (error) return <div className="astronomy-viewer-error">{error}</div>;

    const hasData = astronomyData && astronomyData.wavelength?.length > 0 && astronomyData.spectrumFlux?.length > 0;

    return (
        <div className="astronomy-viewer-root astronomy-viewer-root--full-height" ref={rootRef}>
            <BasePlot
                data={plotData}
                className="astronomy-viewer__plot astronomy-plot astronomy-plot-container"
                layout={layout}
                config={{ responsive: true, displayModeBar: false }}
                onClick={handlePlotClick}
            />

            {!hasData && (
                <div className="astronomy-viewer-empty-overlay">
                    {active ? "No spectral data available for this object." : "Select a star to view its spectrum."}
                </div>
            )}

        </div>
    );
};
