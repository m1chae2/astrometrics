/**
 * @file DetectionsToggle.tsx
 * @description The "Detections" switch of the FITS viewer's header. While it is on, the viewer marks every
 * star the astrometry run's star finder detects on the image shown.
 */
import React from 'react';
import { Button } from '../components/Button';

/** Props for {@link DetectionsToggle}. */
export interface DetectionsToggleProps {
  /** True while the overlay is on. */
  enabled: boolean;
  /** Called with the new setting when the user presses the button. */
  onChange: (enabled: boolean) => void;
  /** True to dim the control, for example while no image is open. */
  disabled?: boolean;
}

/**
 * Shows the Detections switch for a viewer's header.
 *
 * @param props See {@link DetectionsToggleProps}.
 * @returns The button.
 */
export const DetectionsToggle: React.FC<DetectionsToggleProps> = ({ enabled, onChange, disabled = false }) => (
  <Button
    size="small"
    // Grey when off and blue when on, so it reads as a switch and not as another action button.
    variant={enabled ? 'default' : 'secondary'}
    pressed={enabled}
    disabled={disabled}
    onClick={() => onChange(!enabled)}
  >
    Detections
  </Button>
);
