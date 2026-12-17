/**
 * @file test_StellarAnalysisValues.test.tsx
 * @description Unit tests for the Stellar Analysis panel: the short label and value rows on the kind of star, the
 * lines found and the brightness, and the closed Measurement details section that holds the numbers (the measured type with
 * its 68% range and class likelihood, the redshift, the table of tested lines, the catalog values shown for
 * comparison, the variability of each setup and the period searches).
 */

import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render as baseRender, screen, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { StellarAnalysisDetails } from '../components/StellarAnalysisDetails';
import { TargetProvider } from '../../common/context/TargetContext';

const callBackendMock = vi.fn((..._args: unknown[]): Promise<unknown> => Promise.resolve([]));

vi.mock('../../common/services/backendApi', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../common/services/backendApi')>()),
  callBackend: (...args: unknown[]) => callBackendMock(...args),
}));

beforeEach(() => {
  callBackendMock.mockReset();
  callBackendMock.mockImplementation(() => Promise.resolve([]));
});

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

/**
 * Finds the closed Measurement details section.
 * @returns The details element.
 */
function measurementDetails(): HTMLElement {
  return screen.getByText('Measurement details').closest('details') as HTMLElement;
}

/**
 * Reads the label and value rows of one summary box.
 * @param title The box's title, such as "Brightness".
 * @returns Each row as "label | value".
 */
