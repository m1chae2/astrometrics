/**
 * @module PlanetariumContextMenu
 * @fileoverview Right-click context menu for celestial objects on the sky map.
 *
 * Displays coordinates and object name, with optional actions to switch to
 * Astronomy Manager with the object selected, or slew the telescope to its
 * position.
 *
 */

import React, { useEffect, useRef } from 'react';
import { PlanetariumSource } from '../../common/types/planetariumTypes';
import { slewTelescope } from '../../common/services/telescope/motionService';
import { useOptionalAstrometrics } from '../../common/context/AstrometricsContext';
import { navigateToElement } from '../../common/utils/displayCoordinator';
import { InfoButton } from '../../common/components/InfoButton';
import { useCommandAvailability } from '../../common/hooks/useCommandAvailability';
import { useDisplayEnabled } from '../../common/hooks/useDisplayEnabled';
import { Button } from '../../common/components/Button';

/**
 * Props for PlanetariumContextMenu.
 */
interface Props {
  /** The source object that was right-clicked. */
  source: PlanetariumSource;
  /** Canvas-local X pixel position for the menu anchor. */
  x: number;
  /** Canvas-local Y pixel position for the menu anchor. */
  y: number;
  /** Whether a telescope mount is connected and slew is available. */
  telescopeConnected: boolean;
  /** Callback to close and dismiss the menu. */
  onClose: () => void;
}

/**
 * Floating right-click context popup for a selected celestial source.
 *
 * Dismisses itself when the user clicks outside (via document-level pointerdown
 * listener) or triggers another contextmenu event.
 *
 * @func PlanetariumContextMenu
 * @param {Props} props - Component props.
 * @returns {React.ReactElement} The rendered context menu.
 */
export const PlanetariumContextMenu: React.FC<Props> = ({ source, x, y, telescopeConnected, onClose }) => {
  const menuRef = useRef<HTMLDivElement>(null);
  // The app never commands the mount while another program is in control (or while that is unknown),
  // or while a session runs or is paused.
  const availability = useCommandAvailability();
  const isSessionRunning = !!useOptionalAstrometrics()?.session?.controlsLocked;
  const slewDisabled = !availability.canCommand || isSessionRunning;

  useEffect(() => {
    const handleOutsideClick = (e: MouseEvent | PointerEvent) => {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) {
        onClose();
      }
    };

    document.addEventListener('pointerdown', handleOutsideClick);
    document.addEventListener('contextmenu', handleOutsideClick);

    return () => {
      document.removeEventListener('pointerdown', handleOutsideClick);
      document.removeEventListener('contextmenu', handleOutsideClick);
    };
  }, [onClose]);

  /**
   * Opens the current source in the Astronomy Manager through the display
   * hand-off (`navigateToElement`). An open Astronomy Manager window takes it;
   * otherwise this window switches to the Astronomy Manager in place.
   *
   * @returns {void}
   */
  const handleOpenInAstronomyManager = () => {
    void navigateToElement({
      targetDisplay: 'Astronomy Manager',
      targetElement: 'spectrumViewer',
      action: 'astronomySelectStar',
      payload: source.id,
      toast: {
        message: `Opening ${source.name || source.id} in Astronomy Manager`,
        type: 'info',
        title: 'Planetarium',
      },
    });
    onClose();
  };

  /**
   * Commands the telescope mount to slew to the coordinates of the selected object.
   *
   * @returns {Promise<void>}
   */
  const handleSlewToPosition = async () => {
    if (slewDisabled) {
      return;
    }
    // Slew API expects RA in decimal hours (1h = 15°), not decimal degrees
    const raHours = source.ra / 15.0;
    const decDegrees = source.dec;

    // slewTelescope shows its own error, once, when the slew fails.
    await slewTelescope(raHours, decDegrees);
    onClose();
  };

  const astronomyEnabled = useDisplayEnabled('Astronomy Manager');
  const hasAnyData = astronomyEnabled && (source.hasSpectra || source.hasPhotometry);

  return (
    <div
      ref={menuRef}
      className="planetarium-context-menu"
      style={{ top: y, left: x }}
    >
      <div className="planetarium-context-menu__section">
        <div className="planetarium-context-menu__label">Star ID</div>
        <div className="planetarium-context-menu__value">{source.name}</div>
      </div>

      <div className="planetarium-context-menu__section">
        <div className="planetarium-context-menu__label">Coordinates</div>
        <div className="planetarium-context-menu__coords">
          <div>RA: {source.ra.toFixed(6)}&deg;</div>
          <div>DEC: {source.dec.toFixed(6)}&deg;</div>
        </div>
      </div>

      {hasAnyData && (
        <Button
          size="small"
          className="planetarium-context-menu__action"
          onClick={handleOpenInAstronomyManager}
        >
          Open in Astronomy Manager
        </Button>
      )}

      {telescopeConnected && (
        <>
          <Button
            size="small"
            className="planetarium-context-menu__action"
            onClick={handleSlewToPosition}
            disabled={slewDisabled}
            aria-disabled={slewDisabled}
          >
            Slew Telescope Here
          </Button>
          {slewDisabled && <InfoButton label="Why unavailable?" text={isSessionRunning ? 'A session is running or paused.' : availability.reason} />}
        </>
      )}
    </div>
  );
};
