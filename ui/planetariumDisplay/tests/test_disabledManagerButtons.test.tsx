/**
 * @fileoverview Tests that buttons which hand work to a display Settings has turned off are
 * hidden: the package buttons without the Observation Manager, and the Astronomy Manager
 * buttons without the Astronomy Manager.
 */

import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';

vi.mock('../../common/services/backendApi', () => ({
  // There is no package for tonight yet; every other call answers nothing.
  callBackend: vi.fn(async (method: string) => (method === 'plan:current_schedule' ? null : undefined)),
}));

let frontendConfig: Record<string, string> = {};
vi.mock('../../common/context/AstrometricsContext', () => ({
  useOptionalAstrometrics: () => ({ config: { Frontend: frontendConfig } }),
}));

import { ToastContext } from '../../common/hooks/useToast';
import { PlanetariumInfoCard } from '../components/PlanetariumInfoCard';
import { FramingPanel } from '../components/FramingPanel';
import type { PlanetariumSource } from '../../common/types/planetariumTypes';

const star = {
  id: 'S1', name: 'Vega', type: 'star', ra: 279.2, dec: 38.8, hasSpectra: true,
} as unknown as PlanetariumSource;

/**
 * Renders a component with a query client.
 * @param element The component to render.
 */
function renderWithClient(element: React.ReactElement): void {
  render(<QueryClientProvider client={new QueryClient()}>{wrapToast(element)}</QueryClientProvider>);
}

/**
 * Wraps an element in a fake toast context.
 * @param element The element to wrap.
 * @returns The wrapped element.
 */
function wrapToast(element: React.ReactElement): React.ReactElement {
  return <ToastContext.Provider value={{ show: vi.fn() }}>{element}</ToastContext.Provider>;
}

describe('buttons for a turned-off display', () => {
  /** With every display on, the info card shows both buttons. */
  it('shows the Add Observation and Astronomy Manager buttons by default', () => {
    frontendConfig = {};
    renderWithClient(<PlanetariumInfoCard source={star} observerLocation={null} onClose={vi.fn()} isLibraryTarget />);
    expect(screen.getByRole('button', { name: 'Add Observation' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'View in Astronomy Manager' })).toBeInTheDocument();
  });

  /** With the Observation Manager on, the Framing button shows. */
  it('shows Framing when the Observation Manager is on', () => {
    frontendConfig = {};
    renderWithClient(
      <PlanetariumInfoCard source={star} observerLocation={null} onClose={vi.fn()} isLibraryTarget onToggleFraming={vi.fn()} />,
    );
    expect(screen.getByRole('button', { name: 'Framing' })).toBeInTheDocument();
  });

  /** Turning off the Observation Manager hides the package and Framing buttons. */
  it('hides Add Observation and Framing when the Observation Manager is off', () => {
    frontendConfig = { enable_observation: 'false' };
    renderWithClient(
      <PlanetariumInfoCard source={star} observerLocation={null} onClose={vi.fn()} isLibraryTarget onToggleFraming={vi.fn()} />,
    );
    expect(screen.queryByRole('button', { name: 'Add Observation' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Framing' })).toBeNull();
    expect(screen.getByRole('button', { name: 'View in Astronomy Manager' })).toBeInTheDocument();
  });

  /** Turning off the Astronomy Manager hides its button but keeps the package button. */
  it('hides View in Astronomy Manager when the Astronomy Manager is off', () => {
    frontendConfig = { enable_astronomy: 'false' };
    renderWithClient(<PlanetariumInfoCard source={star} observerLocation={null} onClose={vi.fn()} isLibraryTarget />);
    expect(screen.queryByRole('button', { name: 'View in Astronomy Manager' })).toBeNull();
    expect(screen.getByRole('button', { name: 'Add Observation' })).toBeInTheDocument();
  });

  /** The framing panel's package button follows the Observation Manager too. */
  it('hides Send framing to observation when the Observation Manager is off', () => {
    const panel = (
      <FramingPanel targetName="M 31" center={{ ra: 10.6, dec: 41.2 }} onFramingPanelsChange={vi.fn()} isOpen onClose={vi.fn()} />
    );
    frontendConfig = {};
    const { unmount } = render(<QueryClientProvider client={new QueryClient()}>{wrapToast(panel)}</QueryClientProvider>);
    expect(screen.getByRole('button', { name: 'Send framing to observation' })).toBeInTheDocument();
    unmount();
    frontendConfig = { enable_observation: 'false' };
    renderWithClient(panel);
    expect(screen.queryByRole('button', { name: 'Send framing to observation' })).toBeNull();
  });
});
