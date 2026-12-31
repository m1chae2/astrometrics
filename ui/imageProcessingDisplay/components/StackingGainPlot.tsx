/**
 * @file StackingGainPlot.tsx
 * @description The chart of "Do more frames help?": how clear faint stars are (y) against the number of
 * frames stacked (x), as multiples of today's stack. A dotted line shows what would happen if all noise
 * averaged away, a dashed line is the forecast, and points with error bars are the measured curve. The
 * dotted line is named on the chart, above its right end; the other lines are named in the legend. Two
 * marks, "Now" and "Worth it", each have a thin upright line with its name at the bottom, where no curve
 * runs. "Worth it" is left of "Now" for a stack that is already past it. The chart has no hover labels and
 * cannot be zoomed. All numbers and names come from the backend.
 */
import React, { useMemo } from 'react';
import { BasePlot } from '../../common/components/plotting/BasePlot';
import { buildLayout, type PlotlyTrace } from '../../common/utils/plotTools';
import { readThemeToken, readThemeTokenNumber } from '../../common/utils/themeToken';
import type { StackingGainChart, StackingGainPoint } from '../../common/types/backendTypes';

/** A label near an edge is written on the side of its line away from that edge, so it is not cut off. */
const RIGHT_EDGE_SHARE = 0.8;
const LEFT_EDGE_SHARE = 0.2;

/** The room above the highest point, as a share of it: a little, or enough for the ideal line's name. */
const HEADROOM = 1.06;
const NAMED_HEADROOM = 1.18;

/** The colors of the lines and marks, read from the theme. */
interface Colors {
    ideal: string;
    forecast: string;
    measured: string;
    now: string;
    worthIt: string;
}

/**
 * Reads the chart's colors from the theme.
 * @return The colors.
 */
function readColors(): Colors {
    return {
        ideal: readThemeToken('--plot-reference-line', '#aaaaaa'),
        forecast: readThemeToken('--plot-blue', '#3584e4'),
        measured: readThemeToken('--plot-orange', '#e95420'),
        now: readThemeToken('--plot-font', '#eaeaea'),
        worthIt: readThemeToken('--plot-green', '#26a269'),
    };
}

/**
 * Turns points into the x and y lists of a trace.
 * @param points The points.
 * @return The lists.
 */
function xy(points: readonly StackingGainPoint[]): { x: number[]; y: number[] } {
    return { x: points.map((point) => point.frames), y: points.map((point) => point.signal_to_noise) };
}

/**
 * Builds the chart's lines and marks. A line with no points is left out, with its name in the legend.
 * @param chart What the backend sent.
 * @param colors The theme's colors.
 * @return The traces, in the order they are drawn.
 */
export function buildGainTraces(chart: StackingGainChart, colors: Colors = readColors()): PlotlyTrace[] {
    const traces: PlotlyTrace[] = [];
    const ideal = chart.ideal ?? [];
    const forecast = chart.forecast ?? [];
    const measured = chart.measured ?? [];
    if (ideal.length > 0) {
        traces.push({
            ...xy(ideal), type: 'scatter', mode: 'lines', name: chart.ideal_label, hoverinfo: 'none',
            showlegend: false, line: { color: colors.ideal, width: 1, dash: 'dot' },
        });
    }
    if (forecast.length > 0) {
        traces.push({
            ...xy(forecast), type: 'scatter', mode: 'lines', name: chart.forecast_label, hoverinfo: 'none',
            line: { color: colors.forecast, width: 2, dash: 'dash' },
        });
    }
    if (measured.length > 0) {
        traces.push({
            ...xy(measured), type: 'scatter', mode: 'lines+markers', name: chart.measured_label, hoverinfo: 'none',
            line: { color: colors.measured, width: 2 },
            marker: { color: colors.measured, size: 6 },
            error_y: {
                type: 'data', array: measured.map((point) => point.error ?? 0), visible: true,
                color: colors.measured, thickness: 1, width: 3,
            },
        });
    }
    const marks: [StackingGainPoint | null | undefined, string, string, string][] = [
        [chart.now, chart.now_label, colors.now, 'circle'],
        [chart.worth_it, chart.worth_it_label, colors.worthIt, 'diamond'],
    ];
    for (const [point, name, color, symbol] of marks) {
        if (!point) continue;
        traces.push({
            ...xy([point]), type: 'scatter', mode: 'markers', name, hoverinfo: 'none', showlegend: false,
            marker: { color, size: 9, symbol },
        });
    }
    return traces;
}

