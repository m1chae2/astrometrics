/**
 * Description: Guiding Status Display Panels.
 * Implements KStars/Ekos-style autoguiding monitoring including 2D bullseye target plots
 * and real-time interactive multi-trace time-series tracking for error drift, star SNR,
 * rolling RMS, and pulse corrections. The Guiding Trends panel keeps its trace
 * checkboxes and its History slider in the panel header, so the plot gets the whole body.
 * With no samples yet it shows a short message instead of an empty plot.
 * While the guider calibrates, settles or has lost its star, the panel says so, and the plot stays with the
 * last samples, or with empty axes when there are none.
 * While the view shows a past night (chosen at the top of the Observatory Manager), the
 * panel shows that night's guiding summary in place of the live plot and its controls.
 * When Live has no samples (the mount is not guiding), the panel shows the summary of the
 * most recent night that has guiding data, titled with its date, and switches back to the
 * live plot as soon as samples arrive.
 */

import React, { useState, useMemo } from 'react';
import { Checkbox } from '../../common/components/Checkbox';
import { Slider } from '../../common/components/Slider';
import { useQuery } from '@tanstack/react-query';
import { callBackend } from '../../common/services/backendApi';
import { qualityQueryKeys } from '../../common/queries/qualityQueryKeys';
import { StatusChip } from '../../common/components/StatusChip';
import { guidingStateWord } from '../../common/utils/guidingState';
import { GUIDING_SAMPLE_MAX_AGE_SECONDS } from '../../common/hooks/useFreshGuidingHistory';
import { SectionPanel } from '../../common/components/SectionPanel';
import { GuidingSample } from '../../common/types/backendTypes';
import { TimeSeriesPlot } from '../../common/components/plotting/TimeSeriesPlot';
import { readThemeToken } from '../../common/utils/themeToken';
import { ScatterPlot } from '../../common/components/plotting/ScatterPlot';
import { GuidingNightFigures, GuidingNightSummaryView, nightTitle } from './GuidingNightSummaryView';
import { useObservatoryNight } from '../ObservatoryNightContext';
import { useOptionalAstrometrics } from '../../common/context/AstrometricsContext';
// Styles handled by panels.css

export interface GuidingStatusProps {
    history: GuidingSample[];
}

/** A pause at least this long, and several times the usual spacing, is drawn as a gap. */
const GAP_MINIMUM_SECONDS = 20;
/** How many usual sample spacings a pause must last to be drawn as a gap. */
const GAP_SPACINGS = 5;

/**
 * Turns a stored right ascension value into the one the trend plot draws. The stored sign is the
 * guider's (PHD2). Ekos draws it the other way up, with west at the top, and this follows Ekos.
 * @param value The stored value.
 * @return The value to draw.
 */
const shownRa = (value: number): number => (value === 0 ? 0 : -value);

/**
 * Puts an empty sample into each pause, so no line is drawn across the time the guider was not running.
 * @param samples Guiding samples, oldest first.
 * @return The samples, with null where a pause is.
 */
function withGaps(samples: GuidingSample[]): (GuidingSample | null)[] {
    const spacings = samples.slice(1).map((sample, index) => sample.time - samples[index].time).sort((a, b) => a - b);
    const usual = spacings[Math.floor(spacings.length / 2)] ?? 0;
    const limit = Math.max(GAP_MINIMUM_SECONDS, GAP_SPACINGS * usual);
    return samples.flatMap((sample, index) => (
        index > 0 && sample.time - samples[index - 1].time > limit ? [null, sample] : [sample]
    ));
}

/**
 * Gives a trace with nothing on it over the last minute, so the axes are drawn, with a true time, while the
 * guider works and has no sample yet.
 * @return The trace.
 */
function emptyTrace() {
    const now = Date.now() / 1000;
    return [{ name: '', color: 'transparent', values: [null, null] as unknown as number[], timestamps: [now - GUIDING_SAMPLE_MAX_AGE_SECONDS, now] }];
}

