/**
 * @fileoverview Tests for the GUIDE item in the status header: the total RMS
 * from the newest sample, the dash for missing or stale data, and the accessible name.
 */

import React from 'react';
import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { StatusHeader } from '../StatusHeader';

vi.mock('../hooks/useStatusData', () => ({
  useStatusData: vi.fn(() => ({
    telemetry: { altitude: '-', azimuth: '-', temperature: '-', humidity: '-', ra: '-', dec: '-' },
    connected: true,
    tracking_status: 'Tracking',
    telescopeConnection: true,
    selectedMode: 'Image Viewer',
    chooseMode: vi.fn(),
  })),
}));

vi.mock('../hooks/useSettingsModal', () => ({
  useSettingsModal: vi.fn(() => ({ open: false, closing: false, handleOpen: vi.fn(), handleClose: vi.fn() })),
}));

vi.mock('../ObservatorySourceChip', () => ({ ObservatorySourceChip: () => null }));

vi.mock('../SettingsPanel', () => ({
  SettingsPanel: () => <div data-testid="settings-panel" />,
}));

vi.mock('../../common/context/AstrometricsContext', () => ({
  useAstrometrics: vi.fn(),
}));

import { useAstrometrics } from '../../common/context/AstrometricsContext';
import { useStatusData } from '../hooks/useStatusData';

/** Fixed "now" used by every test, as a Unix timestamp in seconds. */
const NOW_SECONDS = 1_800_000_000;

/**
 * Makes the mocked context return the telescope status the backend sent.
 *
 * @param status - The guiding fields of the status.
 */
function setGuiding(status: Record<string, unknown>): void {
  vi.mocked(useAstrometrics).mockReturnValue({ config: {}, telescope: status } as any);
}

/** The newest sample, which gives the RA and Dec split. */
const guidingHistory = [{ time: 1, rms_ra: 0.3, rms_dec: 0.4 }];

describe('StatusHeader guiding RMS', () => {
  /** The number is the backend's total, plain when good. */
  it('shows the total the backend sent', () => {
    setGuiding({ guiding_history: guidingHistory, guiding_rms_total: 0.5, guiding_level: 'good' });
    render(<StatusHeader />);
    const value = screen.getByTestId('guiding-rms-value');
    expect(value.textContent).toBe('0.50″');
    expect(value.className).not.toContain('--high');
    expect((value.parentElement as HTMLElement).getAttribute('aria-label')).toContain('RA 0.30″ · Dec 0.40″');
  });

  /** Yellow only when the backend says high. */
  it('marks a high error', () => {
    setGuiding({ guiding_history: guidingHistory, guiding_rms_total: 2.5, guiding_level: 'high' });
    render(<StatusHeader />);
    expect(screen.getByTestId('guiding-rms-value').className).toContain('header__telemetry-value--high');
  });

  /** No total means a dash, whatever old samples are still there. */
  it('shows a dash when the backend sends no total', () => {
    setGuiding({ guiding_history: guidingHistory, guiding_rms_total: null, guiding_level: null });
    render(<StatusHeader />);
    expect(screen.getByTestId('guiding-rms-value').textContent).toBe('—');
  });

  /** After the devices disconnect, the number goes and the header says why. */
  it('drops the number and says Not connected once the telescope disconnects', () => {
    vi.mocked(useStatusData).mockReturnValueOnce({
      telemetry: { altitude: '-', azimuth: '-', temperature: '-', humidity: '-', ra: '-', dec: '-' },
      connected: true,
      trackingStatus: 'Unknown',
      telescopeConnection: false,
      selectedMode: 'Image Viewer',
      chooseMode: vi.fn(),
    });
    setGuiding({ guiding_history: guidingHistory, guiding_rms_total: 0.5 });
    render(<StatusHeader />);
    expect(screen.getByTestId('guiding-rms-value').textContent).toBe('—');
    expect(screen.getByText('Not connected')).toBeTruthy();
    expect(screen.queryByText('Unknown')).toBeNull();
  });

  /** While the devices are connected after a switch-on, the backend's words stand there. */
  it('shows the words of the backend in place of Not connected', () => {
    vi.mocked(useStatusData).mockReturnValueOnce({
      telemetry: { altitude: '-', azimuth: '-', temperature: '-', humidity: '-', ra: '-', dec: '-' },
      connected: true,
      trackingStatus: 'Unknown',
      telescopeConnection: false,
      selectedMode: 'Image Viewer',
      chooseMode: vi.fn(),
    });
    setGuiding({ connection_note: 'Connecting' });
    render(<StatusHeader />);
    expect(screen.getByText('Connecting')).toBeTruthy();
    expect(screen.queryByText('Not connected')).toBeNull();
  });

  /** A guider that did not connect says so where the error would be. */
  it('shows the words about the guider in place of the dash', () => {
    setGuiding({ guiding_note: 'PHD2 not connected' });
    render(<StatusHeader />);
    const value = screen.getByTestId('guiding-rms-value');
    expect(value.textContent).toBe('PHD2 not connected');
    expect((value.parentElement as HTMLElement).getAttribute('aria-label')).toBe('Guiding RMS PHD2 not connected');
  });
});
