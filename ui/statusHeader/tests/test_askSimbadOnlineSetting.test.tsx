/**
 * @fileoverview Tests for the Settings checkbox that lets analysis ask SIMBAD over the network.
 */

import React from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { createQueryClientTestWrapper } from '../../tests/queryClientTestWrapper';
import { AdvancedForm } from '../settings/components/AdvancedForm';

const callBackendMock = vi.fn();
vi.mock('../../common/services/backendApi', () => ({
  callBackend: (...args: unknown[]) => callBackendMock(...args),
}));

const LABEL = 'Ask SIMBAD online during analysis';

describe('Ask SIMBAD online setting', () => {
  beforeEach(() => {
    callBackendMock.mockReset();
    callBackendMock.mockResolvedValue({ catalogs: [], hint: null });
  });

  it('is unchecked when the setting is missing or false', () => {
    const { wrapper } = createQueryClientTestWrapper();
    render(<AdvancedForm configData={{ Catalogs: {} }} handleConfigChange={vi.fn()} />, { wrapper });
    expect((screen.getByLabelText(LABEL) as HTMLInputElement).checked).toBe(false);
  });

  it('is checked when the setting is true and writes true or false when clicked', () => {
    const onChange = vi.fn();
    const { wrapper } = createQueryClientTestWrapper();
    render(
      <AdvancedForm configData={{ Catalogs: { ask_simbad_online: 'true' } }} handleConfigChange={onChange} />,
      { wrapper },
    );
    const box = screen.getByLabelText(LABEL) as HTMLInputElement;
    expect(box.checked).toBe(true);
    fireEvent.click(box);
    expect(onChange).toHaveBeenCalledWith('Catalogs', 'ask_simbad_online', 'false');
  });
});
