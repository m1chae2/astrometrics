/**
 * @file DisplayModeSelect.tsx
 * @description The "Display" control of the FITS viewer: a picker with two choices, Linear and Auto Stretch,
 * with the word "Display" before it unless the screen leaves it out.
 */
import React from 'react';
import { PopoverSelect } from '../components/PopoverSelect';
import './displayModeSelect.css';
import { DISPLAY_MODE_OPTIONS } from './displayMode';
import type { DisplayMode } from './displayMode';

/** Props for {@link DisplayModeSelect}. */
export interface DisplayModeSelectProps {
  /** The mode now in use. */
  mode: DisplayMode;
  /** Called with the mode the user picks. */
  onChange: (mode: DisplayMode) => void;
  /** True to dim the control, for example while no image is open. */
  disabled?: boolean;
  /** False to leave out the visible word "Display". The picker keeps it as its accessible name. */
  showLabel?: boolean;
}

/**
 * Shows the Display control for a viewer's header: the word "Display" (if wanted) and a picker of the two modes.
 *
 * @param props See {@link DisplayModeSelectProps}.
 * @returns The control.
 */
export const DisplayModeSelect: React.FC<DisplayModeSelectProps> = ({ mode, onChange, disabled = false, showLabel = true }) => (
  <>
    {showLabel && <span className="display-mode-select__label" aria-hidden="true">Display</span>}
    <PopoverSelect
      label="Display"
      size="compact"
      options={DISPLAY_MODE_OPTIONS.map((option) => ({ id: option.id, label: option.label }))}
      selectedId={mode}
      disabled={disabled}
      onSelect={(id) => {
        if (id === 'linear' || id === 'auto-stretch') onChange(id);
      }}
    />
  </>
);
