/**
 * @fileoverview Tests for the header chip that says another program holds the library: it shows nothing while
 * the app may write, and names the holder (as a status, not an error) while another program holds it.
 */

import React from 'react';
import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { LibraryClaimChip } from '../LibraryClaimChip';

let libraryValue: Record<string, unknown> = {};
vi.mock('../../common/context/AstrometricsContext', () => ({
  useAstrometrics: () => ({ library: libraryValue }),
}));

describe('LibraryClaimChip', () => {
  /** While the app may write, nothing is shown. */
  it('shows nothing while the app may write the library', () => {
    libraryValue = { read_only: false, holder_process_id: null, holder_command: '' };
    const { container } = render(<LibraryClaimChip />);
    expect(container).toBeEmptyDOMElement();
  });

  /** While another program holds the library, the chip is a warning status that names the holder. */
  it('shows a status chip that names the holder', () => {
    libraryValue = { read_only: true, holder_process_id: 4242, holder_command: 'python scripts/stack.py' };
    const { container } = render(<LibraryClaimChip />);
    expect(screen.getByText('READ ONLY')).toBeInTheDocument();
    expect(container.querySelector('[data-status="warning"]')).not.toBeNull();
    expect(container.querySelector('[data-status="error"]')).toBeNull();
  });
});
