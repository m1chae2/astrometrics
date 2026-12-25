/**
 * @fileoverview Tests of the Planetarium planning actions: "Plan this target" and "Add to Tonight"
 * on the info card and "Send framing to observation" in the framing panel, with `callBackend` mocked.
 */

import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { BackendError } from '../../common/services/backendError';
import { ToastContext } from '../../common/hooks/useToast';

const callBackendMock = vi.fn();
vi.mock('../../common/services/backendApi', () => ({
  callBackend: (...args: unknown[]) => callBackendMock(...args),
}));

import { PlanetariumInfoCard } from '../components/PlanetariumInfoCard';
import { FramingPanel } from '../components/FramingPanel';
import type { PlanetariumSource } from '../../common/types/planetariumTypes';

const toastShow = vi.fn();

const source = { id: 'M31', name: 'M 31', type: 'target', ra: 10.68, dec: 41.27 } as unknown as PlanetariumSource;

const panelReply = [
  { row: 0, col: 0, ra_str: '', dec_str: '', ra_deg: 10.6, dec_deg: 41.2, panel_id: 'P0_0', rotation_deg: 0 },
];

/**
 * Sets what the fake backend answers.
 * @param options The waiting observations of the target, the create and edit outcomes, the targets
 *   that tonight's package holds, and the refusal of adding to tonight.
 */
function setBackend(
  options: { waiting?: unknown[]; createError?: Error; editError?: Error; tonight?: string[]; addError?: Error } = {},
): void {
  const held = (options.tonight ?? []).map((target, index) => ({ id: `held-${index}`, target_id: target }));
  callBackendMock.mockImplementation(async (method: string) => {
    if (method === 'plan:current_package') return held.length ? { id: 'pkg', observations: held } : null;
    if (method === 'plan:add_to_tonight') {
      if (options.addError) throw options.addError;
      return { id: 'pkg', observations: [...held, { id: 'added', target_id: 'M31' }] };
    }
    if (method === 'mosaic:preview') return panelReply;
    if (method === 'plan:list_observations') return options.waiting ?? [];
    if (method === 'plan:create_observation') {
      if (options.createError) throw options.createError;
      return { id: 'new-one', status: 'planned', revision: 0 };
    }
    if (method === 'plan:edit_observation') {
      if (options.editError) throw options.editError;
      return { id: 'p1', revision: 8 };
    }
    return undefined;
  });
}

/**
 * Wraps a component in the query client and a fake toast context.
 * @param element The component to render.
 * @returns The user-event handle.
 */
function renderWithProviders(element: React.ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <ToastContext.Provider value={{ show: toastShow }}>{element}</ToastContext.Provider>
    </QueryClientProvider>,
  );
  return userEvent.setup();
}

/**
 * Names the calls made to one backend method.
 * @param method The method name.
 * @returns The argument lists of those calls.
 */
function callsTo(method: string): unknown[][] {
  return callBackendMock.mock.calls.filter(([name]) => name === method);
}

beforeEach(() => {
  callBackendMock.mockReset();
  toastShow.mockReset();
});

