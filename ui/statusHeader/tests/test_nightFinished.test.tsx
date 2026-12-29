/**
 * @fileoverview The header says "Finished" after a night that ended well, not "Not connected".
 */

import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

const app = vi.hoisted(() => ({ session: null as unknown }));
vi.mock('../../common/context/AstrometricsContext', () => ({
  useAstrometrics: () => ({ config: {}, telescope: null, activeJobs: [], session: app.session }),
}));
vi.mock('../../common/hooks/useToast', () => ({ useToast: () => ({ show: () => undefined }) }));
vi.mock('../hooks/useStatusData', () => ({
  useStatusData: () => ({
    telemetry: {}, connected: true, trackingStatus: 'Tracking', telescopeConnection: false,
    selectedMode: 'Planetarium', chooseMode: () => undefined,
  }),
}));

import { StatusHeader } from '../StatusHeader';

describe('the header after a night', () => {
  it.each([
    [{ state: 'done', failed: false }, 'Finished'],
    [{ state: 'done', failed: true }, 'Not connected'],
    [{ state: 'idle' }, 'Not connected'],
  ])('reads %o as %s', (session, word) => {
    app.session = session;
    render(<QueryClientProvider client={new QueryClient()}><StatusHeader /></QueryClientProvider>);
    expect(screen.getByText(word)).toBeInTheDocument();
  });
});
