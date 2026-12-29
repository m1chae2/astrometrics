/**
 * @module PlanetariumContextMenu
 * @fileoverview The right-click menu of the sky map. It holds what the information card does not: slew the
 * telescope to that place, and copy its coordinates. A click on an object opens the card, with everything
 * else. The menu names the object, or the coordinates of an empty place, and how high it is now.
 */

import React, { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { ObserverLocation, PlanetariumSource } from '../../common/types/planetariumTypes';
import { slewTelescope } from '../../common/services/telescope/motionService';
import { useOptionalAstrometrics } from '../../common/context/AstrometricsContext';
import { InfoButton } from '../../common/components/InfoButton';
import { PopoverOption } from '../../common/components/Popover';
import { useCommandAvailability } from '../../common/hooks/useCommandAvailability';
import { useDismissOnOutsidePress } from '../../common/hooks/useDismissOnOutsidePress';
import { calculateLST } from '../utils/siderealTime';
import { getAltAz } from '../utils/projectionMath';
import { formatDec, formatRA } from '../utils/coordinateUtils';

/** Space kept between the menu and the edge of the map, in pixels. */
const EDGE_PX = 8;

/**
 * Props for PlanetariumContextMenu.
 */
interface Props {
  /** The object that was right-clicked, or a place in the empty sky, which has no id. */
  source: PlanetariumSource;
  /** Canvas-local X pixel position for the menu anchor. */
  x: number;
  /** Canvas-local Y pixel position for the menu anchor. */
  y: number;
  /** The site, for the height above the horizon; null while it is not known. */
  observerLocation: ObserverLocation | null;
  /** Whether a telescope mount is connected and slew is available. */
  telescopeConnected: boolean;
  /** Callback to close and dismiss the menu. */
  onClose: () => void;
}

/**
 * The menu. It closes on a choice, on Escape, and on a click anywhere else.
 *
 * @func PlanetariumContextMenu
 * @param {Props} props - Component props.
 * @returns {React.ReactElement} The rendered context menu.
 */
export const PlanetariumContextMenu: React.FC<Props> = ({ source, x, y, observerLocation, telescopeConnected, onClose }) => {
  const menuRef = useRef<HTMLDivElement>(null);
  const [place, setPlace] = useState({ left: x, top: y });
  // The app never commands the mount while another program is in control (or while that is unknown),
  // or while a session runs or is paused.
  const availability = useCommandAvailability();
  const isSessionRunning = !!useOptionalAstrometrics()?.session?.controls_locked;
  // The height is that of this moment, also when the map shows another time: a slew happens now.
  const altitude = observerLocation
    ? getAltAz(source.ra, source.dec, calculateLST(new Date(), 0, observerLocation.longitude), observerLocation.latitude).alt
    : null;
  const isDown = altitude !== null && altitude <= 0;
  const slewDisabled = !availability.canCommand || isSessionRunning || isDown;

  // Near the edge of the map the menu moves in, so none of it is cut off.
  useLayoutEffect(() => {
    const menu = menuRef.current;
    const map = menu?.offsetParent;
    if (!menu || !map) return;
    setPlace({
      left: Math.max(EDGE_PX, Math.min(x, map.clientWidth - menu.offsetWidth - EDGE_PX)),
      top: Math.max(EDGE_PX, Math.min(y, map.clientHeight - menu.offsetHeight - EDGE_PX)),
    });
  }, [x, y]);

  useDismissOnOutsidePress(true, [menuRef], onClose);
  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose();
    };
    document.addEventListener('keydown', handleKeyDown);
    return () => document.removeEventListener('keydown', handleKeyDown);
  }, [onClose]);

  const coordinates = `${formatRA(source.ra)} ${formatDec(source.dec)}`;
  const title = source.type === 'target' ? source.id : source.name || coordinates;

  /** Slews to the place. The slew call shows its own message when it fails. */
  const slew = () => {
    if (slewDisabled) return;
    onClose();
    // The call takes the right ascension in hours.
    void slewTelescope(source.ra / 15.0, source.dec);
  };

  /** Copies the coordinates as text. */
  const copy = () => {
    onClose();
    void navigator.clipboard.writeText(coordinates);
  };

  return (
    <div ref={menuRef} className="planetarium-context-menu" role="group" aria-label={title} style={place}>
      <div className="planetarium-context-menu__head">
        <div className="planetarium-context-menu__title">{title}</div>
        {altitude !== null && <div className="planetarium-context-menu__altitude">Altitude {altitude.toFixed(0)}°</div>}
      </div>
      {telescopeConnected && (
        <div className="planetarium-context-menu__row">
          <PopoverOption onClick={slew} disabled={slewDisabled} aria-disabled={slewDisabled}>Slew Telescope Here</PopoverOption>
          {slewDisabled && !isDown && (
            <InfoButton label="Why unavailable?" text={isSessionRunning ? 'A session is running or paused.' : availability.reason} />
          )}
        </div>
      )}
      <PopoverOption onClick={copy}>Copy Coordinates</PopoverOption>
    </div>
  );
};
