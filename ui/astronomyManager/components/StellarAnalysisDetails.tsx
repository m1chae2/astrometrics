/**
 * @fileoverview The Stellar Analysis column of the Astronomy Manager. It answers in short label and
 * value rows: how far the result can be trusted (the Quality card), what kind of star it is, which
 * lines its spectrum shows, and whether its brightness changes. Every number behind those rows sits in
 * one closed "Measurement details" section: the type's range and likelihood, the reddening and
 * redshift, the catalog comparison, the tables of tested lines, the variability of each setup, and
 * the Lomb-Scargle and Box-fitting Least Squares (BLS) search results. The tables stay narrow enough
 * for the panel, so nothing scrolls sideways: numbers with no column of their own are in each row's
 * hover text.
 */

import React from 'react';
import '../styles/astronomyManager.css';
import {
    MISSING_VALUE_TEXT,
    catalogComparisonNotes,
    describeBrightnessChange,
    describeClassification,
    describeFeatureDetail,
    describeFeatureVerdict,
    describeMissingPattern,
    describeSpectralClassInWords,
    formatCatalogSpectralType,
    formatEquivalentWidth,
    formatFalseAlarmProbability,
    formatFeatureDepth,
    formatFeaturePValue,
    formatFeatureSignificance,
    formatPeriod,
    formatReddening,
    formatRedshift,
    formatTimestampsSpan,
    formatWavelength,
    groupFeaturesByKind,
    isSignificantVerdict,
    plainFeatureName,
    shortFeatureName,
    splitFeaturesForTable,
} from '../../common/utils/starDisplayFormat';
import { StarSetupVariabilityTransfer, StarSpectralFeatureTransfer } from '../../common/types/backendTypes';
import { callBackend, type ObservatoryConfigurationChoice } from '../../common/services/backendApi';
import { useBackendFetch } from '../../common/hooks/useBackendFetch';
import { useOptionalTargetContext } from '../../common/context/TargetContext';
import { Button } from '../../common/components/Button';
import { InfoButton } from '../../common/components/InfoButton';
import { QualityChip } from '../../common/components/quality/QualityChip';

/** A small "i" that shows a longer explanation when hovered, so the panel itself can stay short. */
const InfoTip: React.FC<{ text: string }> = ({ text }) => <InfoButton text={text} />;

export interface StellarAnalysisDetailsProps {
    /** Detailed astronomy data containing photometry periodogram and transitCandidate. */
    astronomyData?: any;
    /** Runs the period and transit search for the shown star. */
    onAnalyze?: () => void;
    /** Whether a period search is running now. */
    isAnalyzing?: boolean;
    /** Message from the last failed period search, if any. */
    analysisError?: string | null;
}

/**
 * The quality statements about the star's results, as the first card of the panel.
 * @param props The target and star ids.
 * @return The card.
 */
const QualitySection: React.FC<{ targetId: string; objectId: string }> = ({ targetId, objectId }) => (
    <div className="stellar-analysis-details__section">
        <div className="stellar-analysis-details__section-title">Quality</div>
        <QualityChip targetId={targetId} objectId={objectId} />
    </div>
);

/**
 * Builds the hover text of one row of a line table: the numbers that have no column of their own, then what the
 * result means.
 * @param feature The tested line.
 * @return For example "Rest 5893 Å · found at 5879 Å · eq. width 0.4 Å · sigma 3.1 · chance of noise 0.2%", then the
 *     meaning of the result on the next line.
 */
export function describeFeatureRow(feature: StarSpectralFeatureTransfer): string {
    const restText = formatWavelength(feature.restWavelength);
    const foundText = formatWavelength(feature.measuredWavelength);
    const widthText = formatEquivalentWidth(feature);
    const sigmaText = formatFeatureSignificance(feature);
    const chanceText = formatFeaturePValue(feature);
    const numbers = [
        restText !== MISSING_VALUE_TEXT ? `Rest ${restText}` : '',
        foundText !== MISSING_VALUE_TEXT ? `found at ${foundText}` : '',
        widthText !== MISSING_VALUE_TEXT ? `eq. width ${widthText}` : '',
        sigmaText !== MISSING_VALUE_TEXT ? `sigma ${sigmaText.replace('σ', '')}` : '',
        chanceText !== MISSING_VALUE_TEXT ? `chance of noise ${chanceText}` : '',
        feature.blendedWith ? `shares the dip with ${feature.blendedWith}` : '',
    ]
        .filter((part) => part !== '')
        .join(' · ');
    const meaning = describeFeatureVerdict(feature.verdict).explanation;
    return [numbers.charAt(0).toUpperCase() + numbers.slice(1), meaning].filter((part) => part !== '').join('\n');
}

