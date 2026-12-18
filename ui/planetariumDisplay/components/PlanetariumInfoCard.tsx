/**
 * @module PlanetariumInfoCard
 * @fileoverview Floating details card for a selected celestial object.
 *
 * Displays coordinates (sexagesimal and decimal), altitude/azimuth, hour angle,
 * rise/set times, and meridian flip status for selected stars and targets.
 * Also renders a button that hands a star off to the Astronomy Manager for
 * its spectroscopy/photometry plots, rather than rendering them inline here.
 * When the object is also the chosen session's alignment target, the alignment content
 * shows below the rows as a "Session alignment" section of the same card.
 */

import React from 'react';
import { PlanetariumSource, ObserverLocation } from '../../common/types/planetariumTypes';
import { safeParse, formatRA, formatDec, formatNumber } from '../utils/coordinateUtils';
import { formatCatalogMagnitude } from '../layers/StarOverlay';
import { navigateToElement } from '../../common/utils/displayCoordinator';
import { useDisplayEnabled } from '../../common/hooks/useDisplayEnabled';
import { useTargetPackage } from '../hooks/useTargetPackage';
import { Skeleton } from '../../common/components/Skeleton';
import { calculateLST } from '../utils/siderealTime';
import { getAltAz } from '../utils/projectionMath';
import { Button } from '../../common/components/Button';
import { AlignmentAttempt, AlignmentTargetSession } from '../../common/types/backendTypes';
import { AlignmentSection } from './AlignmentPointCard';

/**
 * Props for PlanetariumInfoCard.
 */
interface Props {
  /** The celestial object to display. */
  source: PlanetariumSource;
  /** Observer geographic position, used for contextual display. */
  observerLocation: ObserverLocation | null;
  /** Callback to close and deselect the card. */
  onClose: () => void;
  /** Whether the object is already a target in the library (changes the words of the toast). */
  isLibraryTarget?: boolean;
  /** Opens or closes the framing panel for this object. Leave it out to show no Framing button. */
  onToggleFraming?: () => void;
  /** Whether the framing panel is open. */
  isFramingOpen?: boolean;
  /** The Framing button, so focus can return to it when the framing panel closes. */
  framingButtonRef?: React.Ref<HTMLButtonElement>;
  /**
   * The moment the card describes (the planning time). Altitude, azimuth and hour angle are
   * worked out from it at once, before the backend's fuller answer arrives. Defaults to now.
   */
  atTime?: Date;
  /** True while the backend's visibility answer (rise and set times) is still on its way. */
  visibilityPending?: boolean;
  /**
   * The chosen session's alignment point for this same target. When given, its content shows
   * as a "Session alignment" section below the object's rows, in this one card.
   */
  alignment?: { session: AlignmentTargetSession; attempt?: AlignmentAttempt } | null;
}

/**
 * Works out where an object is in the sky right away, from its position, the site and the time.
 *
 * Used until the backend's answer arrives, so the card never shows blanks for a moment.
 *
 * @param {PlanetariumSource} source The object.
 * @param {ObserverLocation} location The site.
 * @param {Date} moment The time.
 * @returns {{ altitude: number; azimuth: number; hourAngle: number }} Degrees, degrees and hours.
 */
export function localSkyPosition(source: PlanetariumSource, location: ObserverLocation, moment: Date) {
  const lst = calculateLST(moment, 0, location.longitude);
  const { alt, az } = getAltAz(source.ra, source.dec, lst, location.latitude);
  let hourAngle = (lst - source.ra) / 15;
  hourAngle = ((((hourAngle + 12) % 24) + 24) % 24) - 12;
  return { altitude: alt, azimuth: az, hourAngle };
}

/**
 * Switches to the Astronomy Manager with the given star selected, the
 * reverse of Astronomy Manager's "Locate in Planetarium" action. Routed
 * through the shared displayCoordinator navigation-intent bus so the same
 * hand-off works whether Astronomy Manager is open in this window or another.
 *
 * @param {PlanetariumSource} source - The star to view in the Astronomy Manager.
 * @returns {void}
 */
function viewInAstronomyManager(source: PlanetariumSource): void {
  navigateToElement({
    targetDisplay: 'Astronomy Manager',
    action: 'astronomySelectStar',
    payload: source.id,
    toast: {
      message: `Opening ${source.name} in Astronomy Manager`,
      type: 'info',
      title: 'Astronomy Manager',
    },
  });
}

/**
 * Maps Harvard spectral class letters to approximate visual colour hex values.
 * Used to tint the star avatar to match the object's colour temperature.
 *
 * @see https://en.wikipedia.org/wiki/Stellar_classification
 */
const spectralColors: Record<string, string> = {
  O: '#4e9eff',
  B: '#a2c4ff',
  A: '#ffffff',
  F: '#fcf8d5',
  G: '#ffea75',
  K: '#ffb969',
  M: '#ff7752',
};

/**
 * Floating details panel rendered over the canvas when a source is selected.
 *
 * Spectral class colours follow the Harvard stellar classification sequence
 * (O, B, A, F, G, K, M) and are used to tint the avatar glow to match the
 * physical colour temperature of the selected star.
 *
 * @func PlanetariumInfoCard
 * @param {Props} props - Component props.
 * @returns {React.ReactElement} The rendered info card.
 */