/**
 * Picks the top of the SNR axis: the next round number above the largest value, so that a change of a
 * tenth stays a small wiggle.
 * @param samples Guiding samples.
 * @return The range from 0, or undefined with no SNR.
 */
function snrRange(samples: GuidingSample[]): [number, number] | undefined {
    const largest = Math.max(0, ...samples.map((sample) => sample.snr ?? 0));
    if (largest <= 0) return undefined;
    const step = 10 ** Math.floor(Math.log10(largest));
    return [0, (Math.floor(largest / step) + 1) * step];
}

/**
 * The letters at the ends of a guiding plot's axes, as Ekos writes them.
 * @param props The letter for each corner that has one.
 * @return The letters, drawn over the plot.
 */
const AxisMarks: React.FC<{ topLeft: string; bottomLeft: string; topRight?: string; bottomRight: string }> = (marks) => (
    <div className="guiding-marks" aria-hidden="true">
        <span className="guiding-marks__mark guiding-marks__mark--top-left">{marks.topLeft}</span>
        <span className="guiding-marks__mark guiding-marks__mark--top-right">{marks.topRight}</span>
        <span className="guiding-marks__mark guiding-marks__mark--bottom-left">{marks.bottomLeft}</span>
        <span className="guiding-marks__mark guiding-marks__mark--bottom-right">{marks.bottomRight}</span>
    </div>
);

/**
 * GuidingTrendsPlot Component
 *
 * The Guiding Trends panel: the history of guiding corrections (dRA, dDEC), guide star SNR,
 * rolling RMS, and pulse corrections over a dynamically selectable history window.
 * The panel header holds the checkboxes that toggle each trace and the History slider.
 *
 */
