/**
 * @module PlanetariumInfoCard
 * @fileoverview Floating details card for a selected celestial object.
 *
 * Leads with when the object is up. A library target then has a table of its pictures; a star has its
 * chips, a small spectrum and brightness plot, and its magnitude and period. The buttons follow, and a
 * closed "Details" section with coordinates, altitude and azimuth, rise, transit, set and meridian flip.
 * When the object is also the chosen session's alignment target, the alignment content shows below as an
 * "Alignment" section of the same card.
 */

import React, { useId, useState } from 'react';
import { PlanetariumSource, ObserverLocation } from '../../common/types/planetariumTypes';
import { safeParse, formatRA, formatDec, formatNumber } from '../utils/coordinateUtils';
import { navigateToElement } from '../../common/utils/displayCoordinator';
import { useDisplayEnabled } from '../../common/hooks/useDisplayEnabled';
import { useLoadingLimit } from '../hooks/useLoadingLimit';
import { useTargetObservation } from '../hooks/useTargetObservation';
import { Skeleton } from '../../common/components/Skeleton';
import { openTargetIn } from '../../common/components/SwitchDisplayButton';
import { calculateLST } from '../utils/siderealTime';
import { getAltAz } from '../utils/projectionMath';
import { Button } from '../../common/components/Button';
import { AlignmentAttempt } from '../../common/types/backendTypes';
import type { PlacedAlignment } from '../../common/types/planetariumTypes';
import { AlignmentSection } from './AlignmentPointCard';
import { Reveal } from '../../common/components/Reveal';
import { useCardLibraryFacts } from '../hooks/useCardLibraryFacts';
import { useCardStar } from '../hooks/useCardStar';
import { StarBadges } from '../../common/components/StarBadges';
import { StarBrightnessPlot, StarSpectrumPlot } from './StarCardPlots';
import { magnitudeText, periodText } from '../utils/starCardFacts';
import { exposureText, pictureRows, upText, nextLocalTime } from '../utils/cardFacts';
import { observableText } from '../../common/utils/observableText';
import '../../common/styles/tables.css';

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
 * One label and value row of a table on the card.
 *
 * @param {{ label: string; children: React.ReactNode }} props The label and the value.
 * @returns {React.ReactElement} The row.
 */