describe('Plan this target', () => {
  /** A planned target gets a toast and no second plan. */
  it('does not create a duplicate when the target is planned', async () => {
    setBackend({ waiting: [{ id: 'p2', status: 'planned' }] });
    const user = renderWithProviders(
      <PlanetariumInfoCard source={source} observerLocation={null} onClose={vi.fn()} isLibraryTarget />,
    );
    await user.click(screen.getByRole('button', { name: 'Plan this target' }));
    await waitFor(() => expect(toastShow).toHaveBeenCalledWith('M 31 is planned already', 'info'));
    expect(callsTo('plan:create_observation')).toHaveLength(0);
  });

  /** A target that is only suggested is also not duplicated. */
  it('treats a suggestion as existing', async () => {
    setBackend({ waiting: [{ id: 'p1', status: 'suggested' }] });
    const user = renderWithProviders(
      <PlanetariumInfoCard source={source} observerLocation={null} onClose={vi.fn()} isLibraryTarget />,
    );
    await user.click(screen.getByRole('button', { name: 'Plan this target' }));
    await waitFor(() => expect(toastShow).toHaveBeenCalledWith('M 31 is suggested already', 'info'));
    expect(callsTo('plan:create_observation')).toHaveLength(0);
  });

  /** No plan: the target is planned and the toast says so. */
  it('plans the target when it has no plan', async () => {
    setBackend();
    const user = renderWithProviders(
      <PlanetariumInfoCard source={source} observerLocation={null} onClose={vi.fn()} isLibraryTarget />,
    );
    await user.click(screen.getByRole('button', { name: 'Plan this target' }));
    await waitFor(() => expect(toastShow).toHaveBeenCalledWith('Planned M 31', 'success'));
    // A library target is sent by its id, not by the name shown.
    expect(callsTo('plan:create_observation')[0][1]).toEqual({ target: 'M31' });
  });

  /** A target outside the library is added from the catalog and the toast says so. */
  it('says the target became a library target', async () => {
    setBackend();
    const user = renderWithProviders(
      <PlanetariumInfoCard source={source} observerLocation={null} onClose={vi.fn()} />,
    );
    await user.click(screen.getByRole('button', { name: 'Plan this target' }));
    await waitFor(() =>
      expect(toastShow).toHaveBeenCalledWith('M 31 is now a library target and is planned', 'success'));
  });

  /** A target the catalog does not know gives a visible alert. */
  it('shows an alert when the catalog does not know the target', async () => {
    setBackend({ createError: new BackendError({ code: 'not_found', message: 'No catalog entry for M 31.' }) });
    const user = renderWithProviders(
      <PlanetariumInfoCard source={source} observerLocation={null} onClose={vi.fn()} />,
    );
    await user.click(screen.getByRole('button', { name: 'Plan this target' }));
    const alert = await screen.findByRole('alert');
    expect(alert.textContent).toContain('No catalog entry for M 31.');
    expect(toastShow).not.toHaveBeenCalled();
  });
});

describe('Add to Tonight', () => {
  /**
   * Renders the card of a library target.
   * @param card The object shown. Defaults to M 31.
   * @returns The user-event handle.
   */
  function renderCard(card: PlanetariumSource = source) {
    return renderWithProviders(
      <PlanetariumInfoCard source={card} observerLocation={null} onClose={vi.fn()} isLibraryTarget />,
    );
  }

  /** A waiting plan is added as it is, and the button then reads "In Tonight". */
  it('adds the planned observation', async () => {
    setBackend({ waiting: [{ id: 'p2', status: 'planned' }], tonight: ['M 45'] });
    const user = renderCard();
    await user.click(screen.getByRole('button', { name: 'Add to Tonight' }));
    await waitFor(() => expect(toastShow).toHaveBeenCalledWith('Added M 31 to tonight (2 targets)', 'success'));
    expect(callsTo('plan:add_to_tonight').map((call) => call[1])).toEqual([{ observation_id: 'p2' }]);
    expect(callsTo('plan:create_observation')).toHaveLength(0);
    expect(await screen.findByRole('button', { name: 'In Tonight' })).toBeTruthy();
  });

  /** With no plan, one is made first and then added. */
  it('creates the observation when there is none', async () => {
    setBackend();
    const user = renderCard();
    await user.click(screen.getByRole('button', { name: 'Add to Tonight' }));
    await waitFor(() => expect(toastShow).toHaveBeenCalledWith('Added M 31 to tonight (1 target)', 'success'));
    expect(callsTo('plan:create_observation')[0][1]).toEqual({ target: 'M31' });
    expect(callsTo('plan:add_to_tonight')[0][1]).toEqual({ observation_id: 'new-one' });
  });

  /** A target shown under its common name is found by its library id and left alone. */
  it('reads "In Tonight" and does nothing when the target is there', async () => {
    setBackend({ tonight: ['M 13'] });
    const cluster = { ...source, id: 'M13', name: 'Hercules Globular Cluster' } as PlanetariumSource;
    const user = renderCard(cluster);
    const button = await screen.findByRole('button', { name: 'In Tonight' });
    expect((button as HTMLButtonElement).disabled).toBe(true);
    await user.click(button);
    expect(callsTo('plan:add_to_tonight')).toHaveLength(0);
    expect(callsTo('plan:create_observation')).toHaveLength(0);
  });

  /** A second click while the first is running adds nothing more. */
  it('adds once on a double click', async () => {
    setBackend({ waiting: [{ id: 'p2', status: 'planned' }] });
    const user = renderCard();
    await user.dblClick(screen.getByRole('button', { name: 'Add to Tonight' }));
    await waitFor(() => expect(toastShow).toHaveBeenCalled());
    expect(callsTo('plan:add_to_tonight')).toHaveLength(1);
  });

  /** A refusal stays on the card as an alert. */
  it('shows the refusal', async () => {
    setBackend({ addError: new BackendError({ code: 'invalid_argument', message: 'Gain 100 only.' }) });
    const user = renderCard();
    await user.click(screen.getByRole('button', { name: 'Add to Tonight' }));
    const alert = await screen.findByRole('alert');
    expect(alert.textContent).toContain('Could not add M 31 to tonight: Gain 100 only.');
    expect(toastShow).not.toHaveBeenCalled();
  });
});

