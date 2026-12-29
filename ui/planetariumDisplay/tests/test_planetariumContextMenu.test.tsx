/**
 * @fileoverview Tests of the Planetarium context menu: "Slew Telescope Here"
 * is greyed, guarded and explained while the app may not command the mount or
 * the place is down, "Copy Coordinates" copies them, and a place in the empty
 * sky is named by its coordinates.
 */

import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen } from '@testing-library/react';

const slewTelescopeMock = vi.fn();
vi.mock('../../common/services/telescope/motionService', () => ({
  slewTelescope: (...args: unknown[]) => slewTelescopeMock(...args),
}));
vi.mock('../../common/services/backendApi', () => ({
  callBackend: vi.fn(async (method: string) => (method === 'observatory:safety_status'
    ? { delegation_policy: { capability_delegations: [{ capability: 'MOUNT_CONTROL', state: 'AUTHORITATIVE' }] } }
    : {})),
}));
const app = vi.hoisted(() => ({ isLocked: false }));
vi.mock('../../common/context/AstrometricsContext', () => ({
  useOptionalAstrometrics: () => ({ session: { controls_locked: app.isLocked } }),
}));

import { PlanetariumContextMenu } from '../components/PlanetariumContextMenu';
import { projectAltAz, unprojectAltAz } from '../utils/projectionMath';

const source = { id: 's1', name: 'Vega', ra: 279.2, dec: 38.8, has_spectra: false, has_photometry: false };

describe('PlanetariumContextMenu', () => {
  /** The slew item is disabled, aria-disabled and does nothing; the reason is reachable. */
  it('greys out Slew Telescope Here and gives the reason', () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <PlanetariumContextMenu
          source={source as never}
          x={0}
          y={0}
          observerLocation={null} telescopeConnected={true}
          onClose={() => undefined}
        />
      </QueryClientProvider>,
    );
    const slew = screen.getByRole('button', { name: 'Slew Telescope Here' }) as HTMLButtonElement;
    expect(slew.disabled).toBe(true);
    expect(slew.getAttribute('aria-disabled')).toBe('true');
    fireEvent.click(slew);
    expect(slewTelescopeMock).not.toHaveBeenCalled();
    expect(screen.getByRole('button', { name: 'Why unavailable?' })).toBeTruthy();
  });

  /** A running or paused session greys the slew, even when the app is in command. */
  it('greys out Slew Telescope Here while a session locks the controls', async () => {
    app.isLocked = true;
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <PlanetariumContextMenu source={source as never} x={0} y={0} observerLocation={null} telescopeConnected={true} onClose={() => undefined} />
      </QueryClientProvider>,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Why unavailable?' }));
    expect(screen.getByRole('note').textContent).toBe('A session is running or paused.');
    expect((screen.getByRole('button', { name: 'Slew Telescope Here' }) as HTMLButtonElement).disabled).toBe(true);
    app.isLocked = false;
  });

  /** Renders the menu of a place. */
  const show = (place: object, latitude: number, onClose = vi.fn()) => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <PlanetariumContextMenu
          source={{ ...source, ...place } as never} x={0} y={0} onClose={onClose}
          observerLocation={{ latitude, longitude: 0, elevation: 0 } as never} telescopeConnected={true}
        />
      </QueryClientProvider>,
    );
    return onClose;
  };

  /** At the poles the height is the declination, whatever the hour. */
  it('gives the height, and no slew to a place that is down', () => {
    show({}, 90);
    expect(screen.getByText('Altitude 39°')).toBeTruthy();
  });

  it('turns the slew off below the horizon', () => {
    show({}, -90);
    expect(screen.getByText('Altitude -39°')).toBeTruthy();
    expect((screen.getByRole('button', { name: 'Slew Telescope Here' }) as HTMLButtonElement).disabled).toBe(true);
  });

  it('names an empty place by its coordinates and copies them', () => {
    const writeText = vi.fn(async () => undefined);
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } });
    const onClose = show({ id: '', name: '', ra: 15, dec: 30 }, 90);
    expect(screen.getByRole('group', { name: '1h 0m 0.0s +30° 0\' 0.0"' })).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Copy Coordinates' }));
    expect(writeText).toHaveBeenCalledWith('1h 0m 0.0s +30° 0\' 0.0"');
    expect(onClose).toHaveBeenCalled();
    vi.unstubAllGlobals();
  });
});

describe('closing the menu', () => {
  /** A click anywhere else closes it, also where the click is stopped, and so does Escape. */
  it('closes on a click elsewhere and on Escape', () => {
    const onClose = vi.fn();
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <div data-testid="map" ref={(map) => { map?.addEventListener('mousedown', (event) => event.stopPropagation()); }} />
        <PlanetariumContextMenu source={source as never} x={0} y={0} observerLocation={null} telescopeConnected={true} onClose={onClose} />
      </QueryClientProvider>,
    );
    expect(document.documentElement.hasAttribute('data-menu-open')).toBe(true);
    fireEvent.mouseDown(screen.getByRole('button', { name: 'Copy Coordinates' }));
    expect(onClose).not.toHaveBeenCalled();
    fireEvent.mouseDown(screen.getByTestId('map'));
    expect(onClose).toHaveBeenCalledTimes(1);
    fireEvent.keyDown(document.body, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledTimes(2);
  });
});

describe('unprojectAltAz', () => {
  /** A point projected onto the map and back is the same place. */
  it.each([[45, 180, 60, 200], [10, 350, 25, 5], [80, 90, 88, 270]])('undoes the projection (%s, %s)', (centerAlt, centerAz, alt, az) => {
    const point = projectAltAz(alt, az, centerAlt, centerAz, 90, 1500, 900);
    const place = unprojectAltAz(point, centerAlt, centerAz, 90, 1500, 900);
    expect(place.alt).toBeCloseTo(alt, 6);
    expect(place.az).toBeCloseTo(az, 6);
  });
});
