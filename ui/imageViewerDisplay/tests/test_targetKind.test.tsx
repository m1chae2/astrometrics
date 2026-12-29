/**
 * @file test_targetKind.test.tsx
 * @description Checks that the Information panel names the kind of object and links to the textbook.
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

  /** The link names the book's section and opens outside the app. */
  it('shows the kind and a link to its section', async () => {
    targetMock.mockResolvedValue({
      id: 'M 13', stacks: [], kind: 'Globular cluster',
      kind_link: { title: '22.2 Star Clusters', url: 'https://openstax.org/books/astronomy-2e/pages/22-2-star-clusters' },
    });
    render(<TargetDetailsManager selectedTarget="M 13" />);
    expect(await screen.findByText('Globular cluster')).toBeTruthy();
    const link = screen.getByRole('link', { name: 'Learn more: Astronomy 2e, 22.2 Star Clusters' });
    expect(link.getAttribute('href')).toBe('https://openstax.org/books/astronomy-2e/pages/22-2-star-clusters');
    expect(link.getAttribute('target')).toBe('_blank');
    expect(link.getAttribute('title')).toBeNull();
  });

  /** A kind the book does not explain is named without a link. */
  it('shows a kind without a link', async () => {
    targetMock.mockResolvedValue({ id: 'Star X', stacks: [], kind: 'Peculiar star', kind_link: null });
    render(<TargetDetailsManager selectedTarget="Star X" />);
    expect(await screen.findByText('Peculiar star')).toBeTruthy();
    expect(screen.queryByRole('link')).toBeNull();
  });

  /** A target with no known type shows nothing new. */
  it('shows nothing when the kind is not known', async () => {
    targetMock.mockResolvedValue({ id: 'Jupiter', ra: '10 50 13.42', dec: '+5 52 29.94', stacks: [] });
    render(<TargetDetailsManager selectedTarget="Jupiter" />);
    await screen.findByText(/10h 50m 13s/);
    expect(screen.queryByText('Kind:')).toBeNull();
    expect(screen.queryByRole('link')).toBeNull();
  });
});