describe('Send framing to observation', () => {
  /**
   * Opens the framing panel for M 81 and waits for its panels.
   * @returns The user-event handle.
   */
  async function openPanel() {
    const user = renderWithProviders(
      <FramingPanel targetName="M 81" center={{ ra: 148.9, dec: 69.1 }} onFramingPanelsChange={vi.fn()} isOpen onClose={vi.fn()} />,
    );
    await screen.findByText('P0_0');
    return user;
  }

  /** The framing goes to the plan with its revision. */
  it('writes the framing with expected_revision', async () => {
    setBackend({ waiting: [{ id: 'p1', status: 'planned', revision: 7 }] });
    const user = await openPanel();
    await user.click(screen.getByRole('button', { name: 'Send framing to observation' }));
    await waitFor(() => expect(toastShow).toHaveBeenCalled());
    expect(callsTo('plan:edit_observation')[0][1]).toMatchObject({
      observation_id: 'p1',
      expected_revision: 7,
      framing: { centerRaDeg: 148.9, centerDecDeg: 69.1, rotationDeg: 0, panels: panelReply },
    });
    expect(callsTo('plan:create_observation')).toHaveLength(0);
  });

  /** A target with no plan is planned first, then gets the framing. */
  it('plans the target first when it has no plan', async () => {
    setBackend();
    const user = await openPanel();
    await user.click(screen.getByRole('button', { name: 'Send framing to observation' }));
    await waitFor(() => expect(callsTo('plan:edit_observation')).toHaveLength(1));
    expect(callsTo('plan:create_observation')).toHaveLength(1);
    expect(callsTo('plan:edit_observation')[0][1]).toMatchObject({ observation_id: 'new-one', expected_revision: 0 });
  });

  /** A revision conflict is a visible alert that can be dismissed. */
  it('shows an alert on a revision conflict', async () => {
    setBackend({
      waiting: [{ id: 'p1', status: 'planned', revision: 7 }],
      editError: new BackendError({ code: 'conflict', message: 'Stale revision.' }),
    });
    const user = await openPanel();
    await user.click(screen.getByRole('button', { name: 'Send framing to observation' }));
    const alert = await screen.findByRole('alert');
    expect(alert.textContent).toContain('changed in another window');
    await user.click(screen.getByRole('button', { name: 'Dismiss' }));
    expect(screen.queryByRole('alert')).toBeNull();
  });
});

