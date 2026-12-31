/**
 * @module AlignmentPointCard
 * @fileoverview Alignment content for a session point: a section for the object card, or a card of its own.
 *
 * Displays:
 * 1. Session summary (time tracked, tracking error, tracking readings, initial slew error, drift)
 * 2. 2D Polar Bulls-Eye Target showing frame dispersion and star eccentricity ellipse
 * 3. Time-Series Tracking Chart showing dRA/dDec curves and linear polar drift rates
 * 4. Rigorous mathematical metrics table
 */

import React, { useMemo } from 'react';
import { PlanetariumSource, ObserverLocation } from '../../common/types/planetariumTypes';
import { safeParse, formatRA, formatDec } from '../utils/coordinateUtils';
import { formatDuration } from '../utils/durationFormat';
import { computeChartMaxBound, computeRingStep } from '../utils/chartScale';
import { Button } from '../../common/components/Button';
import { AlignmentAttempt } from '../../common/types/backendTypes';
import type { PlacedAlignment } from '../../common/types/planetariumTypes';

interface SectionProps {
  /** The session's alignment point. */
  session: PlacedAlignment;
  /** The first solve of the session, for the single-frame rows and the timestamp. */
  attempt?: AlignmentAttempt;
  /** Right ascension of the point in degrees. */
  ra: number | string;
  /** Declination of the point in degrees. */
  dec: number | string;
  /** Altitude in degrees. */
  altitude?: number;
  /** Azimuth in degrees; decides the meridian side. */
  azimuth?: number;
  /** Show the coordinate and altitude rows. Off when the object's own rows above already show them. */
  showPosition: boolean;
  /** Show the "Alignment" heading with its badge (used when the section sits below the object info). */
  heading: boolean;
}

interface Props {
  /** The selected alignment source object. */
  source: PlanetariumSource;
  /** Observer geographic position for contextual calculations. */
  observerLocation: ObserverLocation | null;
  /** Callback to close the card and deselect. */
  onClose: () => void;
}

/** Error-magnitude threshold classes matching planetarium-info-card__badge semantics. */
function errorClassFor(totalError: number): string {
  return totalError <= 30 ? 'planetarium-alignment-chart__value--good'
    : totalError <= 90 ? 'planetarium-alignment-chart__value--warn'
    : 'planetarium-alignment-chart__value--bad';
}

/**
 * The alignment content of a session point: dispersion target, drift chart and rows.
 *
 * Shown on its own in AlignmentPointCard, or below the object's info in PlanetariumInfoCard
 * when the picked object is the session's target.
 *
 * @param {SectionProps} props Component props.
 * @returns {React.ReactElement} The section.
 */
