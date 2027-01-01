/**
 * @file test_targetKind.test.tsx
 * @description Checks that the Information panel names the kind of object, as a row of its list.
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

describe('The Information panel names the kind of object', () => {
  afterEach(cleanup);

  /** The kind is a row of its own, with no link beside it. */
  it('shows the kind', async () => {
    targetMock.mockResolvedValue({ id: 'M 13', stacks: [], kind: 'Globular cluster' });
    render(<TargetDetailsManager selectedTarget="M 13" />);
    expect(await screen.findByText('Globular cluster')).toBeTruthy();
    expect(screen.getByText('Kind')).toBeTruthy();
    expect(screen.queryByRole('link')).toBeNull();
  });

  /** A target with no known type shows nothing new. */
  it('shows nothing when the kind is not known', async () => {
    targetMock.mockResolvedValue({ id: 'Jupiter', ra: '10 50 13.42', dec: '+5 52 29.94', stacks: [] });
    render(<TargetDetailsManager selectedTarget="Jupiter" />);
    await screen.findByText(/10h 50m 13s/);
    expect(screen.queryByText('Kind')).toBeNull();
  });
});
