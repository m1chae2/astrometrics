import { readThemeToken } from '../../utils/themeToken';
import React, { useEffect, useRef } from 'react';
import { loadPlotly, PlotlyStatic, PlotlyTrace } from '../../utils/plotTools';
import '../../styles/plotting.css';

interface PointData {
    x: number[];
    y: number[];
    name?: string;
    color?: string;
}

/** A circle about the origin. */
export interface PlotRing {
    /** The radius, in the units of the axes. */
    radius: number;
    /** A CSS color. */
    color: string;
}

interface Props {
    data: PointData[];
    xLabel?: string;
    yLabel?: string;
    xRange?: [number, number];
    yRange?: [number, number];
    /** Circles about the origin, such as the rings of a target. */
    rings?: PlotRing[];
}

/**
 * ScatterPlot component.
 *
 * A reusable wrapper around Plotly for rendering 2D scatter plots (XY data).
 * Supports optional rings about the origin for target visualization.
 * The plot fills its container and redraws when the container changes size.
 */
export const ScatterPlot: React.FC<Props> = ({
    data,
    xLabel = 'X',
    yLabel = 'Y',
    xRange,
    yRange,
    rings
}) => {
    const plotRef = useRef<HTMLDivElement>(null);
    const plotlyRef = useRef<PlotlyStatic | null>(null);

    useEffect(() => {
        const init = async () => {
            const P = await loadPlotly();
            plotlyRef.current = P;
            render();
        };

        const render = () => {
            const P = plotlyRef.current;
            if (!P || !plotRef.current) return;

            const traces: PlotlyTrace[] = data.map(series => ({
                x: series.x,
                y: series.y,
                type: 'scatter',
                mode: 'markers',
                marker: { symbol: 'x', color: series.color || '#fff', size: 6 },
                name: series.name
            }));

            const layout: any = {
                paper_bgcolor: 'rgba(0,0,0,0)',
                plot_bgcolor: 'rgba(0,0,0,0)',
                font: { color: readThemeToken('--plot-font', '#fff'), size: 10 },
                margin: { l: 25, r: 25, b: 25, t: 10 },
                showlegend: false,
                hovermode: false,
                autosize: true,
                xaxis: {
                    gridcolor: '#444',
                    zerolinecolor: '#888',
                    title: { text: xLabel, font: { size: 9 } },
                    fixedrange: true,
                    // Keep the given range and shrink the plot area instead, so the axes stay square.
                    constrain: 'domain'
                },
                yaxis: {
                    gridcolor: '#444',
                    zerolinecolor: '#888',
                    title: { text: yLabel, font: { size: 9 } },
                    scaleanchor: 'x',
                    fixedrange: true,
                    constrain: 'domain'
                },
            };

            if (xRange) layout.xaxis.range = xRange;
            if (yRange) layout.yaxis.range = yRange;

            if (rings) {
                layout.shapes = rings.map(({ radius, color }) => ({
                    type: 'circle', x0: -radius, y0: -radius, x1: radius, y1: radius, line: { color, width: 1 }
                }));
            }

            P.newPlot(plotRef.current, traces, layout, { displayModeBar: false });
        };

        if (!plotlyRef.current) {
            init();
        } else {
            render();
        }
    }, [data, xRange, yRange, rings, xLabel, yLabel]);

    // Redraw to the container's size whenever it changes, including when a hidden tab
    // holding the plot is first shown (Plotly falls back to 450px when drawn hidden).
    useEffect(() => {
        const element = plotRef.current;
        if (!element || typeof ResizeObserver === 'undefined') return;
        const observer = new ResizeObserver(() => {
            const P = plotlyRef.current;
            if (P && element.clientWidth > 0 && element.clientHeight > 0) {
                P.Plots?.resize(element);
            }
        });
        observer.observe(element);
        return () => observer.disconnect();
    }, []);

    return <div className="scatter-plot-container" ref={plotRef} />;
};