export const GuidingTrendsPlot: React.FC<GuidingStatusProps> = ({ history }) => {
    const [showRA, setShowRA] = useState<boolean>(true);
    const [showDEC, setShowDEC] = useState<boolean>(true);
    const [showSNR, setShowSNR] = useState<boolean>(true);
    const [showRMS, setShowRMS] = useState<boolean>(true);
    const [showCorr, setShowCorr] = useState<boolean>(true);
    const [maxSamples, setMaxSamples] = useState<number>(50);
    const { isLive, nightId } = useObservatoryNight();
    // Calibrating, Settling or Lost, else null.
    const stateWord = guidingStateWord(useOptionalAstrometrics()?.telescope?.guiding_state);

    // With no live samples, fall back to the newest night that has guiding data.
    const noLiveSamples = history.length === 0;
    const nightsQuery = useQuery({
        queryKey: qualityQueryKeys.nights(),
        queryFn: () => callBackend('performance:query', {}),
        enabled: isLive && noLiveSamples,
        retry: false,
    });
    const lastGuidedNight = useMemo(() => {
        // The backend lists the nights newest first.
        return (nightsQuery.data ?? []).find((night) => (night.guiding_runs ?? []).length > 0) ?? null;
    }, [nightsQuery.data]);
    const showLastNight = isLive && noLiveSamples && stateWord === null && lastGuidedNight !== null;

    // Limit guiding history to the user-selected window size
    const slicedHistory = useMemo(() => {
        return history.slice(-maxSamples);
    }, [history, maxSamples]);

    // Build the dynamic datasets based on active checkbox filters
    const data = useMemo(() => {
        const datasets: any[] = [];
        const drawn = withGaps(slicedHistory);
        // The empty sample of a gap takes the time of the sample after it.
        const timestamps = drawn.map((s, i) => (s ?? drawn[i + 1])!.time);
        /** Reads one value from each sample, keeping the gaps empty. */
        const line = (read: (s: GuidingSample) => number | null): number[] =>
            drawn.map((s) => (s === null ? null : read(s))) as number[];

        if (showRA) {
            datasets.push({
                name: 'dRA',
                color: '#00ffff',
                values: line(s => shownRa(s.dra)),
                timestamps
            });
        }

        if (showDEC) {
            datasets.push({
                name: 'dDEC',
                color: '#ff3b30',
                values: line(s => s.ddec),
                timestamps
            });
        }

        const hasValidSNR = slicedHistory.some(s => s.snr != null && s.snr > 0 && Math.abs(s.snr - 22.0) > 1e-3);
        if (showSNR && hasValidSNR) {
            datasets.push({
                name: 'SNR',
                color: '#34c759',
                values: line(s => (s.snr != null && Math.abs(s.snr - 22.0) > 1e-3 ? s.snr : null)),
                timestamps,
                yaxis: 'y2'
            });
        }

        if (showRMS) {
            datasets.push({
                name: 'RMS RA',
                color: '#ff9500',
                values: line(s => s.rms_ra ?? (s as any).rms_ra ?? null),
                timestamps
            });
            datasets.push({
                name: 'RMS DEC',
                color: '#af52de',
                values: line(s => s.rms_dec ?? (s as any).rms_dec ?? null),
                timestamps
            });
        }

        if (showCorr) {
            datasets.push({
                name: 'Corr RA (s)',
                color: '#007aff',
                values: line(s => shownRa(s.pulse_ra ?? (s as any).pulse_ra ?? 0) / 1000),
                timestamps
            });
            datasets.push({
                name: 'Corr DEC (s)',
                color: '#5856d6',
                values: line(s => (s.pulse_dec ?? (s as any).pulse_dec ?? 0) / 1000),
                timestamps
            });
        }

        return datasets;
    }, [slicedHistory, showRA, showDEC, showSNR, showRMS, showCorr]);

    // Adaptive yRange to keep small guide trends crisp and visible
    const yRange = useMemo<[number, number]>(() => {
        let maxVal = 0.5;
        for (const s of slicedHistory) {
            if (s.dra != null) maxVal = Math.max(maxVal, Math.abs(s.dra));
            if (s.ddec != null) maxVal = Math.max(maxVal, Math.abs(s.ddec));
            const rRa = s.rms_ra ?? (s as any).rms_ra;
            if (rRa != null) maxVal = Math.max(maxVal, Math.abs(rRa));
            const rDec = s.rms_dec ?? (s as any).rms_dec;
            if (rDec != null) maxVal = Math.max(maxVal, Math.abs(rDec));
        }
        const limit = Math.max(1.5, Math.min(5.0, Math.ceil(maxVal * 1.3 * 2) / 2));
        // A little room past the outer ticks, so the bottom tick label never sits on the first time label.
        const padded = limit * 1.08;
        return [-padded, padded];
    }, [slicedHistory]);

    // The night drawn as a chart in place of the live plot, if any.
    const shownNight = !isLive ? nightId : showLastNight ? lastGuidedNight.night : null;

    const headerControls = (
        <span className="guiding-trends__controls">
            {isLive && stateWord !== null && (
                <StatusChip status={stateWord === 'Lost' ? 'warning' : 'info'} label={stateWord} />
            )}
            {isLive && !showLastNight && (<>
            <Checkbox
                className="guiding-controls__label guiding-controls__label--ra"
                label="dRA"
                checked={showRA}
                onChange={(e) => setShowRA(e.target.checked)}
            />
            <Checkbox
                className="guiding-controls__label guiding-controls__label--dec"
                label="dDEC"
                checked={showDEC}
                onChange={(e) => setShowDEC(e.target.checked)}
            />
            <Checkbox
                className="guiding-controls__label guiding-controls__label--snr"
                label="SNR"
                checked={showSNR}
                onChange={(e) => setShowSNR(e.target.checked)}
            />
            <Checkbox
                className="guiding-controls__label guiding-controls__label--rms"
                label="RMS"
                checked={showRMS}
                onChange={(e) => setShowRMS(e.target.checked)}
            />
            <Checkbox
                className="guiding-controls__label guiding-controls__label--corr"
                label="Pulses"
                checked={showCorr}
                onChange={(e) => setShowCorr(e.target.checked)}
            />
            <label className="guiding-controls__slider-container guiding-trends__history">
                <span>History:</span>
                <Slider
                    className="guiding-controls__slider"
                    min="10"
                    max="100"
                    step="5"
                    value={maxSamples}
                    onChange={(e) => setMaxSamples(parseInt(e.target.value))}
                />
                <span className="guiding-controls__slider-val">{maxSamples} pts</span>
            </label>
            </>)}
        </span>
    );

    return (
        <SectionPanel
            title={shownNight === null ? 'Guiding Trends' : nightTitle(shownNight)}
            className="observatory-guiding-trends"
            headerContent={shownNight === null ? headerControls : (
                <>
                    {headerControls}
                    <GuidingNightFigures nightId={shownNight} />
                </>
            )}
        >
            {shownNight !== null ? (
                <GuidingNightSummaryView nightId={shownNight} />
            ) : (
            <div id="guiding-trends-plot" className="guiding-status__plot guiding-status__plot--trends">
                {slicedHistory.length === 0 && stateWord === null ? (
                    <div className="guiding-trends__empty">
                        No guiding data yet. The trends appear once guiding starts.
                    </div>
                ) : (
                    <div className="guiding-trends__plot-fill">
                        <TimeSeriesPlot
                            data={slicedHistory.length === 0 ? emptyTrace() : data}
                            yLabel="arcsec / seconds"
                            yRange={yRange}
                            y2Range={snrRange(slicedHistory)}
                            localTime
                            showSeconds
                        />
                        <AxisMarks topLeft="N" bottomLeft="S" topRight="W" bottomRight="E" />
                    </div>
                )}
            </div>
            )}
        </SectionPanel>
    );
};