/**
 * A table of tested lines, narrow enough for the panel: the line, its result and its depth (or height). The other
 * numbers are in each row's hover text.
 */
const FeatureTable: React.FC<{
    features: StarSpectralFeatureTransfer[];
    depthLabel: string;
    depthTitle: string;
}> = ({ features, depthLabel, depthTitle }) => (
    <table className="stellar-analysis-details__table">
        <thead>
            <tr>
                <th>Line</th>
                <th title="Hover a row for its wavelengths, equivalent width, sigma and chance of noise.">Result</th>
                <th title={depthTitle}>{depthLabel}</th>
            </tr>
        </thead>
        <tbody>
            {features.map((feature) => (
                <tr
                    key={`${feature.name}|${feature.lineType}`}
                    className={`feature-row feature-row--${feature.verdict}`}
                    title={describeFeatureRow(feature)}
                >
                    <td className="feature-name-cell">{shortFeatureName(feature.name)}</td>
                    <td>{describeFeatureDetail(feature).label}</td>
                    <td>{feature.verdict === 'detected' || feature.verdict === 'possible' ? formatFeatureDepth(feature) : MISSING_VALUE_TEXT}</td>
                </tr>
            ))}
        </tbody>
    </table>
);

/**
 * Names a photometry setup for the panel: the configuration's name, else its camera and focal length, else its id;
 * then the filter.
 * @param setup The setup's variability result.
 * @param configurations The stored observatory configurations.
 * @return For example "Celestron 8 · L".
 */
export function setupName(setup: StarSetupVariabilityTransfer, configurations: ObservatoryConfigurationChoice[]): string {
    const configuration = configurations.find((choice) => choice.id === setup.configurationId);
    const configurationText = configuration
        ? configuration.name || `${configuration.camera}@${configuration.focalLengthMm}mm`
        : setup.configurationId;
    return [configurationText, setup.filter].filter((part) => !!part).join(' · ') || 'Unknown setup';
}

/**
 * Builds the hover text of one setup row: the corrected chance, or why the setup was not judged, and the notes.
 * @param setup The setup's variability result.
 * @return The hover text.
 */
function describeSetupRow(setup: StarSetupVariabilityTransfer): string {
    if (setup.reason) return setup.reason;
    const corrected = `Corrected chance of noise ${formatFalseAlarmProbability(setup.qValue)}, after allowing for the number of stars tested.`;
    return [corrected, ...(setup.notes ?? [])].join(' ');
}

/**
 * One labeled value: a summary row or a row inside Measurement details.
 * @param props The label, the value and the hover text.
 * @return The row.
 */
const DetailRow: React.FC<{ label: string; value: React.ReactNode; title?: string }> = ({ label, value, title }) => (
    <div className="analysis-row" title={title}>
        <span className="analysis-label">{label}</span>
        <span className="analysis-value">{value}</span>
    </div>
);

/**
 * A heading inside Measurement details, with an optional hover explanation.
 * @param props The heading text and the explanation.
 * @return The heading.
 */
const DetailHeading: React.FC<{ text: string; info?: string }> = ({ text, info }) => (
    <div className="stellar-analysis-details__subtitle">
        {text}
        {info && <InfoTip text={info} />}
    </div>
);

/** One label and value row of a summary box, with an optional hover text. */
interface SummaryRow {
    label: string;
    value: string;
    title?: string;
}

/**
 * Renders the Quality card, then short rows on the kind of star, the lines found and the
 * brightness, then every measured number in a closed Measurement details section.
 */
