/**
 * @file test_sendToPhonePicture.test.tsx
 * @description Checks that Send to Phone names the picture on screen: color in the Color view,
 * black and white otherwise.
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

  /** In the Color view the color picture is named. */
  it('sends the color picture in the Color view', async () => {
    render(<TargetDetailsManager selectedTarget="M 57" pictureShown="color" />);
    fireEvent.click(screen.getByText('Send to Phone'));
    await waitFor(() => expect(sendTargetToPhoneMock).toHaveBeenCalledWith('M 57', 'color'));
  });

  /** Without a choice the black-and-white picture is named. */
  it('sends the black-and-white picture otherwise', async () => {
    render(<TargetDetailsManager selectedTarget="M 57" />);
    fireEvent.click(screen.getByText('Send to Phone'));
    await waitFor(() => expect(sendTargetToPhoneMock).toHaveBeenCalledWith('M 57', 'mono'));
  });
});
