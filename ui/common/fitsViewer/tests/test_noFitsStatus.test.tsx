/**
 * @file test_noFitsStatus.test.tsx
 * @description Checks the viewer's plain status when a target has no FITS picture: a text line,
 * not an error and not a picture.
 */

import React from 'react';
import { afterEach, describe, expect, it } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { ImageViewer } from '../imageViewer/ImageViewer';

describe('viewer with no FITS picture', () => {
  afterEach(cleanup);

  /** A selected target with no picture, no error and no loading shows the status line. */
  it('says there is no FITS picture for the target yet', () => {
    render(<ImageViewer imageUrl={null} imageBlob={null} loading={false} error={null} selectedTarget="M 57" />);
    expect(screen.getByText('No FITS picture for this target yet')).toBeTruthy();
    expect(screen.queryByRole('alert')).toBeNull();
    expect(screen.queryByRole('img')).toBeNull();
  });
});
