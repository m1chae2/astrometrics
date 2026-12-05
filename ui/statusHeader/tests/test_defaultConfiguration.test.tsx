/**
 * @fileoverview Tests for the "Default configuration" setting: the picker lists the stored configurations,
 * shows the default one, and saves a new pick at once.
 */

import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import { DefaultConfigurationControl } from '../settings/components/DefaultConfigurationControl';

vi.mock('../../common/services/observatoryService', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../common/services/observatoryService')>()),
  listObservatoryConfigurations: vi.fn(),
  setDefaultObservatoryConfiguration: vi.fn(),
}));

import {
  listObservatoryConfigurations,
  setDefaultObservatoryConfiguration,
} from '../../common/services/observatoryService';

const CHOICES = {
  defaultId: 'zwo',
  configurations: [
    { id: 'zwo', name: 'ASI533 on Apertura', camera: 'ZWO ASI 533MM Pro', telescope: 'Apertura 75Q', focalLengthMm: 405 },
    { id: 'nikon', name: 'D5300 on Nikkor', camera: 'Nikon D5300', telescope: 'Nikkor 300mm', focalLengthMm: 300 },
  ],
};

describe('Default configuration', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(listObservatoryConfigurations).mockResolvedValue(CHOICES);
    vi.mocked(setDefaultObservatoryConfiguration).mockResolvedValue(true);
  });

  it('shows the default configuration as the picked one', async () => {
    render(<DefaultConfigurationControl />);
    expect(await screen.findByRole('button', { name: /Default configuration/ })).toBeTruthy();
    await waitFor(() => expect(screen.getByText('ASI533 on Apertura')).toBeTruthy());
  });

  it('saves the pick at once and reads the list again', async () => {
    render(<DefaultConfigurationControl />);
    const picker = await screen.findByRole('button', { name: /Default configuration/ });
    await waitFor(() => expect(picker).not.toBeDisabled());
    fireEvent.click(picker);
    fireEvent.click(await screen.findByText('D5300 on Nikkor'));
    await waitFor(() => expect(setDefaultObservatoryConfiguration).toHaveBeenCalledWith('nikon'));
    await waitFor(() => expect(listObservatoryConfigurations).toHaveBeenCalledTimes(2));
  });

  it('says so when the backend refuses the configuration', async () => {
    vi.mocked(setDefaultObservatoryConfiguration).mockResolvedValue(false);
    render(<DefaultConfigurationControl />);
    const picker = await screen.findByRole('button', { name: /Default configuration/ });
    await waitFor(() => expect(picker).not.toBeDisabled());
    fireEvent.click(picker);
    fireEvent.click(await screen.findByText('D5300 on Nikkor'));
    expect(await screen.findByRole('alert')).toBeTruthy();
  });
});
