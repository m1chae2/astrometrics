/**
 * @file test_StellarAnalysisValues.test.tsx
 * @description Unit tests for the Stellar Analysis panel: the short label and value rows on the kind of star, the
 * lines found (each with its depth or height) and the brightness, with the type's range, the confidence, the
 * catalog type and the period and dip numbers all shown as rows.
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
  rest_wavelength: 6563,
  line_type: 'absorption',
  measured_wavelength: 6561,
  depth: 0.2,
  depth_lower: 0.15,
  depth_upper: 0.26,
  equivalent_width: 3.24,
  equivalent_width_err: 0.51,
  significance: 4.3,
  p_value: 0.002,
  verdict: 'detected',
  blended_with: null,
};

describe('StellarAnalysisDetails values from the new records', () => {
  /** The probable type, its range and the confidence are rows of Star Classification, with no match percentage. */
  it('shows the measured type with its range and confidence', () => {
    render(
      <StellarAnalysisDetails
        astronomyData={{
          id: 'Vega',
          spectral_type: 'A0V',
          spectroscopy: {
            self_determined_spectral_type: 'A5',
            spectral_type_range: ['A2', 'F0'],
            class_probability: 0.93,
            features: [],
          },
        }}
      />
    );

    expect(summaryRows('Star Classification')).toEqual([
      'Probable type | A',
      'Range | A to F',
      'Confidence | 93%',
      'Catalog | A0V',
    ]);
    expect(screen.queryByText(/% off/)).toBeNull();
    expect(screen.queryByText('Measurement details')).toBeNull();
  });

  /** A found line shows its depth, and an emission line its height, with no range and no line table. */
  it('shows the depth or height beside the verdict', () => {
    const features = [
      detectedLine,
      { ...detectedLine, name: 'H-beta', line_type: 'emission', depth: 0.14, verdict: 'possible' },
    ];
    render(<StellarAnalysisDetails astronomyData={{ id: 'Vega', spectroscopy: { self_determined_spectral_type: 'A', features } }} />);

    expect(summaryRows('Absorption Features')).toEqual(['Hydrogen (Hα) | Found · 20%']);
    expect(summaryRows('Emission Features')).toEqual(['Hydrogen (Hβ) | Possible · 14%']);
    expect(document.querySelector('table')).toBeNull();
  });

  /** A star whose only tested line is not measurable shows no feature section at all. */
  it('shows no section for lines that are only not measurable', () => {
    const features = [{ ...detectedLine, name: 'Sodium D doublet', verdict: 'not_measurable' }];
    render(<StellarAnalysisDetails astronomyData={{ id: 'Vega', spectroscopy: { features } }} />);

    expect(screen.queryByText('Absorption Features')).toBeNull();
    expect(screen.queryByText(/Sodium/)).toBeNull();
  });

  /** Not-measurable, nebula-light and not-seen lines get no row; nebula light gets its note. */
  it('lists no row for lines that were not found, and notes the nebula light', () => {
    const features = [
      { ...detectedLine, name: 'Sodium D doublet', verdict: 'not_measurable', depth: null, significance: null },
      { ...detectedLine, name: 'Oxygen III', line_type: 'emission', verdict: 'nebula_light', blended_with: 'sky bands (nebula light)' },
      { ...detectedLine, name: 'Magnesium b triplet', verdict: 'not_seen' },
    ];
    render(<StellarAnalysisDetails astronomyData={{ id: 'Vega', spectroscopy: { features } }} />);

    expect(summaryRows('Absorption Features')).toEqual(['Features | None found']);
    expect(summaryRows('Emission Features')).toEqual(['Features | None found']);
    expect(screen.queryByText('Not measurable')).toBeNull();
    expect(screen.getByText('Nebula light: Oxygen III')).toBeInTheDocument();
  });

  /** A type with no range or likelihood yet leaves those rows out. */
  it('leaves out a range and likelihood not yet measured', () => {
    render(
      <StellarAnalysisDetails
        astronomyData={{
          id: 'Vega',
          spectroscopy: { self_determined_spectral_type: 'A1', spectral_type_range: null, class_probability: null, features: [] },
        }}
      />
    );

    expect(summaryRows('Star Classification')).toEqual(['Probable type | A']);
  });

  /** A typed star does not show the library's note on its type. */
  it('hides the note on a measured type', () => {
    const note = 'Type measured on the observed spectrum with interstellar dust not removed.';
    render(
      <StellarAnalysisDetails
        astronomyData={{
          id: 'Reddened',
          spectroscopy: { self_determined_spectral_type: 'B5', self_determined_spectral_type_note: note, features: [] },
        }}
      />
    );

    expect(screen.queryByText(note)).toBeNull();
    expect(summaryRows('Star Classification')).toEqual(['Probable type | B']);
  });

  /** A typed star with no note shows only the Type row. */
  it('shows no note when a type has none', () => {
    render(
      <StellarAnalysisDetails
        astronomyData={{ id: 'Vega', spectroscopy: { self_determined_spectral_type: 'A1', features: [] } }}
      />
    );

    expect(summaryRows('Star Classification')).toEqual(['Probable type | A']);
    expect(document.querySelector('.stellar-analysis-details__section .stellar-analysis-details__note')).toBeNull();
  });

  /** A spectrum with no type shows Not found and does not show the library's reason. */
  it('hides the reason when a spectrum has no type', () => {
    render(
      <StellarAnalysisDetails
        astronomyData={{
          id: 'Faint',
          has_spectra: true,
          spectroscopy: {
            self_determined_spectral_type: '',
            self_determined_spectral_type_note: 'The spectrum is too faint to classify.',
            wavelengths_angstrom: [4000, 5000],
            features: [],
          },
        }}
      />
    );

    expect(summaryRows('Star Classification')).toEqual(['Probable type | Not found']);
    expect(screen.queryByText('The spectrum is too faint to classify.')).toBeNull();
  });

  /** A glowing-gas source says so, with no redshift row, though the value stays in the data. */
  it('describes an emission-line source without showing its redshift', () => {
    render(
      <StellarAnalysisDetails
        astronomyData={{
          id: 'Quasar',
          spectroscopy: { is_emission_line_source: true, redshift: 0.1583, redshift_err: 0.0012, features: [] },
        }}
      />
    );

    expect(screen.getByText('What kind of object')).toBeInTheDocument();
    expect(summaryRows('What kind of object')).toEqual(['Object | Glowing gas (nebula)']);
  });

  /** The catalog type sits beside ours in the summary; there is no catalog comparison. */
  it('shows the catalog type beside the measured one', () => {
    render(
      <StellarAnalysisDetails
        astronomyData={{
          id: 'Vega',
          spectral_type: 'A0V',
          spectroscopy: {
            self_determined_spectral_type: 'F2',
            catalog_comparison: { spectral_type_note: 'The type is 9 steps from the catalog type.', colour_note: '' },
            features: [],
          },
        }}
      />
    );

    expect(screen.queryByText('Catalog comparison')).toBeNull();
    expect(screen.queryByText('The type is 9 steps from the catalog type.')).toBeNull();
    expect(summaryRows('Star Classification')).toEqual(['Probable type | F', 'Catalog | A0V']);
  });

  /** The per-setup table is gone, and the setups add no row to Brightness. */
  it('shows no variability by setup section', () => {
    const photometry = {
      timestamps: ['2026-01-01T00:00:00Z', '2026-01-01T00:01:00Z'],
      setups: [{ configuration_id: 'ZWO', filter: 'L', point_count: 120, p_value: 0.004, q_value: 0.03, brightness_changes: true, notes: [] }],
    };
    render(<StellarAnalysisDetails astronomyData={{ id: 'Vega', photometry }} />);

    expect(screen.queryByText('Variability by setup')).toBeNull();
    expect(screen.queryByText('ZWO · L')).toBeNull();
    expect(screen.queryByText('Change')).toBeNull();
    expect(screen.queryByText('Measurements')).toBeNull();
  });
});

