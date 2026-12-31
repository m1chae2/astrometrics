/**
 * @file StackingGainPlot.tsx
 * @description The chart of "Signal and exposure": how clear faint stars are (y) against the number of
 * frames stacked (x). One dashed curve is drawn, with no legend. When the target has a limit, the y axis is
 * the share of the most it can reach, and a level line marks that. Two marks, "Now" and "Target", each have
 * a thin upright line with its name at the bottom, where no curve runs. "Target" is left of "Now" for a
 * stack that is already past it. The chart has no hover labels and cannot be zoomed. All numbers and names
 * come from the backend.
 */
import React, { useMemo } from 'react';
import { BasePlot } from '../../common/components/plotting/BasePlot';
import { buildLayout, type PlotlyTrace } from '../../common/utils/plotTools';
import { readThemeToken, readThemeTokenNumber } from '../../common/utils/themeToken';
import type { StackingGainChart, StackingGainPoint } from '../../common/types/backendTypes';

/** A mark's name near an edge is written on the side of its line away from that edge, so it is not cut off. */
const RIGHT_EDGE_SHARE = 0.8;
const LEFT_EDGE_SHARE = 0.2;

/** The top of the y axis above the level line, as a share of it: room for that line's name. */
const LIMIT_HEADROOM = 1.14;
/** The numbers of the y axis under a level line, as shares of it. No 0, which would touch the x axis's 0. */
const LIMIT_TICK_SHARES = [0.2, 0.4, 0.6, 0.8, 1];
/** The room above the highest point of a chart with no level line. */
const HEADROOM = 1.06;

/** The colors of the curve, the lines and the marks, read from the theme. */
interface Colors {
    limit: string;
    curve: string;
    now: string;
    target: string;
}

/**
 * Reads the chart's colors from the theme.
 * @return The colors.
 */
function readColors(): Colors {
    return {
        limit: readThemeToken('--plot-reference-line', '#aaaaaa'),
        curve: readThemeToken('--plot-blue', '#3584e4'),
        now: readThemeToken('--plot-font', '#eaeaea'),
        target: readThemeToken('--plot-green', '#26a269'),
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
 * Builds the curve and the two marks.
 * @param chart What the backend sent.
 * @param colors The theme's colors.
 * @return The traces, in the order they are drawn.
 */
export function buildGainTraces(chart: StackingGainChart, colors: Colors = readColors()): PlotlyTrace[] {
    const traces: PlotlyTrace[] = [{
        ...xy(chart.forecast ?? []), type: 'scatter', mode: 'lines', hoverinfo: 'none',
        line: { color: colors.curve, width: 2, dash: 'dash' },
    }];
    const marks: [StackingGainPoint | null | undefined, string, string, string][] = [
        [chart.now, chart.now_label, colors.now, 'circle'],
        [chart.exposure_target, chart.exposure_target_label, colors.target, 'diamond'],
    ];
    for (const [point, name, color, symbol] of marks) {
        if (!point) continue;
        traces.push({
            ...xy([point]), type: 'scatter', mode: 'markers', name, hoverinfo: 'none',
            marker: { color, size: 9, symbol },
        });
    }
    return traces;
}

/**
 * Finds where words on the curve go: under it, from the middle of the wider of the two stretches right of
 * today's mark that no upright line crosses. The curve rises to the right, so words that start on it stay
 * below it.
 * @param chart What the backend sent.
 * @return The point the words start at, or `null` with no curve there.
 */
function curveNamePlace(chart: StackingGainChart): StackingGainPoint | null {
    const now = chart.now.frames;
    const target = chart.exposure_target?.frames ?? now;
    const last = Math.max(now, target);
    const between: [number, number] = [now, last];
    const beyond: [number, number] = [last, chart.x_max];
    const [start, end] = between[1] - between[0] > beyond[1] - beyond[0] ? between : beyond;
    const from = (start + end) / 2;
    const under = (chart.forecast ?? []).filter((point) => point.frames <= from);
    return under[under.length - 1] ?? null;
}

/**
 * Builds the chart's axes, its level line, the upright lines of the two marks and the names on the chart.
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
    // The two marks' names are written away from each other, so they never meet: the earlier mark's name left
    // of its line and the later one's right of it, unless an edge is in the way. `side` is the end of the name
    // that lies on the line.
    const target = chart.exposure_target;
    const isPassed = Boolean(target && target.frames < chart.now.frames);
    let nowSide: 'left' | 'right' = 'right';
    if (isPassed || chart.now.frames < LEFT_EDGE_SHARE * chart.x_max) nowSide = 'left';
    let targetSide: 'left' | 'right' = 'left';
    if (target && isPassed) targetSide = target.frames < LEFT_EDGE_SHARE * chart.x_max ? 'left' : 'right';
    else if (target && target.frames > RIGHT_EDGE_SHARE * chart.x_max) targetSide = 'right';
    const marks = [
        { point: chart.now, text: chart.now_label, color: colors.now, side: nowSide },
        { point: target, text: chart.exposure_target_label, color: colors.target, side: targetSide },
    ].filter((mark) => Boolean(mark.point));
    const limit = chart.most_possible ?? null;
    const highest = Math.max(1, ...(chart.forecast ?? []).map((point) => point.signal_to_noise));
    const shapes = [
        ...(limit === null ? [] : [{
            type: 'line', xref: 'paper', yref: 'y', x0: 0, x1: 1, y0: limit, y1: limit,
            line: { color: colors.limit, width: 1 },
        }]),
        ...marks.map((mark) => ({
            type: 'line', xref: 'x', yref: 'y', x0: mark.point!.frames, x1: mark.point!.frames, y0: 0,
            y1: mark.point!.signal_to_noise, line: { color: mark.color, width: 1, dash: 'dot' },
        })),
    ];
    const curvePlace = chart.curve_label ? curveNamePlace(chart) : null;
    const names = [
        // The level line's name is at its left end, where the curve is still low.
        ...(limit === null ? [] : [{
            x: 0, y: limit, xref: 'paper', yref: 'y', xanchor: 'left', yanchor: 'bottom',
            text: chart.most_possible_label ?? '', showarrow: false, font: { size: fontSize, color: colors.limit },
        }]),
        ...(curvePlace ? [{
            x: curvePlace.frames, y: curvePlace.signal_to_noise, xref: 'x', yref: 'y', xanchor: 'left',
            yanchor: 'top', yshift: -2, text: chart.curve_label, showarrow: false,
            font: { size: fontSize, color: colors.curve },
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
            ...base.yaxis, range: [0, limit === null ? highest * HEADROOM : limit * LIMIT_HEADROOM],
            fixedrange: true, zeroline: false, tickfont: { size: fontSize }, ticksuffix: chart.y_suffix,
            ...(limit === null ? {} : { tickmode: 'array', tickvals: LIMIT_TICK_SHARES.map((part) => part * limit) }),
        },
        showlegend: false,
        shapes,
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
