/**
 * @fileoverview The Spectrum chart of the Astronomy Manager: the star's brightness at each wavelength, with the
 * spectral lines the library found marked and labeled above the plot, and up to two thin dashed reference
 * spectra (the classifier's best match and the one nearest the catalog type) drawn over it. The chart shows
 * no hover readout.
 */

import { readThemeToken } from '../../common/utils/themeToken';
import React, { useMemo } from 'react';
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

    const plotData: PlotlyTrace[] = useMemo(() => {
        if (!astronomyData) return [];
        const traces: PlotlyTrace[] = [];

        const accent = readThemeToken('--plot-accent', '#2196f3');

        // Add the main extraction's trace.
        if (Array.isArray(astronomyData.wavelength) && astronomyData.wavelength.length > 0) {
            traces.push({
                x: astronomyData.wavelength,
                y: astronomyData.spectrumFlux,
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
                y: curve.flux ?? [],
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
            yTitle: 'Intensity'
        });
        // No hover readout anywhere on the chart.
        base.hovermode = false;

        // The x-axis spans the plotted data (the spectrum and the reference curves) with a small margin,
        // not a fixed range.
        const plottedWavelengths = [
            ...observedWavelengths(astronomyData),
            ...referenceSpectra.flatMap((curve) => curve.wavelengthsAngstrom ?? []),
        ].filter((value: number) => Number.isFinite(value));
        if (plottedWavelengths.length > 1) {
            let lowest = Infinity;
            let highest = -Infinity;
            for (const value of plottedWavelengths) {
                if (value < lowest) lowest = value;
                if (value > highest) highest = value;
            }
            const margin = (highest - lowest) * X_AXIS_MARGIN_FRACTION;
            base.xaxis = { ...base.xaxis, range: [lowest - margin, highest + margin], autorange: false };
        }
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

        return base;
    }, [markedSpectralFeatures, astronomyData, referenceSpectra]);

    if (loading) return <Skeleton variant="chart" label="Loading the spectrum" />;
    if (error) return <div className="astronomy-viewer-error">{error}</div>;

    const hasData = astronomyData && astronomyData.wavelength?.length > 0 && astronomyData.spectrumFlux?.length > 0;

    return (
        <div className="astronomy-viewer-root astronomy-viewer-root--full-height">
            <BasePlot
                data={plotData}
                className="astronomy-viewer__plot astronomy-plot astronomy-plot-container"
                layout={layout}
                config={{ responsive: true, displayModeBar: false }}
            />

            {!hasData && (
                <div className="astronomy-viewer-empty-overlay">
                    {active ? "No spectral data available for this object." : "Select a star to view its spectrum."}
                </div>
            )}

        </div>
    );
};