export const PlanetariumInfoCard: React.FC<Props> = ({
  source,
  observerLocation,
  onClose,
  isLibraryTarget = false,
  onToggleFraming,
  isFramingOpen = false,
  framingButtonRef,
  atTime,
  visibilityPending = false,
  alignment = null,
}) => {
  // The backend's answer when it has come; until then, the position worked out here.
  const local = observerLocation ? localSkyPosition(source, observerLocation, atTime ?? new Date()) : null;
  const altitude = source.altitude ?? local?.altitude;
  const azimuth = source.azimuth ?? local?.azimuth;
  const hourAngle = source.hourAngle ?? local?.hourAngle;
  const { isWorking, refusal, addToPackage, dismissRefusal } = useTargetPackage(source.name, isLibraryTarget);
  const observationEnabled = useDisplayEnabled('Observation Manager');
  const astronomyEnabled = useDisplayEnabled('Astronomy Manager');
  const spectralClass = (source.spectralType || 'A').charAt(0).toUpperCase();
  const starGlowColor = spectralColors[spectralClass] || '#ffffff';

  const isTarget = source.type === 'target';

  // Build meridian flip status message from server-provided flip timing fields
  let flipMessage = '--';
  if (source.flipRequired) {
    flipMessage = 'Flip Required!';
  } else if (source.timeToFlipS !== undefined) {
    const minutesUntilFlip = source.timeToFlipS / 60.0;
    if (minutesUntilFlip < 0) {
      // Past meridian but within flip delay window
      flipMessage = `Post-meridian (Flip in ${Math.abs(minutesUntilFlip).toFixed(1)}m)`;
    } else {
      flipMessage = `Transit in ${minutesUntilFlip.toFixed(1)}m`;
    }
  }

  return (
    <div className="planetarium-info-card" role="dialog" aria-label={`Information for ${source.id}`}>
      <div className="planetarium-info-card__header">
        <div className="planetarium-info-card__avatar-container">
          <div
            className="planetarium-info-card__avatar"
            style={{
              border: `2px solid ${starGlowColor}`,
              boxShadow: `0 0 12px ${starGlowColor}, inset 0 0 8px ${starGlowColor}`
            }}
          >
            <div className="planetarium-info-card__star-dot" style={{ backgroundColor: starGlowColor }} />
          </div>
          <div className="planetarium-info-card__title-group">
            <h3 className="planetarium-info-card__title">{source.name}</h3>
            <div className="planetarium-info-card__subtitle">
              <span>{isTarget ? 'Target Object' : 'Stellar Object'}</span>
              {!isTarget && source.spectralType && (
                <>
                  <span className="planetarium-info-card__divider">&bull;</span>
                  <span>Class {source.spectralType}</span>
                </>
              )}
            </div>
          </div>
        </div>
        <Button variant="ghost" size="square" className="planetarium-info-card__close" onClick={onClose} aria-label="Close panel">
          &times;
        </Button>
      </div>

      <div className="planetarium-info-card__content">
        <table className="planetarium-info-card__table">
          <tbody>
            {!isTarget && (
              <>
                <tr>
                  <td>Magnitude</td>
                  <td>{formatCatalogMagnitude(source, 2)}</td>
                </tr>
                <tr>
                  <td>Spectral Type</td>
                  <td>{source.measuredSpectralType || source.spectralType || 'N/A'}</td>
                </tr>
              </>
            )}
            <tr>
              <td>RA/Dec (Dec)</td>
              <td>{formatNumber(source.ra, 4)}° / {formatNumber(source.dec, 4)}°</td>
            </tr>
            <tr>
              <td>RA/Dec (Sexa)</td>
              <td>{formatRA(source.ra)} / {formatDec(source.dec)}</td>
            </tr>
            <tr>
              <td>Alt/Az</td>
              <td>{formatNumber(altitude, 2)}° / {formatNumber(azimuth, 2)}°</td>
            </tr>
            <tr>
              <td>Hour Angle</td>
              <td>{formatNumber(hourAngle, 4)} h</td>
            </tr>
            <tr>
              <td>Rise/Set</td>
              <td>
                {visibilityPending && !source.riseTime && !source.setTime
                  ? <Skeleton variant="line" count={1} label="Working out rise and set" />
                  : `${source.riseTime || '--'} / ${source.setTime || '--'}`}
              </td>
            </tr>
          </tbody>
        </table>

        {/* Every action sits in one column with one gap, all the same size. */}
        <div className="planetarium-info-card__actions" data-testid="planetarium-info-card-actions">
          {observationEnabled && (
            <Button
              fullWidth
              onClick={() => void addToPackage()}
              disabled={isWorking}
              aria-disabled={isWorking}
            >
              Add to observation package
            </Button>
          )}
          {observationEnabled && onToggleFraming && (
            <Button
              variant="secondary"
              fullWidth
              ref={framingButtonRef}
              aria-expanded={isFramingOpen}
              onClick={onToggleFraming}
              title="Plan a grid of panels around this object"
            >
              Framing
            </Button>
          )}
          {astronomyEnabled && !isTarget && (source.hasSpectra || source.hasPhotometry) && (
            <Button
              variant="secondary"
              fullWidth
              onClick={() => viewInAstronomyManager(source)}
            >
              View in Astronomy Manager
            </Button>
          )}
        </div>
        {refusal !== null && (
          <div role="alert" className="planetarium-info-card__refusal">
            {refusal}
            <Button variant="secondary" size="small" onClick={dismissRefusal}>Dismiss</Button>
          </div>
        )}
      </div>

      {alignment && (
        <AlignmentSection
          session={alignment.session}
          attempt={alignment.attempt}
          ra={source.ra}
          dec={source.dec}
          altitude={altitude}
          azimuth={azimuth}
          showPosition={false}
          heading
        />
      )}
    </div>
  );
};