describe('StellarAnalysisDetails summary rows', () => {
  /** The class letter is put in plain words, and the catalog type is shown as it is listed. */
  it('describes the class in words and gives the catalog type', () => {
    render(
      <StellarAnalysisDetails
        astronomyData={{
          id: 'Arcturus',
          spectral_type: 'K2II',
          spectroscopy: {
            self_determined_spectral_type: 'K',
            class_probability: 0.88,
            catalog_comparison: { spectral_type_note: '', colour_note: '' },
            features: [],
          },
        }}
      />
    );

    expect(screen.getByText('Star Classification')).toBeInTheDocument();
    const rows = summaryRows('Star Classification');
    expect(rows).toEqual(['Probable type | K', 'Confidence | 88%', 'Catalog | K2II']);
  });

  /** Found features are split into emission and absorption sections, by plain name with no suffix, and nebula light is noted under emission. */
  it('splits found features into emission and absorption sections', () => {
    const features = [
      detectedLine,
      { ...detectedLine, name: 'Sodium D doublet', verdict: 'possible' },
      { ...detectedLine, name: 'Magnesium b triplet', verdict: 'not_seen' },
      { ...detectedLine, name: 'Calcium II H & K', verdict: 'not_measurable' },
      { ...detectedLine, name: 'H-alpha', line_type: 'emission', verdict: 'detected' },
      { ...detectedLine, name: 'H-beta', line_type: 'emission', verdict: 'nebula_light' },
    ];
    render(<StellarAnalysisDetails astronomyData={{ id: 'Vega', spectroscopy: { self_determined_spectral_type: 'A', features } }} />);

    expect(screen.queryByText('Features Found')).toBeNull();
    expect(summaryRows('Emission Features')).toEqual(['Hydrogen (Hα) | Found · 20%']);
    expect(summaryRows('Absorption Features')).toEqual(['Hydrogen (Hα) | Found · 20%', 'Sodium | Possible · 20%']);
    expect(screen.queryByText(/bright line/)).toBeNull();
    expect(screen.getByText('Nebula light: Hydrogen (Hβ)')).toBeInTheDocument();
    const titles = screen.getAllByText(/Features$/).map((node) => node.textContent);
    expect(titles).toEqual(['Emission Features', 'Absorption Features']);
    expect(screen.getByText('Nebula light: Hydrogen (Hβ)').parentElement).toBe(
      screen.getByText('Emission Features').parentElement
    );
  });

  /** A kind whose tested features were all not seen shows one row saying none were found; a kind not tested has no section. */
  it('says none found for a tested kind and hides an untested kind', () => {
    const features = [{ ...detectedLine, verdict: 'not_seen' }];
    render(<StellarAnalysisDetails astronomyData={{ id: 'Vega', spectroscopy: { self_determined_spectral_type: 'A', features } }} />);

    expect(summaryRows('Absorption Features')).toEqual(['Features | None found']);
    expect(screen.queryByText('Emission Features')).toBeNull();
  });

  /** A glowing-gas object shows only the emission section. */
  it('shows only emission features for a glowing-gas object', () => {
    const features = [{ ...detectedLine, name: 'H-alpha', line_type: 'emission', verdict: 'detected' }];
    render(
      <StellarAnalysisDetails
        astronomyData={{ id: 'M 42', spectroscopy: { is_emission_line_source: true, self_determined_spectral_type: '', features } }}
      />
    );

    expect(summaryRows('Emission Features')).toEqual(['Hydrogen (Hα) | Found · 20%']);
    expect(screen.queryByText('Absorption Features')).toBeNull();
  });

  /** A star with only photometry gets brightness rows: period and dips. */
  it('describes the brightness of a star with only a light curve', () => {
    const photometry = {
      timestamps: ['2026-01-01T00:00:00Z', '2026-01-04T00:00:00Z', '2026-01-07T00:00:00Z'],
      setups: [{ configuration_id: 'ZWO', filter: 'L', point_count: 3, score: 2.4, p_value: 0.0001, q_value: 0.002, brightness_changes: true, notes: [] }],
      periodogram: { verdict: 'detected', best_period_days: 3.1, false_alarm_probability: 0.0001, cycles_observed: 2 },
      transit_candidate: {
        verdict: 'possible',
        period_days: 2.5,
        transit_depth_mag: 0.01,
        transit_duration_hours: 2,
        transit_count: 2,
        points_in_transit: 4,
        false_alarm_probability: 0.02,
      },
    };
    render(<StellarAnalysisDetails astronomyData={{ id: 'Algol', photometry }} />);

    expect(screen.queryByText('Star Classification')).toBeNull();
    expect(screen.queryByText('Emission Features')).toBeNull();
    expect(screen.queryByText('Absorption Features')).toBeNull();
    expect(summaryRows('Brightness')).toEqual([
      'Period | 3.10 d',
      'Cycles observed | 2.0',
      'Dips | Every 2.50 d · possible',
      'Dip depth | 0.0100 mag',
      'Dip length | 2.00 hrs',
      'Dips seen | 2',
    ]);
    expect(screen.queryByText(/noise/i)).toBeNull();
  });

  /** A search with no result says so. */
  it('says a steady star stays within the noise and found no pattern', () => {
    const photometry = {
      timestamps: ['2026-01-01T00:00:00Z', '2026-01-01T02:00:00Z'],
      setups: [{ configuration_id: 'ZWO', filter: 'L', point_count: 2, score: 0.6, p_value: 0.4, q_value: 0.9, brightness_changes: false, notes: [] }],
      periodogram: { verdict: 'not_detected', best_period_days: 0.1, false_alarm_probability: 0.5 },
    };
    render(<StellarAnalysisDetails astronomyData={{ id: 'Steady', photometry }} />);

    expect(summaryRows('Brightness')).toEqual([
      'Period | None found',
    ]);
  });

  /** The period search and the dip search each get a row: a result, none found, or too few measurements. */
  it('gives the dip search its own row beside the period row', () => {
    const timestamps = ['2026-01-01T00:00:00Z', '2026-01-01T02:00:00Z'];
    const { unmount } = render(
      <StellarAnalysisDetails
        astronomyData={{
          id: 'A',
          photometry: {
            timestamps,
            periodogram: { verdict: 'not_detected', best_period_days: 0.1, false_alarm_probability: 0.5 },
            transit_candidate: { verdict: 'not_detected' },
          },
        }}
      />
    );
    expect(summaryRows('Brightness')).toEqual(['Period | None found', 'Dips | None found']);
    unmount();

    render(
      <StellarAnalysisDetails
        astronomyData={{
          id: 'B',
          photometry: {
            timestamps,
            periodogram: { verdict: 'detected', best_period_days: 3.1, false_alarm_probability: 0.0001, cycles_observed: 2 },
            transit_candidate: { verdict: 'insufficient_data' },
          },
        }}
      />
    );
    expect(summaryRows('Brightness')).toEqual(['Period | 3.10 d', 'Cycles observed | 2.0', 'Dips | Too few measurements']);
  });

  /** A search with no result adds no cycle or dip rows. */
  it('adds no cycle or dip rows when the searches found nothing', () => {
    const photometry = {
      timestamps: ['2026-01-01T00:00:00Z', '2026-01-01T02:00:00Z'],
      periodogram: { verdict: 'not_detected', best_period_days: 0.1, false_alarm_probability: 0.5 },
      transit_candidate: { verdict: 'not_detected' },
    };
    render(<StellarAnalysisDetails astronomyData={{ id: 'Quiet', photometry }} />);

    expect(summaryRows('Brightness')).toEqual(['Period | None found', 'Dips | None found']);
  });

  /** A spectrum with no type and no found lines says so in Star Classification and in the feature sections. */
  it('says no type was found when only unseen lines were tested', () => {
    const features = [
      { ...detectedLine, verdict: 'not_seen' },
      { ...detectedLine, name: 'H-alpha', line_type: 'emission', verdict: 'not_seen' },
    ];
    render(<StellarAnalysisDetails astronomyData={{ id: 'Plain', spectroscopy: { self_determined_spectral_type: '', features } }} />);

    expect(summaryRows('Star Classification')).toEqual(['Probable type | Not found']);
    expect(summaryRows('Emission Features')).toEqual(['Features | None found']);
  });

  /** A too-short search says so, with no hover text. */
  it('shows a too-short search with no hover text', () => {
    const photometry = {
      timestamps: ['2026-01-01T00:00:00Z', '2026-01-01T02:00:00Z'],
      setups: [{ configuration_id: 'Nikon', filter: '', point_count: 2, p_value: null, q_value: null, reason: 'Too few points.', notes: [] }],
      periodogram: { verdict: 'insufficient_data', best_period_days: null, false_alarm_probability: null },
    };
    render(<StellarAnalysisDetails astronomyData={{ id: 'Short', photometry }} />);

    expect(summaryRows('Brightness')).toEqual([
      'Period | Too few measurements',
    ]);
    const section = screen.getByText('Brightness').closest('.stellar-analysis-details__section') as HTMLElement;
    expect(within(section).getByText('Too few measurements').closest('.analysis-row')).not.toHaveAttribute('title');
  });

  /** The period analysis button stays in the Brightness section while the star has no search result. */
  it('offers the period analysis under Brightness', () => {
    const onAnalyze = vi.fn();
    const photometry = { timestamps: ['2026-01-01T00:00:00Z', '2026-01-01T02:00:00Z'] };
    render(<StellarAnalysisDetails astronomyData={{ id: 'Star', photometry, can_run_period_search: true }} onAnalyze={onAnalyze} />);

    expect(screen.getByText('The period analysis has not been run yet.')).toBeInTheDocument();
    screen.getByRole('button', { name: 'Run period analysis' }).click();
    expect(onAnalyze).toHaveBeenCalled();
  });

  /** A star with nothing to analyze keeps its empty note and shows no details. */
  it('shows the empty note for a star with no data', () => {
    render(<StellarAnalysisDetails astronomyData={{ id: 'Empty' }} />);

    expect(screen.getByText('This star has no light curve or spectrum to analyze.')).toBeInTheDocument();
  });
});
