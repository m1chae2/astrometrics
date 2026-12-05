/**
 * @file test_sendToPhonePicture.test.tsx
 * @description Checks that Send to Phone names the picture on screen, by its FITS path.
 */

import React from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';

const sendTargetToPhoneMock = vi.fn(async () => ({ method: 'gsconnect', device: 'Pixel' }));
vi.mock('../../common/services/targetService', () => ({
  fetchTargetObject: vi.fn(async () => null),
  fetchTargetFiles: vi.fn(async () => ({ files: [] })),
  fetchTargetFrameHeader: vi.fn(async () => []),
  sendTargetToPhone: (...args: unknown[]) => (sendTargetToPhoneMock as (...a: unknown[]) => Promise<unknown>)(...args),
}));

import { TargetDetailsManager } from '../targetDetailsManager/TargetDetailsManager';

describe('Send to Phone picks the picture on screen', () => {
  afterEach(() => {
    cleanup();
    sendTargetToPhoneMock.mockClear();
  });

  /** The chosen picture's FITS path is handed over, so the backend sends the JPEG beside it. */
  it('sends the picture on screen', async () => {
    const picture = '/stacks/M 57/M_57_L_color_preview.fits';
    render(<TargetDetailsManager selectedTarget="M 57" picturePath={picture} />);
    fireEvent.click(screen.getByText('Send to Phone'));
    await waitFor(() => expect(sendTargetToPhoneMock).toHaveBeenCalledWith('M 57', picture));
  });

  /** With no picture named, the backend sends the target's newest. */
  it('names no picture when none is shown', async () => {
    render(<TargetDetailsManager selectedTarget="M 57" />);
    fireEvent.click(screen.getByText('Send to Phone'));
    await waitFor(() => expect(sendTargetToPhoneMock).toHaveBeenCalledWith('M 57', null));
  });
});