function summaryRows(title: string): string[] {
  const section = screen.getByText(title).closest('.stellar-analysis-details__section') as HTMLElement;
  return Array.from(section.querySelectorAll('.analysis-row')).map(
    (row) => `${row.querySelector('.analysis-label')?.textContent} | ${row.querySelector('.analysis-value')?.textContent}`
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
  /** The type, its 68% range and the class likelihood sit in Measurement details, with no match percentage. */
  it('shows the measured type with its range and class likelihood under Measurement details', () => {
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

    const details = measurementDetails();
    expect(within(details).getByText('A to F')).toBeInTheDocument();
    expect(within(details).getByText('93%')).toBeInTheDocument();
    expect(screen.queryByText(/% off/)).toBeNull();
  });

  /** A line table shows only Line, Result and Depth; the other numbers are in the row's hover text. */
  it('shows a line as Line, Result and Depth with the other numbers on hover', () => {
    render(
      <StellarAnalysisDetails
        astronomyData={{ id: 'Vega', spectroscopy: { selfDeterminedSpectralType: '', features: [detectedLine] } }}
      />
    );

    const row = within(measurementDetails()).getByText('H-alpha').closest('tr') as HTMLElement;
    const headings = Array.from((row.closest('table') as HTMLElement).querySelectorAll('th')).map((cell) => cell.textContent);
    expect(headings).toEqual(['Line', 'Result', 'Depth']);
    expect(Array.from(row.querySelectorAll('td')).map((cell) => cell.textContent)).toEqual(['H-alpha', 'Detected', '20% (15–26%)']);
    const title = row.getAttribute('title') ?? '';
    expect(title).toContain('Rest 6563 Å · found at 6561 Å · eq. width 3.2 ± 0.5 Å · sigma 4.3 · chance of noise 0.2%');
    expect(title.split('\n')).toHaveLength(2);
  });

  /** An emission line table names its depth column Height. */
  it('names the emission depth column Height', () => {
    const features = [{ ...detectedLine, name: 'H-beta', lineType: 'emission' }];
    render(<StellarAnalysisDetails astronomyData={{ id: 'Vega', spectroscopy: { selfDeterminedSpectralType: 'A', features } }} />);

    const table = within(measurementDetails()).getByText('Emission lines').closest('.stellar-analysis-details__group') as HTMLElement;
    expect(Array.from(table.querySelectorAll('th')).map((cell) => cell.textContent)).toEqual(['Line', 'Result', 'Height']);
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

    expect(within(measurementDetails()).getByText('Type')).toBeInTheDocument();
    expect(screen.queryByText('68% range')).toBeNull();
    expect(screen.queryByText('Class likelihood')).toBeNull();
    expect(screen.queryByText('Reddening')).toBeNull();
    expect(screen.queryByText('Redshift')).toBeNull();
  });

  /** A typed star shows the library's note on its type, as written, under the kind of star. */
  it('shows the note on a measured type', () => {
    const note = 'Type measured on the observed spectrum with interstellar dust not removed.';
    render(
      <StellarAnalysisDetails
        astronomyData={{
          id: 'Reddened',
          spectroscopy: { selfDeterminedSpectralType: 'B5', selfDeterminedSpectralTypeNote: note, features: [] },
        }}
      />
    );

    expect(screen.getByText(note)).toBeInTheDocument();
    expect(summaryRows('What kind of star')).toEqual(['Type | B · hot, blue-white']);
  });

  /** A typed star with no note shows only the Type row. */
  it('shows no note when a type has none', () => {
    render(
      <StellarAnalysisDetails
        astronomyData={{ id: 'Vega', spectroscopy: { selfDeterminedSpectralType: 'A1', features: [] } }}
      />
    );

    expect(summaryRows('What kind of star')).toEqual(['Type | A · hot, white']);
    expect(document.querySelector('.stellar-analysis-details__section .stellar-analysis-details__note')).toBeNull();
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

    expect(summaryRows('What kind of star')).toEqual(['Type | Not found']);
    expect(screen.getByText('The spectrum is too faint to classify.')).toBeInTheDocument();
    expect(within(measurementDetails()).getByText('None')).toBeInTheDocument();
  });

  /** A glowing-gas source says so in one row and keeps its redshift in Measurement details. */
  it('describes an emission-line source and keeps its redshift in the details', () => {
    render(
      <StellarAnalysisDetails
        astronomyData={{
          id: 'Quasar',
          spectroscopy: { isEmissionLineSource: true, redshift: 0.1583, redshiftErr: 0.0012, features: [] },
        }}
      />
    );

    expect(screen.getByText('What kind of object')).toBeInTheDocument();
    expect(summaryRows('What kind of object')).toEqual(['Object | Glowing gas (nebula)']);
    expect(within(measurementDetails()).getByText('0.1583 ± 0.0012')).toBeInTheDocument();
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

    const details = measurementDetails();
    expect(within(details).getByText('Catalog comparison')).toBeInTheDocument();
    const comparison = details.querySelector('.stellar-analysis-details__table--comparison') as HTMLElement;
    const typeRow = within(comparison).getByText('Type').closest('tr') as HTMLElement;
    expect(within(typeRow).getByText('F')).toBeInTheDocument();
    expect(within(typeRow).getByText('A0V')).toBeInTheDocument();
    expect(within(typeRow).getByText('IAU WGSN + Skiff B/mk')).toBeInTheDocument();
    // The comparison table wraps its text so it fits the narrow panel.
    expect(typeRow.closest('table')).toHaveClass('stellar-analysis-details__table--comparison');
    const reddeningRow = within(comparison).getByText('Reddening').closest('tr') as HTMLElement;
    expect(within(reddeningRow).getByText('0.05 mag (0.01–0.09)')).toBeInTheDocument();
    expect(within(reddeningRow).getByText('0.02 mag')).toBeInTheDocument();
    expect(within(reddeningRow).getByText('Gaia DR3')).toBeInTheDocument();
    expect(screen.getByText('The type is 9 steps from the catalog type.')).toBeInTheDocument();
    expect(summaryRows('What kind of star')).toEqual(['Type | F · yellow-white', 'Catalog | A0V']);
  });

  /** Each setup and filter that has a variability result gets its own row, with the corrected chance on hover. */
  it('shows the variability of each setup', () => {
    const photometry = {
      timestamps: ['2026-01-01T00:00:00Z', '2026-01-01T00:01:00Z'],
      setups: [
        { configurationId: 'ZWO', filter: 'L', pointCount: 120, pValue: 0.004, qValue: 0.03, notes: [] },
        { configurationId: 'Nikon', filter: '', pointCount: 12, pValue: null, qValue: null, reason: 'Too few points.', notes: [] },
      ],
    };
    render(<StellarAnalysisDetails astronomyData={{ id: 'Vega', photometry }} />);

    expect(within(measurementDetails()).getByText('Variability by setup')).toBeInTheDocument();
    const judged = screen.getByText('ZWO · L').closest('tr') as HTMLElement;
    const headings = Array.from((judged.closest('table') as HTMLElement).querySelectorAll('th')).map((cell) => cell.textContent);
    expect(headings).toEqual(['Setup', 'Points', 'Chance of noise']);
    expect(within(judged).getByText('120')).toBeInTheDocument();
    expect(within(judged).getByText('0.4%')).toBeInTheDocument();
    expect(judged.getAttribute('title')).toContain('Corrected chance of noise 3.0%');
    const notJudged = screen.getByText('Nikon').closest('tr') as HTMLElement;
    expect(within(notJudged).getByText('Not judged')).toBeInTheDocument();
    expect(notJudged).toHaveAttribute('title', 'Too few points.');
  });

  /** A setup shows its configuration's name, not its id; an unknown id stays as it is. */
  it('names each setup by its stored configuration', async () => {
    callBackendMock.mockImplementation((method: unknown) =>
      Promise.resolve(
        method === 'observatory:list_configurations'
          ? {
              defaultId: null,
              configurations: [
                { id: '2283c3b056d249788e516f13a8fc2f04', name: 'Celestron 8', camera: 'ASI533MM', telescope: 'C8', focalLengthMm: 2032 },
                { id: 'abc', name: '', camera: 'Nikon Z6', telescope: 'Lens', focalLengthMm: 200 },
              ],
            }
          : []
      )
    );
    const photometry = {
      timestamps: ['2026-01-01T00:00:00Z', '2026-01-01T00:01:00Z'],
      setups: [
        { configurationId: '2283c3b056d249788e516f13a8fc2f04', filter: 'Luminance', pointCount: 120, pValue: 0.004, qValue: 0.03, notes: [] },
        { configurationId: 'abc', filter: '', pointCount: 12, pValue: 0.5, qValue: 0.9, notes: [] },
        { configurationId: 'gone', filter: 'R', pointCount: 5, pValue: 0.5, qValue: 0.9, notes: [] },
      ],
    };
    render(<StellarAnalysisDetails astronomyData={{ id: 'Vega', photometry }} />);

    expect(await screen.findByText('Celestron 8 · Luminance')).toBeInTheDocument();
    expect(screen.getByText('Nikon Z6@200mm')).toBeInTheDocument();
    expect(screen.getByText('gone · R')).toBeInTheDocument();
    expect(screen.queryByText(/2283c3b056d249788e516f13a8fc2f04/)).toBeNull();
  });
});