/** The least the target's axes reach, in arcseconds. */
const TARGET_HALF_WIDTH_ARCSEC = 5;
/** Each ring as a share of the limit, with the theme color it takes. */
const LIMIT_RINGS = [
    { factor: 1, token: '--plot-green' },
    { factor: 1.5, token: '--status-yellow' },
    { factor: 2, token: '--plot-red' },
] as const;

/**
 * GuidingTargetPlot Component
 *
 * Visualizes the scatter of guiding corrections as a 2D bullseye plot. The rings are the backend's guiding
 * limit (green), 1.5 times it (yellow) and twice it (red), and plain when no limit is known. The axes reach
 * at least 5 arcseconds, and further when the outer ring or a reading needs it.
 */
export const GuidingTargetPlot: React.FC<GuidingStatusProps & { limitArcsec?: number | null }> = ({ history, limitArcsec }) => {
    // Map history to ScatterPlot data format
    const data = [{
        x: history.map(s => s.dra),
        y: history.map(s => s.ddec),
        name: 'Guide Error',
        color: '#ffffff'
    }];
    const rings = limitArcsec
        ? LIMIT_RINGS.map(({ factor, token }) => ({ radius: factor * limitArcsec, color: readThemeToken(token, 'currentColor') }))
        : [1, 2, 3].map((radius) => ({ radius, color: readThemeToken('--plot-grid', 'currentColor') }));
    const reach = Math.ceil(Math.max(
        TARGET_HALF_WIDTH_ARCSEC,
        limitArcsec ? 2 * limitArcsec : 0,
        ...history.flatMap(s => [Math.abs(s.dra), Math.abs(s.ddec)])
    ));

    return (
        <div id="guiding-target-plot" className="guiding-status__plot">
            <ScatterPlot
                data={data}
                xLabel="dRA"
                yLabel="dDEC"
                xRange={[reach, -reach]}
                yRange={[-reach, reach]}
                rings={rings}
            />
            <AxisMarks topLeft="N" bottomLeft="S E" bottomRight="W" />
        </div>
    );
};