const DetailRow: React.FC<{ label: string; children: React.ReactNode }> = ({ label, children }) => (
  <tr>
    <td>{label}</td>
    <td className="data-table__number">{children}</td>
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
  const observationEnabled = useDisplayEnabled('Observation Manager');
  const { isWorking, refusal, isPlanned, addObservation, dismissRefusal } = useTargetObservation(
    source.name,
    isLibraryTarget,
    { libraryId: isLibraryTarget ? source.id : undefined, watchesList: observationEnabled },
  );
  const astronomyEnabled = useDisplayEnabled('Astronomy Manager');
  const imageProcessingEnabled = useDisplayEnabled('Image Processing');
  const spectralClass = (source.spectral_type || 'A').charAt(0).toUpperCase();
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

  // A star's own record, when the library holds it.
  const { star, isLoading: isReadingStar } = useCardStar(isTarget ? null : source.id);
  const magnitude = isTarget ? null : magnitudeText(star, source);
  const period = isTarget ? null : periodText(star);
  const chips = isTarget ? null : star ?? { spectral_type: source.spectral_type ?? undefined };
  const hasStarData = !isTarget && Boolean(source.has_spectra || source.has_photometry || star?.has_spectra || star?.has_photometry);
  const openStar = astronomyEnabled && hasStarData ? () => viewInAstronomyManager(source) : undefined;
  const opensImages = imageProcessingEnabled && isTarget && isLibraryTarget;
  const showsFraming = observationEnabled && Boolean(onToggleFraming);
  const pictures = pictureRows(facts.frames ?? []);

  // Details starts closed for every object.
  const detailsId = useId();
  const [openDetailsFor, setOpenDetailsFor] = useState<string | null>(null);
  const isDetailsOpen = openDetailsFor === source.id;

  // The time to the meridian flip from the server's fields, or null when it gave none.
  let flipMessage: string | null = null;
  if (source.flipRequired || (source.timeToFlipS != null && source.timeToFlipS <= 0)) {
    flipMessage = 'due now';
  } else if (source.timeToFlipS != null) {
    flipMessage = `in ${exposureText(source.timeToFlipS)}`;
  }
  /** A rise or set time, with a loading bar while the backend still works it out. */
  const riseOrSet = (time: string | undefined, label: string) => (
    isWaitingForTimes ? <Skeleton variant="line" count={1} label={label} /> : localClock(time)
  );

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
            {/* A target is titled by its id, as in every list, with its common name under it. */}
            <h3 className="planetarium-info-card__title">{isTarget ? source.id : source.name}</h3>
            {isTarget && source.id !== source.name && (
              <div className="planetarium-info-card__common-name">{source.name}</div>
            )}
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
        {chips && (
          <div className="planetarium-info-card__chips">
            <StarBadges star={chips} hideUnknownType />
          </div>
        )}
        {/* Room for the drawings while the record is read, so the card grows once. */}
        {isReadingStar && isPatient && (
          <>
            {source.has_spectra && <div className="planetarium-info-card__waiting-spectrum"><Skeleton variant="line" count={2} label="Reading the spectrum" /></div>}
            {source.has_photometry && <div className="planetarium-info-card__waiting-brightness"><Skeleton variant="line" count={2} label="Reading the brightness" /></div>}
          </>
        )}
        {star && (
          <>
            <StarSpectrumPlot star={star} onOpen={openStar} />
            <StarBrightnessPlot star={star} onOpen={openStar} />
          </>
        )}
        {(magnitude || period) && (
          <table className="data-table data-table--plain" aria-label={`About ${source.name}`}>
            <tbody>
              {magnitude && <DetailRow label="Magnitude">{magnitude}</DetailRow>}
              {period && <DetailRow label="Period">{period}</DetailRow>}
            </tbody>
          </table>
        )}
        {facts.isLoading && isPatient ? (
          <Skeleton variant="line" count={2} label="Reading your library" />
        ) : (
          pictures.length > 0 && (
            <table className="data-table data-table--plain" aria-label={`Images of ${source.name}`}>
              <thead>
                <tr>
                  <th>Filter</th>
                  <th className="data-table__number">Count</th>
                  <th className="data-table__number">Exposure</th>
                  <th className="data-table__number">Total</th>
                </tr>
              </thead>
              <tbody>
                {pictures.map(({ filter, exposureS, count }) => (
                  <tr key={`${filter} ${exposureS}`}>
                    <td>{filter}</td>
                    <td className="data-table__number">{count}</td>
                    <td className="data-table__number">{exposureS} s</td>
                    <td className="data-table__number">{exposureText(count * exposureS)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )
        )}

        {/* Add Observation, then the ways to go on side by side. */}
        <div className="planetarium-info-card__actions" data-testid="planetarium-info-card-actions">
          {observationEnabled && (
            <Button
              fullWidth
              onClick={addObservation}
              disabled={isWorking || isPlanned}
              aria-disabled={isWorking || isPlanned}
            >
              {isPlanned ? 'Observation Planned' : 'Add Observation'}
            </Button>
          )}
          {(showsFraming || opensImages || openStar) && (
            <div className="planetarium-info-card__actions-row">
              {showsFraming && (
                <Button
                  variant="secondary"
                  size="compact"
                  ref={framingButtonRef}
                  aria-expanded={isFramingOpen}
                  onClick={onToggleFraming}
                >
                  Framing
                </Button>
              )}
              {opensImages && (
                <Button variant="secondary" size="compact" onClick={() => openTargetIn('Image Processing', source.id)}>
                  Image Processing
                </Button>
              )}
              {openStar && (
                <Button variant="secondary" size="compact" onClick={openStar}>
                  Astronomy Manager
                </Button>
              )}
            </div>
          )}
        </div>
        {refusal !== null && (
          <div role="alert" className="planetarium-info-card__refusal">
            {refusal}
            <Button variant="secondary" size="small" onClick={dismissRefusal}>Dismiss</Button>
          </div>
        )}

        <div className="planetarium-info-card__drawer">
          <Button
            variant="heading"
            aria-expanded={isDetailsOpen}
            aria-controls={detailsId}
            onClick={() => setOpenDetailsFor(isDetailsOpen ? null : source.id)}
          >
            Details
            <span aria-hidden="true">{isDetailsOpen ? '\u25B4' : '\u25BE'}</span>
          </Button>
          <Reveal isOpen={isDetailsOpen} id={detailsId}>
            <table className="data-table data-table--plain">
              <tbody>
                <DetailRow label="RA">{formatRA(source.ra)}</DetailRow>
                <DetailRow label="DEC">{formatDec(source.dec)}</DetailRow>
                <DetailRow label="Altitude">{formatNumber(altitude, 1)}°</DetailRow>
                <DetailRow label="Azimuth">{formatNumber(azimuth, 1)}°</DetailRow>
                <DetailRow label="Rises">{riseOrSet(source.riseTime, 'Working out the rise')}</DetailRow>
                {source.transitTime && <DetailRow label="Transit">{localClock(source.transitTime)}</DetailRow>}
                <DetailRow label="Sets">{riseOrSet(source.setTime, 'Working out the set')}</DetailRow>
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
