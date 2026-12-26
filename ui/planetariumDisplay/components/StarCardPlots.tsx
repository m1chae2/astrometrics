/**
 * @module StarCardPlots
 * @fileoverview The two small drawings of a star on the Planetarium's information card: its spectrum with
 * the lines found, and its brightness night by night. Plain SVG, with no hover readout; a click opens the
 * star in the Astronomy Manager, which has the full plots.
 */

import React from 'react';
import { Button } from '../../common/components/Button';
import type { Spectrum } from '../../common/types/backendTypes';
import {
  brightnessByNight, centerInside, markedLines, nightSlots, spectrumPoints, wavelengthTicks,
} from '../utils/starCardFacts';

/** The drawing's width, the card's content width, in the drawing's own units. */
const WIDTH = 288;

/** Room for the line names above the spectrum and for the axis labels below a drawing. */
const TOP = 22;
const BOTTOM = 14;

const SPECTRUM_HEIGHT = 96;
const BRIGHTNESS_HEIGHT = 72;

/** About how wide one letter of a label is. */
const CHARACTER_WIDTH = 5.4;

/** Space between two nights. */
const NIGHT_GAP = 10;

/**
 * Makes a drawing a button that opens the star, where that is possible.
 *
 * @param props What it opens, its name for screen readers, and the drawing.
 * @returns The drawing.
 */
const Opening: React.FC<{ label: string; onOpen?: () => void; children: React.ReactNode }> = ({ label, onOpen, children }) => (
  onOpen
    ? <Button variant="ghost" className="planetarium-info-card__plot" aria-label={label} onClick={onOpen}>{children}</Button>
    : <div className="planetarium-info-card__plot">{children}</div>
);

/**
 * Draws a star's spectrum.
 *
 * @param props The star and how to open it.
 * @returns The drawing, or nothing without a spectrum.
 */
export const StarSpectrumPlot: React.FC<{ star: Spectrum; onOpen?: () => void }> = ({ star, onOpen }) => {
  const points = spectrumPoints(star);
  if (points.length === 0) return null;
  const first = points[0].wavelength;
  const last = points[points.length - 1].wavelength;
  const fluxes = points.flatMap((point) => (point.flux === null ? [] : [point.flux])).sort((a, b) => a - b);
  // A few wild samples do not set the scale.
  const low = fluxes[Math.floor(0.005 * (fluxes.length - 1))];
  const high = fluxes[Math.ceil(0.995 * (fluxes.length - 1))];
  const x = (wavelength: number) => ((wavelength - first) / (last - first || 1)) * WIDTH;
  const base = SPECTRUM_HEIGHT - BOTTOM;
  const y = (flux: number) => base - ((Math.min(Math.max(flux, low), high) - low) / (high - low || 1)) * (base - TOP);

  let path = '';
  let isDrawing = false;
  for (const { wavelength, flux } of points) {
    if (flux === null) {
      isDrawing = false;
      continue;
    }
    path += `${isDrawing ? 'L' : 'M'}${x(wavelength).toFixed(1)} ${y(flux).toFixed(1)}`;
    isDrawing = true;
  }

  return (
    <Opening label="Spectrum, open in Astronomy Manager" onOpen={onOpen}>
      <div className="planetarium-info-card__plot-name" aria-hidden="true">Spectrum</div>
      <svg viewBox={`0 0 ${WIDTH} ${SPECTRUM_HEIGHT}`} role="img" aria-label="Spectrum">
        {markedLines(star.spectroscopy?.features, first, last, WIDTH, CHARACTER_WIDTH).map((line) => (
          <g key={`${line.name} ${line.wavelength}`}>
            <line className="planetarium-info-card__plot-line" x1={x(line.wavelength)} x2={x(line.wavelength)} y1={TOP} y2={base} />
            {line.row !== null && (
              <text x={centerInside(x(line.wavelength), line.name, CHARACTER_WIDTH, WIDTH)} y={9 + line.row * 10} textAnchor="middle">
                {line.name}
              </text>
            )}
          </g>
        ))}
        <path className="planetarium-info-card__plot-curve" d={path} />
        {wavelengthTicks(first, last).map((tick) => (
          <text key={tick} x={centerInside(x(tick), `${tick} Å`, CHARACTER_WIDTH, WIDTH)} y={SPECTRUM_HEIGHT - 3} textAnchor="middle">
            {`${tick} Å`}
          </text>
        ))}
      </svg>
    </Opening>
  );
};

/**
 * Draws a star's brightness, night by night, brighter up.
 *
 * @param props The star and how to open it.
 * @returns The drawing, or nothing without enough measurements.
 */
export const StarBrightnessPlot: React.FC<{ star: Spectrum; onOpen?: () => void }> = ({ star, onOpen }) => {
  const { nights, isMagnitude } = brightnessByNight(star.photometry);
  if (nights.length === 0) return null;
  const values = nights.flatMap((night) => night.points.map((point) => point.value));
  const least = Math.min(...values);
  const most = Math.max(...values);
  const base = BRIGHTNESS_HEIGHT - BOTTOM;
  /** Magnitudes count down as a star gets brighter. */
  const y = (value: number) => {
    const share = most === least ? 0.5 : (value - least) / (most - least);
    return 4 + (isMagnitude ? share : 1 - share) * (base - 8);
  };
  const slots = nightSlots(nights, WIDTH, NIGHT_GAP, CHARACTER_WIDTH);

  return (
    <Opening label="Brightness, open in Astronomy Manager" onOpen={onOpen}>
      <div className="planetarium-info-card__plot-name" aria-hidden="true">Brightness</div>
      <svg viewBox={`0 0 ${WIDTH} ${BRIGHTNESS_HEIGHT}`} role="img" aria-label="Brightness">
        {nights.map((night, index) => {
          const { left, width, label } = slots[index];
          const from = night.points[0].at;
          const span = night.points[night.points.length - 1].at - from;
          const edge = Math.min(2, width / 4);
          return (
            <g key={from}>
              <line className="planetarium-info-card__plot-axis" x1={left} x2={left + width} y1={base} y2={base} />
              {night.points.map((point) => (
                <circle
                  key={`${point.at} ${point.value}`}
                  cx={left + edge + (span === 0 ? 0.5 : (point.at - from) / span) * (width - 2 * edge)}
                  cy={y(point.value)}
                  r={1.6}
                />
              ))}
              {label && <text x={label.middle} y={BRIGHTNESS_HEIGHT - 3} textAnchor="middle">{label.text}</text>}
            </g>
          );
        })}
      </svg>
    </Opening>
  );
};