/**
 * Builds the chart's axes, the upright lines of the two marks and their names.
 * @param chart What the backend sent.
 * @param colors The theme's colors.
 * @return The layout.
 */
export function buildGainLayout(chart: StackingGainChart, colors: Colors = readColors()): Record<string, any> {
    const fontSize = readThemeTokenNumber('--small-font-size', 11);
    const base = buildLayout({
        xTitle: chart.x_label,
        yTitle: chart.y_label,
        xTitleFont: { size: fontSize },
        yTitleFont: { size: fontSize },
        margin: { l: 8, r: 8, t: 8, b: 8 },
    });
    const highest = Math.max(
        1,
        ...[...(chart.ideal ?? []), ...(chart.forecast ?? [])].map((point) => point.signal_to_noise),
        ...(chart.measured ?? []).map((point) => point.signal_to_noise + (point.error ?? 0)),
    );
    // The two names are written away from each other, so they never meet: the earlier mark's name left of its
    // line and the later one's right of it. `side` is the edge of the name that lies on the line.
    const worth = chart.worth_it;
    const isPassed = Boolean(worth && worth.frames < chart.now.frames);
    let worthSide: 'left' | 'right' = 'left';
    if (worth && isPassed) worthSide = worth.frames < LEFT_EDGE_SHARE * chart.x_max ? 'left' : 'right';
    else if (worth && worth.frames > RIGHT_EDGE_SHARE * chart.x_max) worthSide = 'right';
    const nowSide: 'left' | 'right' = isPassed ? 'left' : 'right';
    const marks = [
        { point: chart.now, text: chart.now_label, color: colors.now, side: nowSide },
        { point: worth, text: chart.worth_it_label, color: colors.worthIt, side: worthSide },
    ].filter((mark) => Boolean(mark.point));
    // The ideal line is the highest at its right end, so its name fits above it there.
    const idealEnd = chart.ideal?.[chart.ideal.length - 1];
    const names = [
        ...(idealEnd ? [{
            x: idealEnd.frames, y: idealEnd.signal_to_noise, xref: 'x', yref: 'y', xanchor: 'right', yanchor: 'bottom',
            text: chart.ideal_label, showarrow: false, font: { size: fontSize, color: colors.ideal },
        }] : []),
        ...marks.map((mark) => ({
            x: mark.point!.frames, y: 0, xref: 'x', yref: 'y', xanchor: mark.side, yanchor: 'bottom',
            xshift: mark.side === 'right' ? -3 : 3, text: mark.text, showarrow: false,
            font: { size: fontSize, color: mark.color },
        })),
    ];
    return {
        ...base,
        font: { ...base.font, size: fontSize },
        xaxis: {
            ...base.xaxis, type: 'linear', range: [0, chart.x_max * 1.02], fixedrange: true, zeroline: false,
            tickfont: { size: fontSize },
        },
        yaxis: {
            ...base.yaxis, range: [0, highest * (idealEnd ? NAMED_HEADROOM : HEADROOM)], fixedrange: true, zeroline: false,
            tickfont: { size: fontSize },
        },
        showlegend: true,
        legend: { orientation: 'h', x: 0, xanchor: 'left', y: 1.02, yanchor: 'bottom', font: { size: fontSize } },
        shapes: marks.map((mark) => ({
            type: 'line', xref: 'x', yref: 'y', x0: mark.point!.frames, x1: mark.point!.frames, y0: 0,
            y1: mark.point!.signal_to_noise, line: { color: mark.color, width: 1, dash: 'dot' },
        })),
        annotations: names,
    };
}

interface StackingGainPlotProps {
    /** What the backend sent. */
    chart: StackingGainChart;
}

/** A picture only: no hover, zoom or tool bar. */
const CONFIG = { displayModeBar: false, responsive: true, staticPlot: true };

/**
 * Draws the chart.
 * @param props See {@link StackingGainPlotProps}.
 * @return The chart.
 */
export const StackingGainPlot: React.FC<StackingGainPlotProps> = ({ chart }) => {
    const data = useMemo(() => buildGainTraces(chart), [chart]);
    const layout = useMemo(() => buildGainLayout(chart), [chart]);
    return (
        <div className="stacking-gain__plot" data-testid="stacking-gain-plot">
            <BasePlot data={data} layout={layout} config={CONFIG} />
        </div>
    );
};
