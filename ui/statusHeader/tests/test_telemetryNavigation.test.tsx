/**
 * @fileoverview Tests for the status header's telemetry strip used as navigation.
 * The strip opens the Observatory Manager. Inside the Observatory Manager only the
 * Target item is clickable, and it opens the Observation Manager with that target.
 */

import React from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { StatusHeader } from '../StatusHeader';

const chooseMode = vi.fn();
const setSelectedTarget = vi.fn();
const setPendingTarget = vi.fn();
let selectedMode = 'Image Processing';
let targetName: string | undefined = 'M 31';

vi.mock('../hooks/useStatusData', () => ({
  useStatusData: () => ({
    telemetry: { altitude: '-', azimuth: '-', temperature: '-', humidity: '-', ra: '-', dec: '-' },
    connected: true,
    tracking_status: 'Tracking',
    telescopeConnection: true,
    selectedMode,
    chooseMode,
  }),
}));

vi.mock('../hooks/useSettingsModal', () => ({
  useSettingsModal: () => ({ open: false, closing: false, handleOpen: vi.fn(), handleClose: vi.fn() }),
}));

vi.mock('../../common/context/AstrometricsContext', () => ({
  useAstrometrics: () => ({ config: {}, telescope: { target_name: targetName } }),
}));

vi.mock('../../common/context/TargetContext', () => ({
  useOptionalTargetContext: () => ({ setSelectedTarget, setPendingTarget }),
}));

vi.mock('../ObservatorySourceChip', () => ({ ObservatorySourceChip: () => null }));

vi.mock('../SettingsPanel', () => ({
  SettingsPanel: () => <div data-testid="settings-panel" />,
}));

describe('StatusHeader telemetry navigation', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    selectedMode = 'Image Processing';
    targetName = 'M 31';
  });

  /** Clicking the strip outside the Observatory Manager opens the Observatory Manager. */
  it('opens the Observatory Manager when the strip is clicked', () => {
    render(<StatusHeader />);
    fireEvent.click(screen.getByRole('button', { name: 'Open Observatory Manager' }));
    expect(chooseMode).toHaveBeenCalledWith('Observatory Manager');
  });

  /** In Image Processing the Target item is part of the strip, not a separate button. */
  it('has no separate Target button outside the Observatory Manager', () => {
    render(<StatusHeader />);
    expect(screen.queryByRole('button', { name: /in Observation Manager/ })).toBeNull();
  });

  /** In the Observatory Manager the Target item opens the Observation Manager. */
  it('opens the Observation Manager from the Observatory Manager', () => {
    selectedMode = 'Observatory Manager';
    render(<StatusHeader />);
    fireEvent.click(screen.getByRole('button', { name: 'Open M 31 in Observation Manager' }));
    expect(setSelectedTarget).toHaveBeenCalledWith('M 31');
    expect(setPendingTarget).toHaveBeenCalledWith('M 31');
    expect(chooseMode).toHaveBeenCalledWith('Observation Manager');
  });

  /** In the Observatory Manager the rest of the strip is not clickable. */
  it('does nothing elsewhere on the strip in the Observatory Manager', () => {
    selectedMode = 'Observatory Manager';
    render(<StatusHeader />);
    expect(screen.queryByRole('button', { name: 'Open Observatory Manager' })).toBeNull();
    expect(chooseMode).not.toHaveBeenCalled();
  });

  /** The Enter key on the focused button does the same as a click. */
  it('responds to the Enter key', async () => {
    selectedMode = 'Observatory Manager';
    render(<StatusHeader />);
    screen.getByRole('button', { name: 'Open M 31 in Observation Manager' }).focus();
    await userEvent.keyboard('{Enter}');
    expect(chooseMode).toHaveBeenCalledWith('Observation Manager');
  });

  /** Without a known target there is no Target button. */
  it('has no Target button when no target is known', () => {
    selectedMode = 'Observatory Manager';
    targetName = undefined;
    render(<StatusHeader />);
    expect(screen.queryByRole('button', { name: /in Observation Manager/ })).toBeNull();
  });
});