describe('Framing on the info card', () => {
  /** The card of the selected object holds the Framing button, which opens and closes framing for it. */
  it('shows a Framing button that toggles the framing panel', async () => {
    setBackend();
    const onToggleFraming = vi.fn();
    const user = renderWithProviders(
      <PlanetariumInfoCard source={source} observerLocation={null} onClose={vi.fn()} onToggleFraming={onToggleFraming} />,
    );
    const framing = screen.getByRole('button', { name: 'Framing' });
    expect(framing.getAttribute('aria-expanded')).toBe('false');
    // The same shared Button and variant as the card's other secondary action.
    expect(framing.className).toContain('btn--secondary');
    await user.click(framing);
    expect(onToggleFraming).toHaveBeenCalledTimes(1);
  });

  /** All of a star's actions are in one container, in order, the same size, with no own margins. */
  it('keeps every action in one evenly spaced container', () => {
    setBackend();
    const star = { ...source, type: 'star', hasSpectra: true, hasPhotometry: false } as unknown as PlanetariumSource;
    renderWithProviders(
      <PlanetariumInfoCard source={star} observerLocation={null} onClose={vi.fn()} onToggleFraming={vi.fn()} />,
    );
    const actions = screen.getByTestId('planetarium-info-card-actions');
    const buttons = Array.from(actions.querySelectorAll('button'));
    expect(buttons.map((button) => button.textContent)).toEqual([
      'Plan this target', 'Add to Tonight', 'Framing', 'View in Astronomy Manager',
    ]);
    for (const button of buttons) {
      expect(button.className).toContain('btn--full-width');
      expect(button.className).not.toMatch(/planetarium-info-card__/);
    }
  });

  /** With framing open the card keeps its details and actions; framing extends below it. */
  it('keeps its details while framing is open', async () => {
    setBackend();
    const user = renderWithProviders(
      <PlanetariumInfoCard source={source} observerLocation={null} onClose={vi.fn()} onToggleFraming={vi.fn()} isFramingOpen />,
    );
    await user.click(screen.getByRole('button', { name: 'Details' }));
    expect(screen.getByText('RA/Dec (Dec)')).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Framing' }).getAttribute('aria-expanded')).toBe('true');
  });

  /** Before the backend answers, Alt/Az and hour angle are worked out at once; rise and set show a loading bar. */
  it('shows the sky position at once and a loading bar for rise and set', async () => {
    setBackend();
    const star = { id: 'Schedar', name: 'Schedar', type: 'star', ra: 10.13, dec: 56.54, hasSpectra: false, hasPhotometry: false } as unknown as PlanetariumSource;
    const user = renderWithProviders(
      <PlanetariumInfoCard
        source={star}
        observerLocation={{ latitude: 40.0, longitude: -105.0, elevation: 1500 }}
        onClose={vi.fn()}
        atTime={new Date('2026-11-25T04:00:00Z')}
        visibilityPending
      />,
    );
    expect(screen.getByText('Working out when it is up')).toBeTruthy();
    await user.click(screen.getByRole('button', { name: 'Details' }));
    const altAzRow = screen.getByText('Alt/Az').closest('tr') as HTMLElement;
    expect(altAzRow.textContent).not.toContain('--');
    const hourAngleRow = screen.getByText('Hour Angle').closest('tr') as HTMLElement;
    expect(hourAngleRow.textContent).not.toContain('--');
    expect(screen.getByText('Working out rise and set')).toBeTruthy();
  });

  /** Without a framing handler the card shows no Framing button. */
  it('shows no Framing button without a handler', () => {
    setBackend();
    renderWithProviders(<PlanetariumInfoCard source={source} observerLocation={null} onClose={vi.fn()} />);
    expect(screen.queryByRole('button', { name: 'Framing' })).toBeNull();
  });
});