describe('StellarAnalysisDetails summary rows', () => {
  /** The class letter is put in plain words, and the catalog type is shown as it is listed. */
  it('describes the class in words and gives the catalog type', () => {
    render(
      <StellarAnalysisDetails
        astronomyData={{
          id: 'Arcturus',
          spectralType: 'K2II',
          spectroscopy: {
            selfDeterminedSpectralType: 'K',
            classProbability: 0.88,
            catalogComparison: { spectralTypeNote: '', colourNote: '' },
            features: [],
          },
        }}
      />
    );

    expect(screen.getByText('What kind of star')).toBeInTheDocument();
    const rows = summaryRows('What kind of star');
    expect(rows).toEqual(['Type | K · cool, orange', 'Catalog | K2II']);
    // The likelihood stays out of the rows; it is only in Measurement details.
    expect(rows.join(' ')).not.toContain('88');
  });

  /** Lines found lists only detected and possible lines by plain name, and notes nebula light briefly. */
  it('lists only the lines found, by plain name', () => {
    const features = [
      detectedLine,
      { ...detectedLine, name: 'Sodium D doublet', verdict: 'possible' },
      { ...detectedLine, name: 'Magnesium b triplet', verdict: 'not_seen' },
      { ...detectedLine, name: 'Calcium II H & K', verdict: 'not_measurable' },
      { ...detectedLine, name: 'H-beta', lineType: 'emission', verdict: 'nebula_light' },
    ];
    render(<StellarAnalysisDetails astronomyData={{ id: 'Vega', spectroscopy: { selfDeterminedSpectralType: 'A', features } }} />);

    expect(summaryRows('Lines found')).toEqual(['Hydrogen (Hα) | Found', 'Sodium | Possible']);
    expect(screen.getByText('Nebula light: Hydrogen (Hβ)')).toBeInTheDocument();
  });

  /** A spectrum whose tested lines were all not seen shows one row saying none were found. */
  it('says no lines were found', () => {
    const features = [{ ...detectedLine, verdict: 'not_seen' }];
    render(<StellarAnalysisDetails astronomyData={{ id: 'Vega', spectroscopy: { selfDeterminedSpectralType: 'A', features } }} />);

    expect(summaryRows('Lines found')).toEqual(['Lines | None found']);
  });

  /** A star with only photometry gets brightness rows: count and span, change, period and dips. */
  it('describes the brightness of a star with only a light curve', () => {
    const photometry = {
      timestamps: ['2026-01-01T00:00:00Z', '2026-01-04T00:00:00Z', '2026-01-07T00:00:00Z'],
      setups: [{ configurationId: 'ZWO', filter: 'L', pointCount: 3, score: 2.4, pValue: 0.0001, qValue: 0.002, brightnessChanges: true, notes: [] }],
      periodogram: { verdict: 'detected', bestPeriodDays: 3.1, falseAlarmProbability: 0.0001, cyclesObserved: 2 },
      transitCandidate: {
        verdict: 'possible',
        periodDays: 2.5,
        transitDepthMag: 0.01,
        transitDurationHours: 2,
        transitCount: 2,
        pointsInTransit: 4,
        falseAlarmProbability: 0.02,
      },
    };
    render(<StellarAnalysisDetails astronomyData={{ id: 'Algol', photometry }} />);

    expect(screen.queryByText('What kind of star')).toBeNull();
    expect(screen.queryByText('Lines found')).toBeNull();
    expect(summaryRows('Brightness')).toEqual([
      'Measurements | 3 over 6.0 d',
      'Change | Beyond noise',
      'Period | 3.10 d',
      'Dips | Every 2.50 d · possible',
    ]);
    // The search numbers stay in Measurement details.
    const details = measurementDetails();
    expect(within(details).getByText('Smooth cycle')).toBeInTheDocument();
    expect(within(details).getByText('2.0')).toBeInTheDocument();
    expect(within(details).getByText('0.0100 mag')).toBeInTheDocument();
  });

  /** A setup the library judged steady reads as steady, and a search with no result says so. */
  it('says a steady star stays within the noise and found no pattern', () => {
    const photometry = {
      timestamps: ['2026-01-01T00:00:00Z', '2026-01-01T02:00:00Z'],
      setups: [{ configurationId: 'ZWO', filter: 'L', pointCount: 2, score: 0.6, pValue: 0.4, qValue: 0.9, brightnessChanges: false, notes: [] }],
      periodogram: { verdict: 'not_detected', bestPeriodDays: 0.1, falseAlarmProbability: 0.5 },
    };
    render(<StellarAnalysisDetails astronomyData={{ id: 'Steady', photometry }} />);

    expect(summaryRows('Brightness')).toEqual([
      'Measurements | 2 over 2.0 h',
      'Change | Steady within noise',
      'Period | None found',
    ]);
  });

  /** A change that was not judged keeps the library's reasons in the hover text. */
  it('keeps the reason a change was not judged in the hover text', () => {
    const photometry = {
      timestamps: ['2026-01-01T00:00:00Z', '2026-01-01T02:00:00Z'],
      setups: [{ configurationId: 'Nikon', filter: '', pointCount: 2, pValue: null, qValue: null, reason: 'Too few points.', notes: [] }],
      periodogram: { verdict: 'insufficient_data', bestPeriodDays: null, falseAlarmProbability: null },
    };
    render(<StellarAnalysisDetails astronomyData={{ id: 'Short', photometry }} />);

    expect(summaryRows('Brightness')).toEqual([
      'Measurements | 2 over 2.0 h',
      'Change | Not judged',
      'Period | Too few measurements',
    ]);
    const section = screen.getByText('Brightness').closest('.stellar-analysis-details__section') as HTMLElement;
    expect(within(section).getByText('Not judged').closest('.analysis-row')).toHaveAttribute('title', 'Too few points.');
  });

  /** The period search button stays in the Brightness section while the star has no search result. */
  it('offers the period search under Brightness', () => {
    const onAnalyze = vi.fn();
    const photometry = { timestamps: ['2026-01-01T00:00:00Z', '2026-01-01T02:00:00Z'] };
    render(<StellarAnalysisDetails astronomyData={{ id: 'Star', photometry, canRunPeriodSearch: true }} onAnalyze={onAnalyze} />);

    expect(screen.getByText('The period search has not been run yet.')).toBeInTheDocument();
    screen.getByRole('button', { name: 'Run period analysis' }).click();
    expect(onAnalyze).toHaveBeenCalled();
  });

  /** Measurement details starts closed. */
  it('keeps Measurement details closed by default', () => {
    render(
      <StellarAnalysisDetails
        astronomyData={{ id: 'Vega', spectroscopy: { selfDeterminedSpectralType: 'A', classProbability: 0.9, features: [] } }}
      />
    );

    const details = measurementDetails();
    expect(details).not.toHaveAttribute('open');
    expect(within(details).getByText('90%')).toBeInTheDocument();
  });

  /** A star with nothing to analyze keeps its empty note and shows no details. */
  it('shows the empty note for a star with no data', () => {
    render(<StellarAnalysisDetails astronomyData={{ id: 'Empty' }} />);

    expect(screen.getByText('This star has no light curve or spectrum to analyze.')).toBeInTheDocument();
    expect(screen.queryByText('Measurement details')).toBeNull();
  });
});
