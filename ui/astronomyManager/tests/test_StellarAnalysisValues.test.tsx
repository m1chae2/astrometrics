/**
 * @file test_StellarAnalysisValues.test.tsx
 * @description Unit tests for the values the Stellar Analysis panel shows from the star's new records: the measured
 * type with its 68% range and class likelihood, the notes on a type, the reason when there is no type, the redshift, the table of tested
 * lines, the catalog values shown for comparison, and the variability of each setup.
 */

import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { render as baseRender, screen, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { StellarAnalysisDetails } from '../components/StellarAnalysisDetails';
import { TargetProvider } from '../../common/context/TargetContext';

vi.mock('../../common/services/backendApi', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../common/services/backendApi')>()),
  callBackend: () => Promise.resolve([]),
}));

/**
 * Renders inside a fresh query client and target provider, as the app does.
 * @param ui The element to render.
 * @returns The render result.
 */
function render(ui: React.ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return baseRender(
    <QueryClientProvider client={client}>
      <TargetProvider>{ui}</TargetProvider>
    </QueryClientProvider>
  );
}

/** One tested line with every value the library can give. */
const detectedLine = {
  name: 'Hydrogen Balmer series (H-alpha)',
  restWavelength: 6563,
  lineType: 'absorption',
  measuredWavelength: 6561,
  depth: 0.2,
  depthLower: 0.15,
  depthUpper: 0.26,
  equivalentWidth: 3.24,
  equivalentWidthErr: 0.51,
  significance: 4.3,
  pValue: 0.002,
  verdict: 'detected',
  blendedWith: null,
};

