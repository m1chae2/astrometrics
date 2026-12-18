/**
 * @file AstrometryToggle.tsx
 * @description The "Astrometry" switch of the Image Viewer's header. While it is on, the viewer labels every
 * named star of the target's imaging stack, marks the stars that have photometry, and outlines and names the
 * galaxies and nebulae seen in the picture. The switch is off and
 * says why when the target has no imaging stack. When the stack has no plate solution, that is shown as a
 * status chip next to the switch, not as an error.
 */
import React from 'react';
import { Button } from '../components/Button';
import { StatusChip } from '../components/StatusChip';

/** The reason shown for a target with no imaging stack (kept for callers; the switch shows no tooltip). */
export const NO_STACK_TOOLTIP = 'No imaging stack yet.';

/** Props for {@link AstrometryToggle}. */
export interface AstrometryToggleProps {
  /** True while the overlay is on. */
  enabled: boolean;
  /** Called with the new setting when the user presses the button. */
  onChange: (enabled: boolean) => void;
  /** True to turn the control off, for example when the target has no imaging stack. */
  disabled?: boolean;
  /** True while the names are being read or made. */
  loading?: boolean;
  /** True when the stack has no plate solution: a status chip is shown beside the switch. */
  noPlateSolution?: boolean;
}

/**
 * Shows the Astrometry switch for a viewer's header.
 *
 * @param props See {@link AstrometryToggleProps}.
 * @returns The button, and a status chip when the stack has no plate solution.
 */
export const AstrometryToggle: React.FC<AstrometryToggleProps> = ({
  enabled, onChange, disabled = false, loading = false,
  noPlateSolution = false,
}) => {
  return (
    <>
      <Button
        size="small"
        // Grey when off and blue when on, so it reads as a switch and not as another action button.
        variant={enabled ? 'default' : 'secondary'}
        pressed={enabled}
        disabled={disabled}
        onClick={() => onChange(!enabled)}
      >
        {loading ? 'Getting stars' : 'Astrometry'}
      </Button>
      {enabled && noPlateSolution && !disabled && (
        <StatusChip
          status="warning"
          label="No plate solution"
        />
      )}
    </>
  );
};
