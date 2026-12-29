/**
 * @fileoverview Photometry viewer component supporting time-series light curve plots
 * and phase-folded orbital light curve rendering in AstronomyManager.
 */

import { readThemeToken } from '../../common/utils/themeToken';
import React, { useState, useMemo } from 'react';
import { BasePlot } from '../../common/components/plotting/BasePlot';
import { PlotlyTrace, buildLayout } from '../../common/utils/plotTools';
import '../styles/astronomyViewer.css';

import { Spectrum } from '../../common/types/backendTypes';
import { formatPeriod, isSignificantVerdict, plottedLightCurve } from '../../common/utils/starDisplayFormat';
import { brightnessByNight, nightSlots } from '../../common/utils/lightCurveNights';
import { Tabs } from '../../common/components/Tabs';

import { Skeleton } from '../../common/components/Skeleton';
/** The width of the night-by-night axis, in its own units; the gap between nights and a letter of a date. */
const AXIS_WIDTH = 1000;
const NIGHT_GAP = 30;
const DATE_CHARACTER_WIDTH = 13;

/**
 * Places the measurements night by night at one time scale, with a small gap between nights.
 * @param photometry The star's photometry.
 * @returns Where each point goes, its value, and the date under each night.
 */
function byNight(photometry: Spectrum['photometry']) {
    const { nights } = brightnessByNight(photometry);
    const slots = nightSlots(nights, AXIS_WIDTH, NIGHT_GAP, DATE_CHARACTER_WIDTH);
    const x: number[] = [];
    const y: number[] = [];
    nights.forEach((night, index) => {
        const { left, width } = slots[index];
        const from = night.points[0].at;
        const span = night.points[night.points.length - 1].at - from;
        for (const point of night.points) {
            x.push(left + (span === 0 ? 0.5 : (point.at - from) / span) * width);
            y.push(point.value);
        }
    });
    const labeled = slots.flatMap(({ label }) => (label ? [label] : []));
    return { x, y, tickvals: labeled.map((label) => label.middle), ticktext: labeled.map((label) => label.text) };
}

interface Props {
    astronomyData: Spectrum | null;
    loading: boolean;
    error?: string | null;
}

/**
 * Calculates phase array from timestamps and best period.
 * @param timestamps Array of UTC timestamp strings or dates.
 * @param periodDays Period in days.
 * @returns Array of phase values between 0.0 and 1.0.
 */
function computePhaseArray(timestamps: string[], periodDays: number): number[] {
    if (!timestamps || timestamps.length === 0 || !periodDays || periodDays <= 0) {
        return [];
    }
    const t0 = new Date(timestamps[0]).getTime();
    const periodMs = periodDays * 86400 * 1000;
    return timestamps.map((ts) => {
        const t = new Date(ts).getTime();
        const diff = t - t0;
        const phase = (diff % periodMs) / periodMs;
        return phase < 0 ? phase + 1.0 : phase;
    });
}

export const PhotometryViewer: React.FC<Props> = ({
    astronomyData,
    loading,
    error,
}) => {
    const [isPhaseFolded, setIsPhaseFolded] = useState<boolean>(false);

    const lc = astronomyData?.photometry;
    const periodogram = lc?.periodogram;
    const transitCandidate = lc?.transit_candidate;
    // A period is only offered for phase folding when the search judged it
    // detected or possible. The strongest peak of a noisy light curve is
    // not a period.
    const periodDays =
        (isSignificantVerdict(periodogram?.verdict) ? periodogram?.best_period_days : 0) ||
        (isSignificantVerdict(transitCandidate?.verdict) ? transitCandidate?.period_days : 0) ||
        0;

    // Which series is plotted (and how its axis is titled) comes from what
    // the star actually has, not from a fixed choice.
    const lightCurveSeries = useMemo(() => plottedLightCurve(lc), [lc]);
    // Values measured from each night's own median cannot be folded onto one another.
    const bestPeriodDays = lightCurveSeries.isNightChange ? 0 : periodDays;
    const nights = useMemo(() => byNight(lc), [lc]);

    const plotData: PlotlyTrace[] = useMemo(() => {
        if (!astronomyData?.photometry) return [];

        const { timestamps: rawX, values: y, axisTitle: yLabel } = lightCurveSeries;

        if (rawX.length === 0) return [];

        if (isPhaseFolded && bestPeriodDays > 0) {
            const phaseX = computePhaseArray(rawX, bestPeriodDays);
            return [
                {
                    x: phaseX as any,
                    y: y,
                    mode: 'markers',
                    type: 'scatter',
                    marker: { color: readThemeToken('--plot-accent', '#2196f3'), size: 6 },
                    name: `${yLabel} (Phase-Folded P=${formatPeriod(bestPeriodDays)})`,
                },
            ];
        }

        return [
            {
                x: nights.x.length > 0 ? nights.x : rawX as any,
                y: nights.x.length > 0 ? nights.y : y,
                mode: 'markers',
                type: 'scatter',
                marker: { color: readThemeToken('--plot-accent', '#2196f3'), size: 6 },
                name: yLabel,
            },
        ];
    }, [astronomyData, isPhaseFolded, bestPeriodDays, lightCurveSeries, nights]);

    const layout = useMemo(() => {
        const hasMagnitudes = lightCurveSeries.isMagnitude;
        const isFolded = isPhaseFolded && bestPeriodDays > 0;
        const xTitle = isFolded ? 'Orbital Phase (0.0 - 1.0)' : 'Night';
        const base = buildLayout({
            xTitle,
            yTitle: lightCurveSeries.axisTitle,
        });
        // No hover readout anywhere on the chart.
        base.hovermode = false;
        if (!isFolded && nights.x.length > 0) {
            // With no grid or zero line, their colors are settings Plotly would report as unused.
            const axis: Record<string, unknown> = { ...base.xaxis };
            delete axis.gridcolor;
            delete axis.zerolinecolor;
            base.xaxis = {
                ...axis, tickmode: 'array', tickvals: nights.tickvals, ticktext: nights.ticktext,
                showgrid: false, zeroline: false,
            } as typeof base.xaxis;
        }

        if (base.yaxis && hasMagnitudes) {
            (base.yaxis as any).autorange = 'reversed';
        }
        return base;
    }, [isPhaseFolded, bestPeriodDays, lightCurveSeries, nights]);

    if (loading) return <Skeleton variant="chart" label="Loading the light curve" />;
    if (error) return <div className="astronomy-viewer-error">{error}</div>;

    const hasData = plotData.length > 0;

    return (
        <div className="astronomy-viewer-root astronomy-viewer-root--full-height">
            <div className="astronomy-viewer__toolbar">
                {bestPeriodDays > 0 && (
                    <Tabs
                        idPrefix="photometry-plot"
                        ariaLabel="Plot type"
                        selectedId={isPhaseFolded ? 'phase' : 'time'}
                        onChange={(plotId) => setIsPhaseFolded(plotId === 'phase')}
                        tabs={[
                            { id: 'time', label: 'Time Series' },
                            { id: 'phase', label: `Phase-Folded (${formatPeriod(bestPeriodDays)})` },
                        ]}
                    />
                )}
            </div>

            <BasePlot
                data={plotData}
                layout={layout}
                config={{ responsive: true, displayModeBar: false }}
                className="astronomy-viewer__plot astronomy-plot astronomy-plot-container"
                data-testid="photometry-plot"
            />
            {!hasData && (
                <div className="astronomy-viewer-empty-overlay">
                    {!astronomyData
                        ? 'Select a star to view its brightness'
                        : 'No brightness measurements for this object.'}
                </div>
            )}
        </div>
    );
};
