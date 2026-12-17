import { readThemeToken } from '../../common/utils/themeToken';
import React, { useRef, useState, useCallback, useMemo, useEffect } from 'react';
import {
    PlotlyTrace,
    findNearestIndex,
    getSelectionTraceName,
    computeTooltipPosition,
    buildLayout,
} from '../../common/utils/plotTools';
import { BasePlot } from '../../common/components/plotting/BasePlot';
import '../styles/astronomyViewer.css';

import { Spectrum } from '../../common/types/backendTypes';
import { StarSpectralFeatureTransfer } from '../../common/types/backendTypes';
import {
    assignLabelRows,
    formatFalseAlarmProbability,
    featureWavelength,
    shortFeatureName,
    significantFeatures,
    unmeasuredFeaturesWithPlace,
} from '../../common/utils/starDisplayFormat';
import { Button } from '../../common/components/Button';

import { Skeleton } from '../../common/components/Skeleton';
interface Props {
    astronomyData: (Spectrum & { wavelength: number[]; spectrumFlux: number[] }) | null;
    loading: boolean;
    error?: string | null;
    active?: boolean;
    showFeatures?: boolean;
    onToggleFeatures?: () => void;
}

interface Selection {
    id: string;
    x: number;
    y: number;
    left: number;
    top: number;
    idx: number;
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

export const SpectrumViewer: React.FC<Props> = ({
    astronomyData,
    loading,
    error,
    active = false,
    showFeatures: controlledShowFeatures,
    onToggleFeatures,
}) => {
    const containerRef = useRef<HTMLDivElement | null>(null);
    const [selections, setSelections] = useState<Selection[]>([]);

    // Clear selections when data changes significantly (signature check)
    const generateSpectrumSignature = (sd: any | null): string => {
        if (!sd || !Array.isArray(sd.wavelength)) return 'null';
        const wl = sd.wavelength;
        const first = wl.length ? wl[0] : NaN;
        const last = wl.length ? wl[wl.length - 1] : NaN;
        return `${wl.length}-${first.toFixed(2)}-${last.toFixed(2)}`;
    };

    const prevSigRef = useRef<string>('null');
    useEffect(() => {
        const sig = generateSpectrumSignature(astronomyData);
        if (sig !== prevSigRef.current) {
            prevSigRef.current = sig;
            setSelections([]);
        }
    }, [astronomyData]);

    const handleChartClick = useCallback((e: any) => {
        if (!e || !e.points || !e.points.length) return;
        const point = e.points[0];
        const evt = e.event;
        const container = containerRef.current;
        const pos = computeTooltipPosition(container, evt?.clientX, evt?.clientY);

        const wl = astronomyData?.wavelength || [];
        const idx = findNearestIndex(wl, point.x);

        const id = `${Date.now().toString(36)}-${Math.round(Math.random() * 1e9).toString(36)}`;

        const newSel = { id, x: point.x, y: point.y, left: pos.left, top: pos.top, idx };
        setSelections((s) => [...s, newSel]);
    }, [astronomyData, selections]);

    const removeSelectionMarker = (id: string) => {
        setSelections((s) => s.filter((x) => x.id !== id));
    };

    const [internalShowFeatures, setInternalShowFeatures] = useState<boolean>(true);
    const showFeatures = controlledShowFeatures !== undefined ? controlledShowFeatures : internalShowFeatures;
    const handleToggleFeatures = onToggleFeatures || (() => setInternalShowFeatures((v) => !v));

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
    // Blue and red lines share one drawing path below; they differ only in color and wording.
    const markedSpectralFeatures = useMemo(
        () => [...probableSpectralFeatures, ...unmeasuredSpectralFeatures],
        [probableSpectralFeatures, unmeasuredSpectralFeatures]
    );

    const plotData: PlotlyTrace[] = useMemo(() => {
        if (!astronomyData) return [];
        const traces: PlotlyTrace[] = [];

        const accent = readThemeToken('--plot-accent', '#2196f3');
        const selectionColor = readThemeToken('--plot-selection', '#ff4444');

        // Add the main extraction's trace.
        if (Array.isArray(astronomyData.wavelength) && astronomyData.wavelength.length > 0) {
            traces.push({
                x: astronomyData.wavelength,
                y: astronomyData.spectrumFlux,
                mode: 'lines',
                line: { color: accent, width: 3 },
                hoverinfo: 'x+y',
                name: 'Main Spectrum'
            });
        }

        // Add selection markers
        selections.forEach(sel => {
            traces.push({
                x: [sel.x],
                y: [sel.y],
                mode: 'markers',
                marker: { color: selectionColor, size: 14, symbol: 'circle' },
                hoverinfo: 'none',
                showlegend: false,
                name: getSelectionTraceName(sel.id)
            });
        });

        return traces;
    }, [astronomyData, selections]);

    const layout = useMemo(() => {
        const base = buildLayout({
            xTitle: 'Wavelength (Å)',
            yTitle: 'Intensity'
        });

        const selectionColor = readThemeToken('--plot-selection', '#ff4444');
        const selectionShapes = selections.map(sel => ({
            type: 'line',
            x0: sel.x,
            y0: 0,
            x1: sel.x,
            y1: 1,
            xref: 'x',
            yref: 'paper',
            line: {
                color: selectionColor,
                width: 1,
                dash: 'dash'
            }
        }));

        const detectedColor = readThemeToken('--slate-blue-light', '#4b8ec8');
        const unmeasuredColor = readThemeToken('--plot-red', '#ff5252');
        const featureColor = (feature: StarSpectralFeatureTransfer) =>
            feature.verdict === 'not_measurable' ? unmeasuredColor : detectedColor;
        // A detected feature is drawn as a solid line, a possible one as a
        // dotted, fainter line, and a not-measurable one (a dip found at a
        // place whose depth cannot be given) as a dotted red line. The line
        // sits where the dip was actually found, which can differ a little
        // from the feature's rest wavelength.
        const featureX = featureWavelength;
        const featureShapes = showFeatures ? markedSpectralFeatures.map((f) => ({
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
                dash: f.verdict === 'detected' ? 'solid' : 'dot'
            }
        })) : [];

        base.shapes = [...selectionShapes, ...featureShapes];

        // Horizontal labels above the plot. Neighbors that would overlap go on higher rows, joined to
        // their line by a thin leader so it stays clear which line each name belongs to.
        const labelTexts = markedSpectralFeatures.map((f) => {
            const name = shortFeatureName(String(f.name));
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
        const rowsUsed = showFeatures && labelRows.length > 0 ? Math.max(...labelRows) + 1 : 0;
        if (rowsUsed > 0) {
            base.margin = {
                ...base.margin,
                t: PLOT_TOP_MARGIN + FEATURE_LABEL_FIRST_ROW_OFFSET + rowsUsed * FEATURE_LABEL_ROW_HEIGHT,
            };
        }

        base.annotations = showFeatures ? markedSpectralFeatures.map((f, index) => {
            const verdictText = {
                detected: 'Detected',
                possible: 'Possible',
                not_measurable: 'Not measurable',
            }[f.verdict as 'detected' | 'possible' | 'not_measurable'];
            const details = [
                verdictText,
                f.depth != null && f.verdict !== 'not_measurable' ? `depth ${(f.depth * 100).toFixed(0)}%` : '',
                f.pValue != null ? `chance of noise doing this: ${formatFalseAlarmProbability(f.pValue)}` : '',
                f.blendedWith ? `shared dip with ${f.blendedWith}: cannot tell which line made it` : '',
            ].filter((part) => part !== '').join(', ');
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
                hovertext: details,
                captureevents: true,
                font: { color: featureColor(f), size: FEATURE_LABEL_FONT_SIZE },
            };
        }) : [];

        return base;
    }, [selections, markedSpectralFeatures, showFeatures, astronomyData]);

    if (loading) return <Skeleton variant="chart" label="Loading the spectrum" />;
    if (error) return <div className="astronomy-viewer-error">{error}</div>;

    const hasData = astronomyData && astronomyData.wavelength?.length > 0 && astronomyData.spectrumFlux?.length > 0;

    // Say so when part of the requested spectrum is not shown (the trail ran
    // off the picture or past the camera's range, or the camera's response is
    // not known there), so a spectrum that stops early is not mistaken for a
    // star that goes dark. The range is taken from the points the plot draws:
    // a wavelength whose brightness is missing is not shown.
    const requestedRange = astronomyData?.spectroscopy?.requestedWavelengthRangeAngstrom;
    const plottedWavelengths = (astronomyData?.wavelength ?? []).filter(
        (value: number, index: number) =>
            Number.isFinite(value) && Number.isFinite(astronomyData?.spectrumFlux?.[index])
    );
    let coverageNote = '';
    if (requestedRange && requestedRange.length === 2 && plottedWavelengths.length > 0) {
        const shownLow = Math.min(...plottedWavelengths);
        const shownHigh = Math.max(...plottedWavelengths);
        if (shownHigh < requestedRange[1] - 50 || shownLow > requestedRange[0] + 50) {
            coverageNote =
                `Shown ${Math.round(shownLow).toLocaleString()}-${Math.round(shownHigh).toLocaleString()} Å of the ` +
                `${Math.round(requestedRange[0]).toLocaleString()}-${Math.round(requestedRange[1]).toLocaleString()} Å requested; ` +
                `the rest ran off the image, past the camera's range, or where the camera's response is not known.`;
        }
    }

    const hasFeatures = testedSpectralFeatures.length > 0;
    const hasInternalFeaturesButton = hasFeatures && !onToggleFeatures;
    const showToolbar = hasInternalFeaturesButton;

    return (
        <div className="astronomy-viewer-root astronomy-viewer-root--full-height" ref={containerRef}>
            {showToolbar && (
                <div className="astronomy-viewer__toolbar">
                    {hasInternalFeaturesButton && (
                        <Button
                            variant="secondary"
                            size="small"
                            active={!showFeatures}
                            aria-pressed={!showFeatures}
                            onClick={handleToggleFeatures}
                        >
                            Hide Feature Lines
                        </Button>
                    )}
                </div>
            )}
            <BasePlot
                data={plotData}
                className="astronomy-viewer__plot astronomy-plot astronomy-plot-container"
                layout={layout}
                config={{ responsive: true, displayModeBar: false }}
                onClick={handleChartClick}
            />

            {coverageNote && <div className="astronomy-viewer__coverage-note">{coverageNote}</div>}

            {!hasData && (
                <div className="astronomy-viewer-empty-overlay">
                    {active ? "No spectral data available for this object." : "Select a star to view its spectrum."}
                </div>
            )}

            {/* Tooltips */}
            {selections.map((sel) => (
                <div
                    key={sel.id}
                    className="astronomy-selection-tooltip"
                    style={{
                        position: 'absolute',
                        left: Math.max(4, sel.left),
                        top: Math.max(4, sel.top),
                    }}
                >
                    <Button
                        variant="ghost"
                        size="square"
                        className="astronomy-tooltip-close"
                        onClick={() => removeSelectionMarker(sel.id)}
                        aria-label="Close"
                    >
                        ×
                    </Button>
                    <div className="astronomy-selection-line">
                        λ: {sel.x.toFixed(0)} Å
                    </div>
                </div>
            ))}
        </div>
    );
};
