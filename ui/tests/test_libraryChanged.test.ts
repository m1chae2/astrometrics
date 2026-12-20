/**
 * @fileoverview Tests for the `library:changed` handler: each kind of data marks the reads that show it as
 * old, and leaves the others alone.
 */

import { describe, it, expect } from 'vitest';
import { QueryClient } from '@tanstack/react-query';
import { handleLibraryChanged } from '../common/utils/libraryChanged';
import { renderHook, act } from '@testing-library/react';
import { useCatalogVersion } from '../common/utils/catalogVersionStore';

/** Builds a query client holding one fresh query for each key name. */
function clientWith(names: string[]): QueryClient {
  const client = new QueryClient();
  for (const name of names) client.setQueryData([name], 1);
  return client;
}

/** Lists the names of the queries that are marked old. */
function staleNames(client: QueryClient): string[] {
  return client
    .getQueryCache()
    .getAll()
    .filter((query) => query.state.isInvalidated)
    .map((query) => String(query.queryKey[0]))
    .sort();
}

const ALL = ['targetList', 'stackSummary', 'stackPictures', 'astronomyList', 'filteredStars', 'quality', 'observatory', 'other'];

describe('handleLibraryChanged', () => {
  /** A target write marks the target reads old and leaves stars, settings and others alone. */
  it('marks only the target reads for the targets domain', () => {
    const client = clientWith(ALL);
    handleLibraryChanged(client, { domain: 'targets', reason: 'target:update' });
    expect(staleNames(client)).toEqual(['stackPictures', 'stackSummary', 'targetList']);
  });

  /** A star write marks the star reads old and bumps the Planetarium's version. */
  it('marks the star reads and the sky version for the stars domain', () => {
    const client = clientWith(ALL);
    const version = renderHook(() => useCatalogVersion());
    const before = version.result.current;
    act(() => handleLibraryChanged(client, { domain: 'stars', reason: 'astronomy:save' }));
    expect(staleNames(client)).toEqual(['astronomyList', 'filteredStars']);
    expect(version.result.current).toBe(before + 1);
  });

  /** A setting write marks only the settings reads. */
  it('marks the settings reads for the settings domain', () => {
    const client = clientWith(ALL);
    handleLibraryChanged(client, { domain: 'settings', reason: 'system:save_config' });
    expect(staleNames(client)).toEqual(['observatory']);
  });

  /** A job that ended may have written anything, so every data read is marked old. */
  it('marks every data read when a job ended', () => {
    const client = clientWith(ALL);
    handleLibraryChanged(client, { domain: 'jobs', reason: 'job:ended' });
    expect(staleNames(client)).toEqual(['astronomyList', 'filteredStars', 'quality', 'stackPictures', 'stackSummary', 'targetList']);
  });

  /** An event without a payload is treated like a finished job. */
  it('treats a missing payload like a finished job', () => {
    const client = clientWith(ALL);
    handleLibraryChanged(client, undefined);
    expect(staleNames(client)).toContain('targetList');
    expect(staleNames(client)).not.toContain('observatory');
  });
});