export const StellarAnalysisDetails: React.FC<StellarAnalysisDetailsProps> = ({
    astronomyData,
    onAnalyze,
    isAnalyzing = false,
    analysisError = null,
}) => {
    const targetContext = useOptionalTargetContext();
    const photometry = astronomyData?.photometry;
    const periodogram = photometry?.periodogram;
    const transitCandidate = photometry?.transitCandidate;
    const spectroscopy = astronomyData?.spectroscopy;

    const timestamps: string[] = photometry?.timestamps ?? [];
    const pointCount = timestamps.length;
    const timeSpanText = formatTimestampsSpan(timestamps);

    const measuredSpectralType: string = spectroscopy?.selfDeterminedSpectralType || '';
    const testedFeatures = (spectroscopy?.features ?? []) as StarSpectralFeatureTransfer[];
    // A glowing-gas source (such as a nebula) is described by its emission lines, not by a star type.
    const isGlowingGas = spectroscopy?.isEmissionLineSource === true;
    const featureGroups = groupFeaturesByKind(testedFeatures);
    const emissionLines = featureGroups.emission;
    const listedEmissionLines = splitFeaturesForTable(emissionLines).shown;
    const listedFeatures = splitFeaturesForTable(featureGroups.absorption).shown;
    const foundLines = testedFeatures.filter((feature) => isSignificantVerdict(feature.verdict));
    const nebulaLines = testedFeatures.filter((feature) => feature.verdict === 'nebula_light');
    const setups = (photometry?.setups ?? []) as StarSetupVariabilityTransfer[];
    // The stored observatory configurations give each setup its name. A list that cannot be read only leaves the ids.
    const hasSetups = setups.length > 0;
    const configurationsFetch = useBackendFetch(
        (signal) => callBackend('observatory:list_configurations', {}, { signal, silent: true }),
        [hasSetups],
        { enabled: hasSetups },
    );
    const configurations: ObservatoryConfigurationChoice[] = configurationsFetch.data?.configurations ?? [];
    const periodogramIsSignificant = isSignificantVerdict(periodogram?.verdict);
    const transitIsSignificant = isSignificantVerdict(transitCandidate?.verdict);
    const hasSearchResult = !!periodogram || !!transitCandidate;

    // A photometry run already searches the target's own star and its brightest stars. The button is for
    // any other star, so it is only offered while a star has no result.
    // The library says whether the light curve is long enough for each search.
    const canRunPeriodSearch = astronomyData?.canRunPeriodSearch === true;
    const canRunTransitSearch = astronomyData?.canRunTransitSearch === true;
    const canAnalyze = !!onAnalyze && canRunPeriodSearch && !hasSearchResult;

    // The star's own record names the targets it belongs to. Use the target the user
    // already selected when the star belongs to it; otherwise the first one listed.
    const targetIds: string[] = Array.isArray(astronomyData?.targetIds) ? astronomyData.targetIds : [];
    const selectedTargetId = targetContext?.selectedTarget ?? '';
    const qualityTargetId = targetIds.includes(selectedTargetId) ? selectedTargetId : (targetIds[0] ?? null);
    const qualityObjectId = astronomyData?.id ? String(astronomyData.id) : null;
    const qualitySection =
        qualityTargetId && qualityObjectId ? <QualitySection targetId={qualityTargetId} objectId={qualityObjectId} /> : null;
    const classification = describeClassification(spectroscopy, astronomyData?.spectralType);
    const wavelengthCount: number = spectroscopy?.wavelengthsAngstrom?.length ?? 0;
    const hasSpectrum =
        astronomyData?.hasSpectra === true ||
        wavelengthCount > 0 ||
        !!measuredSpectralType ||
        testedFeatures.length > 0 ||
        isGlowingGas;
    // The library's note on the type: why there is none, or what to keep in mind about the one it gave.
    const classificationNote: string = spectroscopy?.selfDeterminedSpectralTypeNote || '';
    const redshiftText = formatRedshift(spectroscopy?.redshift, spectroscopy?.redshiftErr);
    const measuredReddeningText = formatReddening(
        spectroscopy?.reddeningEbv,
        spectroscopy?.reddeningEbvLower,
        spectroscopy?.reddeningEbvUpper
    );
    const catalogTypeText = formatCatalogSpectralType(astronomyData?.spectralType);
    const catalogReddeningText = formatReddening(astronomyData?.catalogReddeningEbv);
    const comparisonNotes = catalogComparisonNotes(spectroscopy?.catalogComparison);
    const hasCatalogValues =
        catalogTypeText !== MISSING_VALUE_TEXT || catalogReddeningText !== MISSING_VALUE_TEXT || comparisonNotes.length > 0;

    if (pointCount === 0 && !hasSpectrum && !periodogram && !transitCandidate) {
        return (
            <div className="stellar-analysis-details">
                {qualitySection}
                <div className="stellar-analysis-details__empty">
                    <span>This star has no light curve or spectrum to analyze.</span>
                </div>
            </div>
        );
    }

    // What kind of star: the class with plain words, then what the catalog lists.
    const kindRows: SummaryRow[] = [];
    if (isGlowingGas) {
        kindRows.push({ label: 'Object', value: 'Glowing gas (nebula)' });
    } else if (classification) {
        kindRows.push({ label: 'Type', value: describeSpectralClassInWords(classification.spectralClass) });
        if (catalogTypeText !== MISSING_VALUE_TEXT) {
            kindRows.push({ label: 'Catalog', value: catalogTypeText });
        }
    } else if (hasSpectrum) {
        kindRows.push({ label: 'Type', value: 'Not found' });
    }
    // The library's own note, with only its first letter capitalized: why there is no type, or a caution about the one found.
    const trimmedNote = isGlowingGas ? '' : classificationNote.trim();
    const kindNote = trimmedNote ? trimmedNote.charAt(0).toUpperCase() + trimmedNote.slice(1) : '';

    // Brightness: how much was measured, whether it changes, and any repeating pattern.
    const brightnessRows: SummaryRow[] = [];
    if (pointCount > 0) {
        brightnessRows.push({
            label: 'Measurements',
            value: timeSpanText ? `${pointCount} over ${timeSpanText}` : `${pointCount}`,
        });
    }
    const brightnessChange = describeBrightnessChange(setups);
    if (brightnessChange === 'changes') {
        brightnessRows.push({ label: 'Change', value: 'Beyond noise' });
    } else if (brightnessChange === 'steady') {
        brightnessRows.push({ label: 'Change', value: 'Steady within noise' });
    } else if (brightnessChange === 'not_judged') {
        const reasons = setups.map((setup) => setup.reason ?? '').filter((reason) => !!reason).join(' ');
        brightnessRows.push({ label: 'Change', value: 'Not judged', title: reasons || undefined });
    }
    if (hasSearchResult) {
        const tooFew = [periodogram, transitCandidate].some((result) => result?.verdict === 'insufficient_data');
        let periodValue = tooFew ? 'Too few measurements' : 'None found';
        if (periodogramIsSignificant) {
            const period = formatPeriod(periodogram.bestPeriodDays);
            periodValue = periodogram.verdict === 'detected' ? period : `${period} · possible`;
        }
        brightnessRows.push({ label: 'Period', value: periodValue });
    }
    if (transitIsSignificant) {
        const period = formatPeriod(transitCandidate.periodDays);
        brightnessRows.push({
            label: 'Dips',
            value: transitCandidate.verdict === 'detected' ? `Every ${period}` : `Every ${period} · possible`,
        });
    }

    // A short line for the panel, and the fuller explanation for its tooltip.
    let periodSearchNote = '';
    let periodSearchNoteDetail = '';
    if (!hasSearchResult && pointCount > 0) {
        if (!canRunPeriodSearch) {
            periodSearchNote = `Too few measurements for a period search; this star has ${pointCount}.`;
        } else {
            periodSearchNote = 'The period search has not been run yet.';
            periodSearchNoteDetail =
                `It would search ${pointCount} measurements` +
                (timeSpanText ? ` spanning ${timeSpanText}` : '') +
                ', so it can only find patterns shorter than that span.' +
                (!canRunTransitSearch ? ' The repeating-dip search needs more measurements.' : '');
        }
    }
    const showBrightness = brightnessRows.length > 0 || !!periodSearchNote || canAnalyze || !!analysisError;

    const missingCycle = periodogram && !periodogramIsSignificant ? describeMissingPattern(periodogram, 'peak') : null;
    const missingDip =
        transitCandidate && !transitIsSignificant ? describeMissingPattern(transitCandidate, 'repeating dip') : null;
    const hasDetails = hasSpectrum || setups.length > 0 || hasSearchResult;

    return (
        <div className="stellar-analysis-details">
            {qualitySection}

            {kindRows.length > 0 && (
                <div className="stellar-analysis-details__section">
                    <div className="stellar-analysis-details__section-title">
                        {isGlowingGas ? 'What kind of object' : 'What kind of star'}
                    </div>
                    <div className="stellar-analysis-details__grid">
                        {kindRows.map((row) => (
                            <DetailRow key={row.label} label={row.label} value={row.value} title={row.title} />
                        ))}
                    </div>
                    {kindNote && <p className="stellar-analysis-details__note">{kindNote}</p>}
                </div>
            )}

            {testedFeatures.length > 0 && (
                <div className="stellar-analysis-details__section">
                    <div className="stellar-analysis-details__section-title">Lines found</div>
                    <div className="stellar-analysis-details__grid">
                        {foundLines.length > 0 ? (
                            foundLines.map((feature) => {
                                const brightLine = !isGlowingGas && feature.lineType === 'emission' ? ' (bright line)' : '';
                                return (
                                    <DetailRow
                                        key={`${feature.name}|${feature.lineType}`}
                                        label={`${plainFeatureName(feature.name)}${brightLine}`}
                                        value={feature.verdict === 'detected' ? 'Found' : 'Possible'}
                                        title={describeFeatureDetail(feature).explanation}
                                    />
                                );
                            })
                        ) : (
                            <DetailRow label="Lines" value="None found" />
                        )}
                    </div>
                    {nebulaLines.length > 0 && (
                        <p
                            className="stellar-analysis-details__note"
                            title="The glowing gas beside the star shows these lines too, so they are not counted as the star's own."
                        >
                            Nebula light: {nebulaLines.map((feature) => plainFeatureName(feature.name)).join(', ')}
                        </p>
                    )}
                </div>
            )}

            {showBrightness && (
                <div className="stellar-analysis-details__section">
                    <div className="stellar-analysis-details__section-title">Brightness</div>
                    {brightnessRows.length > 0 && (
                        <div className="stellar-analysis-details__grid">
                            {brightnessRows.map((row) => (
                                <DetailRow key={row.label} label={row.label} value={row.value} title={row.title} />
                            ))}
                        </div>
                    )}
                    {periodSearchNote && (
                        <p className="stellar-analysis-details__note" title={periodSearchNoteDetail || undefined}>
                            {periodSearchNote}
                        </p>
                    )}
                    {analysisError && (
                        <p className="stellar-analysis-details__note stellar-analysis-details__note--error">{analysisError}</p>
                    )}
                    {canAnalyze && (
                        <Button
                            variant="secondary"
                            size="small"
                            className="stellar-analysis-details__run-btn"
                            onClick={onAnalyze}
                            disabled={isAnalyzing}
                        >
                            {isAnalyzing ? 'Analyzing…' : 'Run period analysis'}
                        </Button>
                    )}
                </div>
            )}

            {hasDetails && (
                <details className="stellar-analysis-details__measurements">
                    <summary>Measurement details</summary>
                    <div className="stellar-analysis-details__measurements-body">
                        {hasSpectrum && !isGlowingGas && (
                            <div className="stellar-analysis-details__group">
                                <DetailHeading
                                    text="Star type"
                                    info="Compares this spectrum's shape against reference stars, O (hottest) to M (coolest). The range is where the type lies with 68% likelihood. The likelihood is how sure the library is that the class letter is right. Only the class letter is reported, because this spectrograph cannot measure the number after it. A value that was not measured is left out."
                                />
                                <div className="stellar-analysis-details__grid">
                                    <DetailRow
                                        label="Type"
                                        value={classification ? classification.spectralClass : 'None'}
                                        title="The class of the reference star whose shape is closest to this spectrum."
                                    />
                                    {classification?.rangeText && (
                                        <DetailRow
                                            label="68% range"
                                            value={classification.rangeText}
                                            title="The range of types that holds the true type with 68% likelihood."
                                        />
                                    )}
                                    {classification?.probabilityText && (
                                        <DetailRow
                                            label="Class likelihood"
                                            value={classification.probabilityText}
                                            title="How likely it is that the class letter is right."
                                        />
                                    )}
                                    {measuredReddeningText !== MISSING_VALUE_TEXT && (
                                        <DetailRow
                                            label="Reddening"
                                            value={measuredReddeningText}
                                            title="How much dust between us and the star has reddened its light, E(B-V), with its 68% range. It is given only once it has been checked across all stars."
                                        />
                                    )}
                                    {redshiftText && (
                                        <DetailRow
                                            label="Redshift"
                                            value={redshiftText}
                                            title="How far the lines moved toward red, as a fraction of their wavelength, with its error bar."
                                        />
                                    )}
                                </div>
                            </div>
                        )}

                        {isGlowingGas && (
                            <div className="stellar-analysis-details__group">
                                <DetailHeading
                                    text="Glowing gas"
                                    info="This spectrum is made of bright emission lines, like a nebula, not the smooth glow with dark dips of a star, so no star type is given. The lines are as wide as the object is across, so nearby lines run together and are listed as one blend. Line strengths are not compared, because the red end of the spectrum is not reliable."
                                />
                                <div className="stellar-analysis-details__grid">
                                    <DetailRow
                                        label="Redshift"
                                        value={redshiftText ?? MISSING_VALUE_TEXT}
                                        title="How far the lines moved toward red, as a fraction of their wavelength, with its error bar."
                                    />
                                </div>
                            </div>
                        )}

                        {hasSpectrum && hasCatalogValues && (
                            <div className="stellar-analysis-details__group">
                                <DetailHeading
                                    text="Catalog comparison"
                                    info="Values that star catalogs list, shown next to what this spectrum gives. They are only for comparison: they are never used to find the type, the reddening or the lines. A difference is a reason to look closer, for example at light from a neighboring star."
                                />
                                <table className="stellar-analysis-details__table stellar-analysis-details__table--comparison">
                                    <thead>
                                        <tr>
                                            <th>Value</th>
                                            <th title="Measured from this star's own spectrum.">This spectrum</th>
                                            <th title="Listed by the catalog, for comparison only.">Catalog</th>
                                            <th>Catalog source</th>
                                        </tr>
                                    </thead>
                                    <tbody>
                                        <tr>
                                            <td className="feature-name-cell">Type</td>
                                            <td>{classification ? classification.spectralClass : MISSING_VALUE_TEXT}</td>
                                            <td>{catalogTypeText}</td>
                                            <td>{catalogTypeText === MISSING_VALUE_TEXT ? MISSING_VALUE_TEXT : (astronomyData?.catalogSource || MISSING_VALUE_TEXT)}</td>
                                        </tr>
                                        <tr>
                                            <td className="feature-name-cell">Reddening</td>
                                            <td>{measuredReddeningText}</td>
                                            <td>{catalogReddeningText}</td>
                                            <td>{catalogReddeningText === MISSING_VALUE_TEXT ? MISSING_VALUE_TEXT : 'Gaia DR3'}</td>
                                        </tr>
                                    </tbody>
                                </table>
                                {comparisonNotes.map((note) => (
                                    <div key={note} className="stellar-analysis-details__note">
                                        <span className="analysis-value--caution">{note}</span>
                                    </div>
                                ))}
                            </div>
                        )}

                        {emissionLines.length > 0 && (
                            <div className="stellar-analysis-details__group">
                                <DetailHeading
                                    text="Emission lines"
                                    info="Bright humps in the spectrum where glowing gas gives off light. Height is how far the hump rises above the spectrum around it. Hover a row for its other numbers and what its result means."
                                />
                                {listedEmissionLines.length > 0 ? (
                                    <FeatureTable features={listedEmissionLines} depthTitle="How far the hump rises above the spectrum around it." depthLabel="Height" />
                                ) : (
                                    <div className="stellar-analysis-details__empty-note">No detected emission lines</div>
                                )}
                            </div>
                        )}

                        {featureGroups.absorption.length > 0 && (
                            <div className="stellar-analysis-details__group">
                                <DetailHeading
                                    text="Absorption features"
                                    info="Dips in the spectrum where an element absorbs light. Blue lines on the plot are found features; red lines are dips that could not be measured. Depth is how far the dip goes below the spectrum around it, with its 68% range. Hover a row for its other numbers and what its result means."
                                />
                                {listedFeatures.length > 0 ? (
                                    <FeatureTable features={listedFeatures} depthTitle="How far the dip goes below the spectrum around it, with its 68% range." depthLabel="Depth" />
                                ) : (
                                    <div className="stellar-analysis-details__empty-note">No detected features</div>
                                )}
                            </div>
                        )}

                        {setups.length > 0 && (
                            <div className="stellar-analysis-details__group">
                                <DetailHeading
                                    text="Variability by setup"
                                    info="Whether the star's brightness changes, measured separately for each telescope, camera and filter setup. 'Chance of noise' is how often a constant star would scatter this much. Hover a row for the corrected chance: that chance after allowing for the many stars tested. Lower is more convincing."
                                />
                                <table className="stellar-analysis-details__table">
                                    <thead>
                                        <tr>
                                            <th>Setup</th>
                                            <th title="How many brightness measurements the setup has.">Points</th>
                                            <th title="Chance that a constant star scatters this much by noise alone. Hover a row for the corrected chance.">
                                                Chance of noise
                                            </th>
                                        </tr>
                                    </thead>
                                    <tbody>
                                        {setups.map((setup) => (
                                            <tr key={`${setup.configurationId}|${setup.filter}`} title={describeSetupRow(setup)}>
                                                <td>{setupName(setup, configurations)}</td>
                                                <td>{setup.pointCount}</td>
                                                <td>{setup.reason ? 'Not judged' : formatFalseAlarmProbability(setup.pValue)}</td>
                                            </tr>
                                        ))}
                                    </tbody>
                                </table>
                            </div>
                        )}

                        {periodogram && (
                            <div className="stellar-analysis-details__group">
                                <DetailHeading
                                    text="Smooth cycle"
                                    info="A Lomb-Scargle search: finds brightness that rises and falls regularly, like a pulsating star. 'Chance of noise' is how often random scatter would make a pattern this strong; lower is more convincing."
                                />
                                <div className="stellar-analysis-details__grid">
                                    {periodogramIsSignificant ? (
                                        <>
                                            <DetailRow
                                                label={periodogram.verdict === 'detected' ? 'Detected period' : 'Possible period'}
                                                value={formatPeriod(periodogram.bestPeriodDays)}
                                            />
                                            <DetailRow
                                                label="Chance of noise"
                                                value={formatFalseAlarmProbability(periodogram.falseAlarmProbability)}
                                                title="How often random scatter would make a pattern this strong. Lower is more convincing."
                                            />
                                            <DetailRow
                                                label="Cycles seen"
                                                value={
                                                    periodogram.cyclesObserved !== null && periodogram.cyclesObserved !== undefined
                                                        ? periodogram.cyclesObserved.toFixed(1)
                                                        : 'n/a'
                                                }
                                                title="How many full cycles fit in the time observed. More is more convincing."
                                            />
                                        </>
                                    ) : (
                                        missingCycle && (
                                            <DetailRow label="Result" value={missingCycle.value} title={missingCycle.explanation} />
                                        )
                                    )}
                                </div>
                            </div>
                        )}

                        {transitCandidate && (
                            <div className="stellar-analysis-details__group">
                                <DetailHeading
                                    text="Repeating dip"
                                    info="A Box-fitting Least Squares search: finds brightness that drops at regular intervals, like a planet crossing its star or two stars eclipsing each other. 'Chance of noise' is how often random scatter would make a dip pattern this strong; lower is more convincing."
                                />
                                <div className="stellar-analysis-details__grid">
                                    {transitIsSignificant ? (
                                        <>
                                            <DetailRow
                                                label={transitCandidate.verdict === 'detected' ? 'Detected period' : 'Possible period'}
                                                value={formatPeriod(transitCandidate.periodDays)}
                                            />
                                            <DetailRow
                                                label="Depth"
                                                value={`${Number(transitCandidate.transitDepthMag).toFixed(4)} mag`}
                                                title="How much the star dims during a dip, in magnitudes."
                                            />
                                            <DetailRow
                                                label="Duration"
                                                value={`${Number(transitCandidate.transitDurationHours).toFixed(2)} hrs`}
                                                title="How long each dip lasts."
                                            />
                                            <DetailRow
                                                label="Dips seen"
                                                value={`${transitCandidate.transitCount} (${transitCandidate.pointsInTransit} measurements)`}
                                                title="How many separate dips were seen, and how many measurements fall inside them."
                                            />
                                            <DetailRow
                                                label="Chance of noise"
                                                value={formatFalseAlarmProbability(transitCandidate.falseAlarmProbability)}
                                                title="How often random scatter would make a dip pattern this strong. Lower is more convincing."
                                            />
                                        </>
                                    ) : (
                                        missingDip && <DetailRow label="Result" value={missingDip.value} title={missingDip.explanation} />
                                    )}
                                </div>
                            </div>
                        )}
                    </div>
                </details>
            )}
        </div>
    );
};
