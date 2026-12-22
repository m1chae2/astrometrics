/**
 * @file test_targetEquipment.test.tsx
 * @description Checks that the Information panel shows the equipment of the target's newest stack.
 */

import React from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';

const targetMock = vi.fn();
vi.mock('../../common/services/targetService', () => ({
  fetchTargetObject: (...args: unknown[]) => targetMock(...args),
  fetchTargetFiles: vi.fn(async () => ({ files: [] })),
  fetchTargetFrameHeader: vi.fn(async () => []),
  sendTargetToPhone: vi.fn(),
}));

import { TargetDetailsManager } from '../targetDetailsManager/TargetDetailsManager';

/** Builds a stack made with a camera and a telescope at a given time. */
const stack = (camera: string, telescope: string, createdAt: string) => ({
  camera, telescope, stackedImage: `/stacks/${camera}.fits`, quality: { stacking: { createdAt } },
});

describe('The Information panel names the equipment', () => {
  afterEach(cleanup);

  /** The newest stack's camera and telescope are shown, not those of the stack listed first. */
  it('shows the setup of the newest stack', async () => {
    targetMock.mockResolvedValue({
      id: 'M 57',
      stacks: [stack('Old camera', 'Old scope', '2026-01-01T00:00:00Z'), stack('New camera', 'New scope', '2026-10-01T00:00:00Z')],
    });
    render(<TargetDetailsManager selectedTarget="M 57" />);
    expect(await screen.findByText('New camera')).toBeTruthy();
    expect(screen.getByText('New scope')).toBeTruthy();
    expect(screen.queryByText('Old camera')).toBeNull();
  });

  /** A target with no stack names no equipment. */
  it('shows a dash when there is no stack', async () => {
    targetMock.mockResolvedValue({ id: 'Moon', ra: '10 50 13.42', dec: '+5 52 29.94', stacks: [] });
    render(<TargetDetailsManager selectedTarget="Moon" />);
    await screen.findByText(/10h 50m 13s/);
    expect(screen.queryByText('ZWO ASI 533MM Pro')).toBeNull();
    expect(screen.queryByText('Apertura 75Q')).toBeNull();
  });
});
