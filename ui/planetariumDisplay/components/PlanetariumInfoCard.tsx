/**
 * @module PlanetariumInfoCard
 * @fileoverview Floating details card for a selected celestial object.
 *
 * Leads with what helps decide what to do next: when the object is up and, for a library target, how
 * much picture time it has, what data it has and at most one suggestion. Coordinates, altitude and
 * azimuth, hour angle, rise and set, and meridian flip sit behind a closed "Details" button.
 * Also renders a button that hands a star off to the Astronomy Manager for
 * its spectroscopy/photometry plots, rather than rendering them inline here.
 * When the object is also the chosen session's alignment target, the alignment content
 * shows below the rows as a "Alignment" section of the same card.
 */

import React, { useId, useState } from 'react';
import { PlanetariumSource, ObserverLocation } from '../../common/types/planetariumTypes';
import { safeParse, formatRA, formatDec, formatNumber } from '../utils/coordinateUtils';
import { formatCatalogMagnitude } from '../layers/StarOverlay';
import { navigateToElement } from '../../common/utils/displayCoordinator';
import { useDisplayEnabled } from '../../common/hooks/useDisplayEnabled';
import { useLoadingLimit } from '../hooks/useLoadingLimit';
import { useTargetObservation } from '../hooks/useTargetObservation';
import { Skeleton } from '../../common/components/Skeleton';
import { calculateLST } from '../utils/siderealTime';
import { getAltAz } from '../utils/projectionMath';
import { Button } from '../../common/components/Button';
import { useOptionalAstrometrics } from '../../common/context/AstrometricsContext';
import { AlignmentAttempt } from '../../common/types/backendTypes';
import type { PlacedAlignment } from '../../common/types/planetariumTypes';
import { AlignmentSection } from './AlignmentPointCard';
import { Reveal } from '../../common/components/Reveal';
import { useCardLibraryFacts } from '../hooks/useCardLibraryFacts';
import { exposureText, picturesText, timePerFilter, upText, MAX_FILTERS_ON_LINE, nextLocalTime } from '../utils/cardFacts';
import { observableText } from '../../common/utils/observableText';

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
   * as a "Alignment" section below the object's rows, in this one card.
   */
  alignment?: { session: PlacedAlignment; attempt?: AlignmentAttempt } | null;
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
 * One label and value row of the Details table.
 *
 * @param {{ label: string; children: React.ReactNode }} props The label and the value.
 * @returns {React.ReactElement} The row.
 */
