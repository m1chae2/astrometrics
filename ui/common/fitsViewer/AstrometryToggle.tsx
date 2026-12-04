/**
 * @file AstrometryToggle.tsx
 * @description The "Astrometry" switch of the Image Viewer's header. While it is on, the viewer labels every
 * named star of the target's imaging stack, and marks the stars that have photometry. The switch is off and
 * says why when the target has no imaging stack. When the stack has no plate solution, that is shown as a
 * status chip next to the switch, not as an error.
 */
import React from 'react';
import { Button } from '../components/Button';
import { StatusChip } from '../components/StatusChip';

/** The tooltip of the switch while it is off. */
export const ASTROMETRY_TOGGLE_TOOLTIP =
  'Label the named stars of the stack on this picture. Stars with photometry are marked in gold, and a click opens the star in the Astronomy Manager.';

/** The tooltip of the switch while it is disabled for a target with no imaging stack. */
export const NO_STACK_TOOLTIP = 'This target has no imaging stack yet, so there are no stars to label.';

/** Props for {@link AstrometryToggle}. */
export interface AstrometryToggleProps {
  /** True while the overlay is on. */
  enabled: boolean;
  /** Called with the new setting when the user presses the button. */
  onChange: (enabled: boolean) => void;
  /** True to turn the control off, for example when the target has no imaging stack. */
  disabled?: boolean;
  /** Why the control is off. It is the tooltip while `disabled` is true. */
  disabledReason?: string;
  /** True while the names are being read or made. */
  loading?: boolean;
  /** The count line or the progress, added to the tooltip while the switch is on. */
  detail?: string | null;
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
  enabled, onChange, disabled = false, disabledReason = NO_STACK_TOOLTIP, loading = false, detail = null,
  noPlateSolution = false,
}) => {
  const base = loading ? 'Getting astrometry results' : enabled ? 'Hide the star labels' : ASTROMETRY_TOGGLE_TOOLTIP;
  const tooltip = disabled ? disabledReason : enabled && detail && !loading ? `${base}. ${detail}` : base;
  return (
    <>
      <Button
        size="small"
        // Grey when off and blue when on, so it reads as a switch and not as another action button.
        variant={enabled ? 'default' : 'secondary'}
        pressed={enabled}
        disabled={disabled}
        title={tooltip}
        onClick={() => onChange(!enabled)}
      >
        {loading ? 'Getting stars' : 'Astrometry'}
      </Button>
      {enabled && noPlateSolution && !disabled && (
        <StatusChip
          status="warning"
          label="No plate solution"
          title="This picture has no plate solution, so its stars cannot be named. Run astrometry on the stack."
        />
      )}
    </>
  );
};