describe('StellarAnalysisDetails values from the new records', () => {
  /** The type, its 68% range and the class likelihood are shown, with no match percentage. */
  it('shows the measured type with its range and class likelihood', () => {
    render(
      <StellarAnalysisDetails
        astronomyData={{
          id: 'Vega',
          spectralType: 'A0V',
          spectroscopy: {
            selfDeterminedSpectralType: 'A5',
            spectralTypeRange: ['A2', 'F0'],
            classProbability: 0.93,
            features: [],
          },
        }}
      />
    );

    expect(screen.getByText('Stellar Classification')).toBeInTheDocument();
    expect(screen.getByText('A to F')).toBeInTheDocument();
    expect(screen.getByText('93%')).toBeInTheDocument();
    expect(screen.queryByText(/% off/)).toBeNull();
  });

  /** A detected line shows its depth with its range, equivalent width, significance and p-value. */
  it('lists a detected line with its depth range, equivalent width, significance and p-value', () => {
    render(
      <StellarAnalysisDetails
        astronomyData={{ id: 'Vega', spectroscopy: { selfDeterminedSpectralType: '', features: [detectedLine] } }}
      />
    );

    const row = screen.getByText('H-alpha').closest('tr') as HTMLElement;
    expect(within(row).getByText('Detected')).toBeInTheDocument();
    expect(within(row).getByText('6563 Å')).toBeInTheDocument();
    expect(within(row).getByText('6561 Å')).toBeInTheDocument();
    expect(within(row).getByText('20% (15–26%)')).toBeInTheDocument();
    expect(within(row).getByText('3.2 ± 0.5 Å')).toBeInTheDocument();
    expect(within(row).getByText('4.3σ')).toBeInTheDocument();
    expect(within(row).getByText('0.2%')).toBeInTheDocument();
  });

  /** Not-measurable and nebula-light lines get a row of their own; not-seen lines are folded away. */
  it('lists not-measurable and nebula-light lines and folds away the lines not seen', () => {
    const features = [
      { ...detectedLine, name: 'Sodium D doublet', verdict: 'not_measurable', depth: null, significance: null },
      { ...detectedLine, name: 'Oxygen III', lineType: 'emission', verdict: 'nebula_light', blendedWith: 'sky bands (nebula light)' },
      { ...detectedLine, name: 'Magnesium b triplet', verdict: 'not_seen' },
    ];
    render(<StellarAnalysisDetails astronomyData={{ id: 'Vega', spectroscopy: { features } }} />);

    expect(screen.getByText('Not measurable')).toBeInTheDocument();
    expect(screen.getByText('Nebula light')).toBeInTheDocument();
    expect(screen.queryByText('Mg b')).toBeNull();
  });

  /** A type with no range, likelihood or reddening yet leaves those rows out. */
  it('leaves out a range, likelihood and reddening not yet measured', () => {
    render(
      <StellarAnalysisDetails
        astronomyData={{
          id: 'Vega',
          spectroscopy: { selfDeterminedSpectralType: 'A1', spectralTypeRange: null, classProbability: null, features: [] },
        }}
      />
    );

    expect(screen.getByText('Type:')).toBeInTheDocument();
    expect(screen.queryByText('68% range:')).toBeNull();
    expect(screen.queryByText('Class likelihood:')).toBeNull();
    expect(screen.queryByText('Reddening:')).toBeNull();
    expect(screen.queryByText('Redshift:')).toBeNull();
  });

  /** A typed star shows the library's notes on its type in a Notes row. */
  it('shows the notes on a measured type', () => {
    const note = 'Type measured on the observed spectrum with interstellar dust not removed.';
    render(
      <StellarAnalysisDetails
        astronomyData={{
          id: 'Reddened',
          spectroscopy: { selfDeterminedSpectralType: 'B5', selfDeterminedSpectralTypeNote: note, features: [] },
        }}
      />
    );

    expect(screen.getByText('Notes:')).toBeInTheDocument();
    expect(screen.getByText(note)).toBeInTheDocument();
    expect(screen.queryByText('Reason:')).toBeNull();
  });

  /** A typed star with no note leaves the Notes row out. */
  it('leaves out the Notes row when a type has no note', () => {
    render(
      <StellarAnalysisDetails
        astronomyData={{ id: 'Vega', spectroscopy: { selfDeterminedSpectralType: 'A1', features: [] } }}
      />
    );

    expect(screen.queryByText('Notes:')).toBeNull();
  });

  /** A spectrum with no type says why, instead of hiding the classification. */
  it('shows the reason when a spectrum has no type', () => {
    render(
      <StellarAnalysisDetails
        astronomyData={{
          id: 'Faint',
          hasSpectra: true,
          spectroscopy: {
            selfDeterminedSpectralType: '',
            selfDeterminedSpectralTypeNote: 'The spectrum is too faint to classify.',
            wavelengthsAngstrom: [4000, 5000],
            features: [],
          },
        }}
      />
    );

    expect(screen.getByText('Stellar Classification')).toBeInTheDocument();
    expect(screen.getByText('None')).toBeInTheDocument();
    expect(screen.getByText('The spectrum is too faint to classify.')).toBeInTheDocument();
  });

  /** A glowing-gas source shows its redshift with its error bar. */
  it('shows the redshift of an emission-line source', () => {
    render(
      <StellarAnalysisDetails
        astronomyData={{
          id: 'Quasar',
          spectroscopy: { isEmissionLineSource: true, redshift: 0.1583, redshiftErr: 0.0012, features: [] },
        }}
      />
    );

    expect(screen.getByText('Glowing Gas')).toBeInTheDocument();
    expect(screen.getByText('0.1583 ± 0.0012')).toBeInTheDocument();
  });

  /** The catalog type and reddening sit beside ours, labeled as catalog values, with the comparison's notes. */
  it('shows the catalog type and reddening beside the measured ones', () => {
    render(
      <StellarAnalysisDetails
        astronomyData={{
          id: 'Vega',
          spectralType: 'A0V',
          catalogReddeningEbv: 0.02,
          catalogSource: 'IAU WGSN + Skiff B/mk',
          spectroscopy: {
            selfDeterminedSpectralType: 'F2',
            reddeningEbv: 0.05,
            reddeningEbvLower: 0.01,
            reddeningEbvUpper: 0.09,
            catalogComparison: { spectralTypeNote: 'The type is 9 steps from the catalog type.', colourNote: '' },
            features: [],
          },
        }}
      />
    );

    expect(screen.getByText('Catalog Comparison')).toBeInTheDocument();
    const typeRow = screen.getByText('Type').closest('tr') as HTMLElement;
    expect(within(typeRow).getByText('F')).toBeInTheDocument();
    expect(within(typeRow).getByText('A0V')).toBeInTheDocument();
    expect(within(typeRow).getByText('IAU WGSN + Skiff B/mk')).toBeInTheDocument();
    // The comparison table wraps its text so it fits the narrow panel.
    expect(typeRow.closest('table')).toHaveClass('stellar-analysis-details__table--comparison');
    const reddeningRow = screen.getByText('Reddening').closest('tr') as HTMLElement;
    expect(within(reddeningRow).getByText('0.05 mag (0.01–0.09)')).toBeInTheDocument();
    expect(within(reddeningRow).getByText('0.02 mag')).toBeInTheDocument();
    expect(within(reddeningRow).getByText('Gaia DR3')).toBeInTheDocument();
    expect(screen.getByText('The type is 9 steps from the catalog type.')).toBeInTheDocument();
  });

  /** Each setup and filter that has a variability result gets its own row. */
  it('shows the variability of each setup', () => {
    const photometry = {
      timestamps: ['2026-01-01T00:00:00Z', '2026-01-01T00:01:00Z'],
      setups: [
        { configurationId: 'ZWO', filter: 'L', pointCount: 120, pValue: 0.004, qValue: 0.03, notes: [] },
        { configurationId: 'Nikon', filter: '', pointCount: 12, pValue: null, qValue: null, reason: 'Too few points.', notes: [] },
      ],
    };
    render(<StellarAnalysisDetails astronomyData={{ id: 'Vega', photometry }} />);

    expect(screen.getByText('Variability by Setup')).toBeInTheDocument();
    const judged = screen.getByText('ZWO · L').closest('tr') as HTMLElement;
    expect(within(judged).getByText('120')).toBeInTheDocument();
    expect(within(judged).getByText('0.4%')).toBeInTheDocument();
    expect(within(judged).getByText('3.0%')).toBeInTheDocument();
    const notJudged = screen.getByText('Nikon').closest('tr') as HTMLElement;
    expect(within(notJudged).getByText('Not judged')).toBeInTheDocument();
  });
});