const DetailRow: React.FC<{ label: string; children: React.ReactNode }> = ({ label, children }) => (
  <tr>
    <td>{label}</td>
    <td>{children}</td>
  </tr>
);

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
  const observationEnabled = useDisplayEnabled('Observation Manager');
  // Tonight's plan cannot change while a session runs or is paused.
  const isSessionOn = !!useOptionalAstrometrics()?.session?.controlsLocked;
  const { isWorking, refusal, isInTonight, planTarget, addToTonight, dismissRefusal } = useTargetObservation(
    source.name,
    isLibraryTarget,
    { libraryId: isLibraryTarget ? source.id : undefined, watchesTonight: observationEnabled },
  );
  const astronomyEnabled = useDisplayEnabled('Astronomy Manager');
  const spectralClass = (source.spectralType || 'A').charAt(0).toUpperCase();
  const starGlowColor = spectralColors[spectralClass] || '#ffffff';

  const isTarget = source.type === 'target';
  // A library target shows what the library holds of it; other objects show only what the sky knows.
  const facts = useCardLibraryFacts(isLibraryTarget ? source.id : null);
  const moment = atTime ?? new Date();
  const isUp = source.aboveHorizon ?? (altitude !== undefined && altitude > 0);
  // A backend without the altitude limit times gives only rise and set.
  const whenUp = source.observableKind === undefined
    ? upText(isUp, source.riseTime, source.setTime, moment)
    : observableText({
        observable_from: source.observableFrom,
        observable_until: source.observableUntil,
        observable_kind: source.observableKind,
      });
  // A busy computer can take long: after a while the loading bars go, and the answers show when they come.
  const isPatient = useLoadingLimit(source.id);
  const isWaitingForTimes = isPatient && visibilityPending && !source.riseTime && !source.setTime;
  /** A rise, set or transit time (UTC) as local clock time; words such as "Circumpolar" stay. */
  const localClock = (text: string | undefined) => (text ? nextLocalTime(text, moment) ?? text : '--');

  const measuredType = source.measuredSpectralType;
  const hasSpectrum = isTarget ? facts.hasSpectra : !!source.hasSpectra;
  const hasPhotometry = isTarget ? facts.hasPhotometry : !!source.hasPhotometry;
  const dataWords = [
    hasPhotometry ? 'Photometry' : '',
    hasSpectrum ? 'Spectrum' : '',
    !isTarget && hasSpectrum && measuredType ? `type ${measuredType}` : '',
  ].filter(Boolean);
  // An object with no data of its own says what it is: its magnitude and type.
  const hasOwnData = isLibraryTarget || dataWords.length > 0;
  const magnitude = formatCatalogMagnitude(source, 2);
  const shownType = measuredType || source.spectralType;
  const skyWords = isTarget ? [] : [
    magnitude === '--' ? '' : `Magnitude ${magnitude}`,
    shownType ? `Type ${shownType}` : '',
  ].filter(Boolean);
  const times = facts.frames ? timePerFilter(facts.frames) : [];

  // Details starts closed for every object.
  const detailsId = useId();
  const [openDetailsFor, setOpenDetailsFor] = useState<string | null>(null);
  const isDetailsOpen = openDetailsFor === source.id;

  // Meridian flip status from the server's flip timing fields, or null when it gave none.
  let flipMessage: string | null = null;
  if (source.flipRequired) {
    flipMessage = 'Flip Required!';
  } else if (source.timeToFlipS !== undefined && source.timeToFlipS !== null) {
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
            {isWaitingForTimes
              ? <Skeleton variant="line" count={1} label="Working out when it is up" />
              : whenUp && <div className="planetarium-info-card__subtitle">{whenUp}</div>}
          </div>
        </div>
        <Button variant="ghost" size="square" className="planetarium-info-card__close" onClick={onClose} aria-label="Close panel">
          &times;
        </Button>
      </div>

      <div className="planetarium-info-card__content">
        {facts.isLoading && isPatient ? (
          <Skeleton variant="line" count={2} label="Reading your library" />
        ) : (
          <div className="planetarium-info-card__lines" data-testid="planetarium-info-card-lines">
            {facts.frames && <p>{picturesText(facts.frames)}</p>}
            {dataWords.length > 0 && <p>{dataWords.join(' · ')}</p>}
            {!hasOwnData && skyWords.length > 0 && <p>{skyWords.join(' · ')}</p>}
            {facts.suggestion && <p>{facts.suggestion}</p>}
          </div>
        )}

        {/* One column with one gap; the two planning buttons share the first row. */}
        <div className="planetarium-info-card__actions" data-testid="planetarium-info-card-actions">
          {observationEnabled && (
            <div className="planetarium-info-card__planning">
              <Button
                fullWidth
                onClick={() => void planTarget()}
                disabled={isWorking}
                aria-disabled={isWorking}
              >
                Plan this target
              </Button>
              <Button
                variant="secondary"
                fullWidth
                onClick={() => void addToTonight()}
                disabled={isWorking || isInTonight || isSessionOn}
                aria-disabled={isWorking || isInTonight || isSessionOn}
              >
                {isInTonight ? 'In Tonight' : 'Add to Tonight'}
              </Button>
            </div>
          )}
          {observationEnabled && onToggleFraming && (
            <Button
              variant="secondary"
              fullWidth
              ref={framingButtonRef}
              aria-expanded={isFramingOpen}
              onClick={onToggleFraming}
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

        {/* The button and what it opens share one shade, over the full width of the card. */}
        <div className="planetarium-info-card__drawer">
          <Button
            variant="ghost"
            size="small"
            fullWidth
            className="planetarium-info-card__details-button"
            aria-expanded={isDetailsOpen}
            aria-controls={detailsId}
            onClick={() => setOpenDetailsFor(isDetailsOpen ? null : source.id)}
          >
            Details
            <span aria-hidden="true">{isDetailsOpen ? ' \u25B4' : ' \u25BE'}</span>
          </Button>
          <Reveal isOpen={isDetailsOpen} id={detailsId}>
            <table className="planetarium-info-card__table">
              <tbody>
                <DetailRow label="Object">{isTarget ? 'Target' : 'Star'}</DetailRow>
                {!isTarget && (
                  <>
                    <DetailRow label="Magnitude">{magnitude}</DetailRow>
                    <DetailRow label="Spectral Type">{shownType || 'N/A'}</DetailRow>
                  </>
                )}
                {times.length > MAX_FILTERS_ON_LINE && times.map((time) => (
                  <DetailRow key={time.filter} label={time.filter}>{exposureText(time.seconds)}</DetailRow>
                ))}
                <DetailRow label="RA/Dec (Dec)">{formatNumber(source.ra, 4)}° / {formatNumber(source.dec, 4)}°</DetailRow>
                <DetailRow label="RA/Dec (Sexa)">{formatRA(source.ra)} / {formatDec(source.dec)}</DetailRow>
                <DetailRow label="Alt/Az">{formatNumber(altitude, 2)}° / {formatNumber(azimuth, 2)}°</DetailRow>
                <DetailRow label="Hour Angle">{formatNumber(hourAngle, 4)} h</DetailRow>
                <DetailRow label="Rise/Set">
                  {isWaitingForTimes
                    ? <Skeleton variant="line" count={1} label="Working out rise and set" />
                    : `${localClock(source.riseTime)} / ${localClock(source.setTime)}`}
                </DetailRow>
                {source.transitTime && <DetailRow label="Transit">{localClock(source.transitTime)}</DetailRow>}
                {flipMessage && <DetailRow label="Meridian flip">{flipMessage}</DetailRow>}
              </tbody>
            </table>
          </Reveal>
        </div>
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