export const AlignmentSection: React.FC<SectionProps> = ({
  session,
  attempt,
  ra,
  dec,
  altitude,
  azimuth,
  showPosition,
  heading,
}) => {
  const isMultiFrame = session.frame_count > 1;

  // Problems of the tracking. A drift of zero means that none showed.
  const driftRows = ([
    ['RA', session.drift_ra_arcsec_per_min],
    ['DEC', session.drift_dec_arcsec_per_min],
  ] as const).filter(([, rate]) => Math.abs(rate) > 0.001);
  const failedSolves = session.attempts?.filter((solve) => solve.status === 'failed').length ?? 0;

  const dRa = attempt?.delta_ra_arcsec ?? 0;
  const dDec = attempt?.delta_dec_arcsec ?? 0;
  const totalError = isMultiFrame
    ? session.rms_total_arcsec
    : (attempt?.pointing_error_arcsec ?? Math.hypot(dRa, dDec));

  const raNum = safeParse(ra);
  const decNum = safeParse(dec);
  const altNum = altitude ?? 0;
  const azNum = azimuth ?? 0;

  // Meridian orientation: Azimuth > 180° is West of Meridian; <= 180° is East
  const isWest = azNum > 180.0 && azNum < 360.0;

  const statusBadge =
    totalError > 120.0
      ? 'planetarium-info-card__badge planetarium-info-card__badge--red'
      : totalError > 30.0
      ? 'planetarium-info-card__badge planetarium-info-card__badge--yellow'
      : 'planetarium-info-card__badge planetarium-info-card__badge--green';

  // --- 2D Polar Bulls-Eye Computations ---
  // Dynamically auto-scale to actual jitter amplitude (e.g. 0.06" or 1.5")
  const polarData = useMemo(() => {
    const pts = session.time_series ?? [];
    if (pts.length === 0) return null;

    // For multi-frame tracking sessions, calculate the mean pointing offset
    // so we can display residual tracking jitter/dispersion around (0, 0)
    let meanRa = 0;
    let meanDec = 0;
    if (pts.length > 1) {
      pts.forEach((p) => {
        meanRa += p.delta_ra_arcsec;
        meanDec += p.delta_dec_arcsec;
      });
      meanRa /= pts.length;
      meanDec /= pts.length;
    }

    let peakError = 0.01;
    pts.forEach((p) => {
      const relRa = pts.length > 1 ? p.delta_ra_arcsec - meanRa : p.delta_ra_arcsec;
      const relDec = pts.length > 1 ? p.delta_dec_arcsec - meanDec : p.delta_dec_arcsec;
      peakError = Math.max(peakError, Math.abs(relRa), Math.abs(relDec));
    });

    // Provide 25% padding above peak error, with minimum scale of 0.04"
    const maxRadius = computeChartMaxBound(peakError);

    // SVG coordinate mapping: center is (80, 80)
    const size = 160;
    const center = size / 2;
    const scale = (center - 14) / maxRadius; // pixels per arcsec

    // Generate 2 or 3 clean concentric rings regardless of maxRadius magnitude
    const ringStep = computeRingStep(maxRadius);

    const rings: number[] = [];
    for (let r = ringStep; r <= maxRadius * 0.95; r += ringStep) {
      rings.push(Number(r.toFixed(3)));
    }

    // Calculate 1-sigma ellipse dimensions (rmsRa, rmsDec)
    const ellipseRx = Math.max(4, session.rms_ra_arcsec * scale);
    const ellipseRy = Math.max(4, session.rms_dec_arcsec * scale);

    const projectedPoints = pts.map((p, idx) => {
      const relRa = pts.length > 1 ? p.delta_ra_arcsec - meanRa : p.delta_ra_arcsec;
      const relDec = pts.length > 1 ? p.delta_dec_arcsec - meanDec : p.delta_dec_arcsec;
      const x = center + relRa * scale;
      const y = center - relDec * scale; // Inverted Y for Dec
      const alpha = 0.4 + 0.6 * (idx / Math.max(1, pts.length - 1));
      return { x, y, alpha, dRa: relRa, dDec: relDec };
    });

    return { size, center, scale, maxRadius, rings, ellipseRx, ellipseRy, projectedPoints, meanRa, meanDec };
  }, [session]);

  // --- Time-Series Tracking Chart Computations ---
  const timeData = useMemo(() => {
    const pts = session.time_series ?? [];
    if (pts.length < 2) return null;

    const width = 280;
    const height = 90;
    const padX = 36;
    const padY = 12;

    const maxT = Math.max(1, session.elapsed_s);

    let meanRa = 0;
    let meanDec = 0;
    pts.forEach((p) => {
      meanRa += p.delta_ra_arcsec;
      meanDec += p.delta_dec_arcsec;
    });
    meanRa /= pts.length;
    meanDec /= pts.length;

    let peakVal = 0.01;
    pts.forEach((p) => {
      const relRa = p.delta_ra_arcsec - meanRa;
      const relDec = p.delta_dec_arcsec - meanDec;
      peakVal = Math.max(peakVal, Math.abs(relRa), Math.abs(relDec));
    });

    const maxVal = computeChartMaxBound(peakVal);

    const toX = (sec: number) => padX + (sec / maxT) * (width - padX - 8);
    const toY = (val: number) => height / 2 - (val / maxVal) * (height / 2 - padY);

    // Construct SVG paths using relative jitter centered at 0
    const raPath = pts.reduce((acc, p, i) => `${acc} ${i === 0 ? 'M' : 'L'} ${toX(p.elapsed_s).toFixed(1)} ${toY(p.delta_ra_arcsec - meanRa).toFixed(1)}`, '');
    const decPath = pts.reduce((acc, p, i) => `${acc} ${i === 0 ? 'M' : 'L'} ${toX(p.elapsed_s).toFixed(1)} ${toY(p.delta_dec_arcsec - meanDec).toFixed(1)}`, '');

    return {
      width,
      height,
      padX,
      maxVal,
      raPath,
      decPath,
      zeroY: height / 2,
    };
  }, [session]);

  return (
    <>
      {heading && (
        <div className="planetarium-info-card__section-heading">
          <span>Alignment</span>
          <span className={statusBadge}>{totalError <= 30 ? 'ALIGNED' : 'TRACKING'}</span>
        </div>
      )}

      {/* 2D Polar Target Graphics */}
      {polarData && isMultiFrame && (
        <div className="planetarium-alignment-chart">
          <div className="planetarium-alignment-chart__header">
            <span className="planetarium-alignment-chart__label">2D Dispersion Target</span>
            <span>Scale: &plusmn;{polarData.maxRadius}&Prime;</span>
          </div>

          <svg width={polarData.size} height={polarData.size} className="planetarium-alignment-chart__svg">
            {/* Concentric Calibration Rings */}
            {polarData.rings.map((r) => (
              <g key={r}>
                <circle
                  cx={polarData.center}
                  cy={polarData.center}
                  r={r * polarData.scale}
                  className="planetarium-alignment-chart__ring"
                />
                <text
                  x={polarData.center + r * polarData.scale + 2}
                  y={polarData.center - 3}
                  className="planetarium-alignment-chart__ring-label"
                >
                  {r}&Prime;
                </text>
              </g>
            ))}

            {/* Crosshair Axes */}
            <line x1={0} y1={polarData.center} x2={polarData.size} y2={polarData.center} className="planetarium-alignment-chart__axis" />
            <line x1={polarData.center} y1={0} x2={polarData.center} y2={polarData.size} className="planetarium-alignment-chart__axis" />

            {/* 1-Sigma Dispersion Ellipse */}
            <ellipse
              cx={polarData.center}
              cy={polarData.center}
              rx={polarData.ellipseRx}
              ry={polarData.ellipseRy}
              className="planetarium-alignment-chart__ellipse"
            />

            {/* Scatter Points */}
            {polarData.projectedPoints.map((pt, i) => (
              <circle
                key={i}
                cx={pt.x}
                cy={pt.y}
                r={3.5}
                className="planetarium-alignment-chart__point"
                opacity={pt.alpha}
              />
            ))}
          </svg>

          <div className="planetarium-alignment-chart__legend">
            <span className="planetarium-alignment-chart__legend-item planetarium-alignment-chart__legend-item--ellipse">&bull; 1&sigma; Error Ellipse (holds about 39% of the points)</span>
            <span className="planetarium-alignment-chart__legend-item planetarium-alignment-chart__legend-item--point">&bull; Tracking reading</span>
          </div>
        </div>
      )}

      {/* Time-Series Tracking Chart */}
      {timeData && isMultiFrame && (
        <div className="planetarium-alignment-chart planetarium-alignment-chart--time">
          <div className="planetarium-alignment-chart__header">
            <span className="planetarium-alignment-chart__label">Tracking Drift vs Time</span>
            <span className="planetarium-alignment-chart__legend-item--ra">&Delta;RA (cyan)</span>
            <span className="planetarium-alignment-chart__legend-item--dec">&Delta;DEC (red)</span>
          </div>

          <svg width={timeData.width} height={timeData.height} className="planetarium-alignment-chart__svg">
            {/* Zero Axis */}
            <line x1={timeData.padX} y1={timeData.zeroY} x2={timeData.width} y2={timeData.zeroY} className="planetarium-alignment-chart__zero-axis" />
            <text x={4} y={timeData.zeroY + 3} className="planetarium-alignment-chart__ring-label">0&Prime;</text>
            <text x={4} y={12} className="planetarium-alignment-chart__axis-label">+{timeData.maxVal}&Prime;</text>
            <text x={4} y={timeData.height - 4} className="planetarium-alignment-chart__axis-label">-{timeData.maxVal}&Prime;</text>

            {/* Traces */}
            <path d={timeData.raPath} className="planetarium-alignment-chart__trace planetarium-alignment-chart__trace--ra" />
            <path d={timeData.decPath} className="planetarium-alignment-chart__trace planetarium-alignment-chart__trace--dec" />
          </svg>
        </div>
      )}

      {/* Structured Content Table */}
      <div className="planetarium-info-card__content planetarium-info-card__content--tight">
        <table className="planetarium-info-card__table">
          <tbody>
            {isMultiFrame ? (
              <>
                <tr>
                  <td>Time tracked</td>
                  <td>{formatDuration(session.elapsed_s)}</td>
                </tr>
                <tr>
                  <td>Tracking error (RMS)</td>
                  <td className={errorClassFor(totalError)}>
                    {session.rms_total_arcsec.toFixed(2)}&Prime;
                  </td>
                </tr>
                <tr>
                  <td>&Delta;RA / &Delta;DEC RMS</td>
                  <td>
                    {session.rms_ra_arcsec.toFixed(2)}&Prime; / {session.rms_dec_arcsec.toFixed(2)}&Prime;
                  </td>
                </tr>
                <tr>
                  <td>Initial Slew Error</td>
                  <td className="planetarium-alignment-chart__value--warn">
                    {session.initial_error_arcsec >= 60
                      ? `${(session.initial_error_arcsec / 60).toFixed(1)}'`
                      : `${session.initial_error_arcsec.toFixed(1)}"`}
                  </td>
                </tr>
                <tr>
                  <td>Tracking readings</td>
                  <td>{session.frame_count}</td>
                </tr>
                {driftRows.map(([axis, rate]) => (
                  <tr key={axis}>
                    <td>{axis} drift</td>
                    <td>{rate > 0 ? `+${rate.toFixed(2)}` : rate.toFixed(2)}&Prime;/min</td>
                  </tr>
                ))}
              </>
            ) : (
              <>
                <tr>
                  <td>Pointing Error</td>
                  <td className={errorClassFor(totalError)}>
                    {totalError.toFixed(1)}&Prime;
                  </td>
                </tr>
                <tr>
                  <td>&Delta;RA / &Delta;DEC Offset</td>
                  <td>
                    {dRa >= 0 ? `+${dRa.toFixed(1)}"` : `${dRa.toFixed(1)}"`} / {dDec >= 0 ? `+${dDec.toFixed(1)}"` : `${dDec.toFixed(1)}"`}
                  </td>
                </tr>
              </>
            )}
            {failedSolves > 0 && (
              <tr>
                <td>Failed plate solves</td>
                <td className="planetarium-alignment-chart__value--bad">{failedSolves}</td>
              </tr>
            )}
            {showPosition && (
              <>
                <tr>
                  <td>Target Coordinates</td>
                  <td>{formatRA(raNum)} / {formatDec(decNum)}</td>
                </tr>
                <tr>
                  <td>Altitude / Azimuth</td>
                  <td>{altNum.toFixed(1)}&deg; / {azNum.toFixed(1)}&deg;</td>
                </tr>
              </>
            )}
            <tr>
              <td>Meridian Side</td>
              <td>
                <span className={isWest ? 'planetarium-info-card__badge planetarium-info-card__badge--yellow' : 'planetarium-info-card__badge planetarium-info-card__badge--green'}>
                  {isWest ? 'West of Meridian' : 'East of Meridian'}
                </span>
              </td>
            </tr>
            {attempt?.timestamp && (
              <tr>
                <td>Solve Timestamp</td>
                <td>
                  {new Date(attempt.timestamp * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })}
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </>
  );
};

/**
 * Floating card for a session alignment point with no matching picked object.
 *
 * It sits in the same column as the object card (`.planetarium-side-stack`), not on its own.
 *
 * @param {Props} props Component props.
 * @returns {React.ReactElement | null} The card, or null when the point has no session.
 */
export const AlignmentPointCard: React.FC<Props> = ({ source, onClose }) => {
  const session = source.alignmentSession;
  if (!session) return null;
  const attempt = source.alignmentAttempt;
  const isMultiFrame = session.frame_count > 1;
  const totalError = isMultiFrame
    ? session.rms_total_arcsec
    : (attempt?.pointing_error_arcsec ?? Math.hypot(attempt?.delta_ra_arcsec ?? 0, attempt?.delta_dec_arcsec ?? 0));
  const statusBadge =
    totalError > 120.0
      ? 'planetarium-info-card__badge planetarium-info-card__badge--red'
      : totalError > 30.0
      ? 'planetarium-info-card__badge planetarium-info-card__badge--yellow'
      : 'planetarium-info-card__badge planetarium-info-card__badge--green';
  const titleText = source.name.replace(/^Sync:\s*/, '');

  return (
    <div
      className="planetarium-info-card planetarium-info-card--alignment"
      role="dialog"
      aria-label={`Alignment sync info for ${titleText}`}
    >
      <div className="planetarium-info-card__header">
        <div className="planetarium-info-card__avatar-container">
          <div className="planetarium-info-card__avatar planetarium-info-card__avatar--alignment">
            <div className="planetarium-info-card__star-dot planetarium-info-card__star-dot--alignment" />
          </div>
          <div className="planetarium-info-card__title-group">
            <h3 className="planetarium-info-card__title planetarium-info-card__title--compact">{titleText}</h3>
            <div className="planetarium-info-card__subtitle">
              <span>{isMultiFrame ? `${session.frame_count} tracking readings` : 'Plate Solve Sync'}</span>
              <span className="planetarium-info-card__divider">&bull;</span>
              <span className={statusBadge}>{totalError <= 30 ? 'ALIGNED' : 'TRACKING'}</span>
            </div>
          </div>
        </div>
        <Button
          variant="ghost"
          size="square"
          className="planetarium-info-card__close"
          onClick={onClose}
          aria-label="Close panel"
        >
          &times;
        </Button>
      </div>
      <AlignmentSection
        session={session}
        attempt={attempt}
        ra={source.ra}
        dec={source.dec}
        altitude={source.altitude}
        azimuth={source.azimuth}
        showPosition
        heading={false}
      />
    </div>
  );
};
