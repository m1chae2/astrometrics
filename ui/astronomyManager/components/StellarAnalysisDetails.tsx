/**
 * @fileoverview Detailed analytical metrics component in AstronomyManager: the
 * quality statements about the star's results, a light curve summary, the spectrum's measured type and tested lines, the
 * catalog values shown beside them for comparison, the variability of each setup, and the Lomb-Scargle periodogram and Box-fitting Least Squares (BLS) transit parameters.
 */

import React from 'react';
import '../styles/astronomyManager.css';
import {
    MISSING_VALUE_TEXT,
    catalogComparisonNotes,
    describeClassification,
    describeFeatureDetail,
    describeMissingPattern,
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
    shortFeatureName,
    splitFeaturesForTable,
} from '../../common/utils/starDisplayFormat';
import { StarSetupVariabilityTransfer, StarSpectralFeatureTransfer } from '../../common/types/backendTypes';
import { useOptionalTargetContext } from '../../common/context/TargetContext';
import { Button } from '../../common/components/Button';
import { InfoButton } from '../../common/components/InfoButton';
import { QualityChip } from '../../common/components/quality/QualityChip';

/**
 * A false-alarm probability above this means a pattern this strong would show up
 * by chance more than 1 time in 100, so the period is not trustworthy.
 */
const SIGNIFICANT_FALSE_ALARM_PROBABILITY = 0.01;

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
 * The columns of a table of tested lines: result, rest and measured wavelength, depth with its range, equivalent
 * width, significance and p-value.
 */
const FeatureTable: React.FC<{
    features: StarSpectralFeatureTransfer[];
    depthLabel: string;
    depthTitle: string;
}> = ({ features, depthLabel, depthTitle }) => (
    <div className="stellar-analysis-details__table-wrapper">
        <table className="stellar-analysis-details__table">
            <thead>
                <tr>
                    <th>Line</th>
                    <th>Result</th>
                    <th title="Where the line sits in a lab, at rest.">Rest</th>
                    <th title="Where the line was found in this spectrum.">Found at</th>
                    <th title={depthTitle}>{depthLabel}</th>
                    <th title="The width of continuum that holds the same area as the line.">Eq. width</th>
                    <th title="The depth divided by its error bar.">Sigma</th>
                    <th title="Chance that noise alone gives a feature this strong.">Chance of noise</th>
                </tr>
            </thead>
            <tbody>
                {features.map((feature) => {
                    const detail = describeFeatureDetail(feature);
                    return (
                        <tr key={`${feature.name}|${feature.lineType}`} className={`feature-row feature-row--${feature.verdict}`}>
                            <td className="feature-name-cell">{shortFeatureName(feature.name)}</td>
                            <td title={detail.explanation}>{detail.label}</td>
                            <td>{formatWavelength(feature.restWavelength)}</td>
                            <td>{formatWavelength(feature.measuredWavelength)}</td>
                            <td>{feature.verdict === 'detected' || feature.verdict === 'possible' ? formatFeatureDepth(feature) : MISSING_VALUE_TEXT}</td>
                            <td>{formatEquivalentWidth(feature)}</td>
                            <td>{formatFeatureSignificance(feature)}</td>
                            <td>{formatFeaturePValue(feature)}</td>
                        </tr>
                    );
                })}
            </tbody>
        </table>
    </div>
);

/**
 * Renders the quality statements, a light curve summary, spectrum classification, tested lines, variability by setup,
 * and periodogram and BLS analysis details.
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
    const emissionLineTable = splitFeaturesForTable(emissionLines);
    const listedEmissionLines = emissionLineTable.shown;
    const featureTable = splitFeaturesForTable(featureGroups.absorption);
    const listedFeatures = featureTable.shown;
    const setups = (photometry?.setups ?? []) as StarSetupVariabilityTransfer[];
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

    // A short line for the panel, and the fuller explanation for its tooltip.
    let periodSearchNote = '';
    let periodSearchNoteDetail = '';
    if (!hasSearchResult && pointCount > 0) {
        if (!canRunPeriodSearch) {
            periodSearchNote = `Too few measurements for a period search; this star has ${pointCount}.`;
        } else {
            periodSearchNote = 'Not run yet.';
            periodSearchNoteDetail =
                `It would search ${pointCount} measurements` +
                (timeSpanText ? ` spanning ${timeSpanText}` : '') +
                ', so it can only find patterns shorter than that span.' +
                (!canRunTransitSearch ? ' The repeating-dip search needs more measurements.' : '');
        }
    }

    const missingCycle = periodogram && !periodogramIsSignificant ? describeMissingPattern(periodogram, 'peak') : null;
    const missingDip =
        transitCandidate && !transitIsSignificant ? describeMissingPattern(transitCandidate, 'repeating dip') : null;

    return (
        <div className="stellar-analysis-details">
            {qualitySection}
            {pointCount > 0 && (
                <div className="stellar-analysis-details__section">
                    <div className="stellar-analysis-details__section-title">Light Curve</div>
                    <div className="stellar-analysis-details__grid">
                        <div className="analysis-row" title="How many brightness measurements were made.">
                            <span className="analysis-label">Measurements:</span>
                            <span className="analysis-value">{pointCount}</span>
                        </div>
                        {timeSpanText && (
                            <div className="analysis-row" title="Time from the first measurement to the last.">
                                <span className="analysis-label">Time span:</span>
                                <span className="analysis-value">{timeSpanText}</span>
                            </div>
                        )}
                    </div>
                </div>
            )}

            {hasSpectrum && !isGlowingGas && (
                <div className="stellar-analysis-details__section">
                    <div className="stellar-analysis-details__section-title">
                        Stellar Classification
                        <InfoTip text="Compares this spectrum's shape against reference stars, O (hottest) to M (coolest). The range is where the type lies with 68% likelihood. The likelihood is how sure the library is that the class letter is right. Only the class letter is reported, because this spectrograph cannot measure the number after it. A value that was not measured is left out." />
                    </div>
                    <div className="stellar-analysis-details__grid">
                        <div className="analysis-row" title="The class of the reference star whose shape is closest to this spectrum.">
                            <span className="analysis-label">Type:</span>
                            <span className="analysis-value">{classification ? classification.spectralClass : 'None'}</span>
                        </div>
                        {classification ? (
                            <>
                                {classification.rangeText && (
                                    <div className="analysis-row" title="The range of types that holds the true type with 68% likelihood.">
                                        <span className="analysis-label">68% range:</span>
                                        <span className="analysis-value">{classification.rangeText}</span>
                                    </div>
                                )}
                                {classification.probabilityText && (
                                    <div className="analysis-row" title="How likely it is that the class letter is right.">
                                        <span className="analysis-label">Class likelihood:</span>
                                        <span className="analysis-value">{classification.probabilityText}</span>
                                    </div>
                                )}
                                {classificationNote && (
                                    <div className="analysis-row" title="What to keep in mind about this type.">
                                        <span className="analysis-label">Notes:</span>
                                        <span className="analysis-value">{classificationNote}</span>
                                    </div>
                                )}
                            </>
                        ) : (
                            <div className="analysis-row" title="Why no type was found from this spectrum.">
                                <span className="analysis-label">Reason:</span>
                                <span className="analysis-value">{classificationNote || 'No reason was given.'}</span>
                            </div>
                        )}
                        {measuredReddeningText !== MISSING_VALUE_TEXT && (
                            <div
                                className="analysis-row"
                                title="How much dust between us and the star has reddened its light, E(B-V), with its 68% range. It is given only once it has been checked across all stars."
                            >
                                <span className="analysis-label">Reddening:</span>
                                <span className="analysis-value">{measuredReddeningText}</span>
                            </div>
                        )}
                        {redshiftText && (
                            <div className="analysis-row" title="How far the lines moved toward red, as a fraction of their wavelength, with its error bar.">
                                <span className="analysis-label">Redshift:</span>
                                <span className="analysis-value">{redshiftText}</span>
                            </div>
                        )}
                    </div>
                </div>
            )}

            {isGlowingGas && (
                <div className="stellar-analysis-details__section">
                    <div className="stellar-analysis-details__section-title">
                        Glowing Gas
                        <InfoTip text="This spectrum is made of bright emission lines, like a nebula, not the smooth glow with dark dips of a star, so no star type is given. The lines are as wide as the object is across, so nearby lines run together and are listed as one blend. Line strengths are not compared, because the red end of the spectrum is not reliable." />
                    </div>
                    <div className="stellar-analysis-details__grid">
                        <div className="analysis-row" title="Two or more emission lines were found well above the noise.">
                            <span className="analysis-label">Result:</span>
                            <span className="analysis-value">Emission-line source</span>
                        </div>
                        <div className="analysis-row" title="How far the lines moved toward red, as a fraction of their wavelength, with its error bar.">
                            <span className="analysis-label">Redshift:</span>
                            <span className="analysis-value">{redshiftText ?? MISSING_VALUE_TEXT}</span>
                        </div>
                    </div>
                </div>
            )}

            {hasSpectrum && hasCatalogValues && (
                <div className="stellar-analysis-details__section">
                    <div className="stellar-analysis-details__section-title">
                        Catalog Comparison
                        <InfoTip text="Values that star catalogs list, shown next to what this spectrum gives. They are only for comparison: they are never used to find the type, the reddening or the lines. A difference is a reason to look closer, for example at light from a neighboring star." />
                    </div>
                    <div className="stellar-analysis-details__table-wrapper">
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
                    </div>
                    {comparisonNotes.map((note) => (
                        <div key={note} className="stellar-analysis-details__note">
                            <span className="analysis-value--caution">{note}</span>
                        </div>
                    ))}
                </div>
            )}

            {emissionLines.length > 0 && (
                <div className="stellar-analysis-details__section">
                    <div className="stellar-analysis-details__section-title">
                        Emission Lines
                        <InfoTip text="Bright humps in the spectrum where glowing gas gives off light. Height is how far the hump rises above the spectrum around it. Hover a result for what it means." />
                    </div>
                    {listedEmissionLines.length > 0 ? (
                        <FeatureTable features={listedEmissionLines} depthTitle="How far the hump rises above the spectrum around it." depthLabel="Height" />
                    ) : (
                        <div className="stellar-analysis-details__empty-note">No detected emission lines</div>
                    )}
                </div>
            )}

            {featureGroups.absorption.length > 0 && (
                <div className="stellar-analysis-details__section">
                    <div className="stellar-analysis-details__section-title">
                        Absorption Features
                        <InfoTip text="Dips in the spectrum where an element absorbs light. Blue lines on the plot are found features; red lines are dips that could not be measured. Depth is how far the dip goes below the spectrum around it, with its 68% range. Hover a result for what it means." />
                    </div>
                    {listedFeatures.length > 0 ? (
                        <FeatureTable features={listedFeatures} depthTitle="How far the dip goes below the spectrum around it, with its 68% range." depthLabel="Depth" />
                    ) : (
                        <div className="stellar-analysis-details__empty-note">No detected features</div>
                    )}
                </div>
            )}

            {setups.length > 0 && (
                <div className="stellar-analysis-details__section">
                    <div className="stellar-analysis-details__section-title">
                        Variability by Setup
                        <InfoTip text="Whether the star's brightness changes, measured separately for each telescope, camera and filter setup. 'Chance of noise' is how often a constant star would scatter this much. 'Corrected' is that chance after allowing for the many stars tested; lower is more convincing." />
                    </div>
                    <div className="stellar-analysis-details__table-wrapper">
                        <table className="stellar-analysis-details__table">
                            <thead>
                                <tr>
                                    <th>Setup</th>
                                    <th title="How many brightness measurements the setup has.">Points</th>
                                    <th title="Chance that a constant star scatters this much by noise alone.">Chance of noise</th>
                                    <th title="The same chance after allowing for the number of stars tested.">Corrected</th>
                                </tr>
                            </thead>
                            <tbody>
                                {setups.map((setup) => (
                                    <tr key={`${setup.configurationId}|${setup.filter}`} title={setup.reason ?? (setup.notes ?? []).join(' ')}>
                                        <td className="feature-name-cell">
                                            {[setup.configurationId, setup.filter].filter((part) => !!part).join(' · ') || 'Unknown setup'}
                                        </td>
                                        <td>{setup.pointCount}</td>
                                        <td>{setup.reason ? 'Not judged' : formatFalseAlarmProbability(setup.pValue)}</td>
                                        <td>{setup.reason ? '–' : formatFalseAlarmProbability(setup.qValue)}</td>
                                    </tr>
                                ))}
                            </tbody>
                        </table>
                    </div>
                </div>
            )}

            {hasSearchResult && (
                <div className="stellar-analysis-details__section">
                    <div className="stellar-analysis-details__section-title">
                        Repeating Patterns
                        <InfoTip text="Looks for brightness that rises and falls, or dips, on a regular schedule. 'Chance of noise' is how often random scatter would make a pattern this strong; lower is more convincing." />
                    </div>

                    {periodogram && (
                        <div className="stellar-analysis-details__result">
                            <div
                                className="stellar-analysis-details__result-title"
                                title="A Lomb-Scargle search: finds brightness that rises and falls regularly, like a pulsating star."
                            >
                                Smooth cycle
                            </div>
                            {periodogramIsSignificant ? (
                                <div className="stellar-analysis-details__grid">
                                    <div className="analysis-row">
                                        <span className="analysis-label">{periodogram.verdict === 'detected' ? 'Detected period:' : 'Possible period:'}</span>
                                        <span className="analysis-value">
                                            {formatPeriod(periodogram.bestPeriodDays)}
                                        </span>
                                    </div>
                                    <div
                                        className="analysis-row"
                                        title="How often random scatter would make a pattern this strong. Lower is more convincing."
                                    >
                                        <span className="analysis-label">Chance of noise:</span>
                                        <span className="analysis-value">{formatFalseAlarmProbability(periodogram.falseAlarmProbability)}</span>
                                    </div>
                                    <div
                                        className="analysis-row"
                                        title="How many full cycles fit in the time observed. More is more convincing."
                                    >
                                        <span className="analysis-label">Cycles seen:</span>
                                        <span className="analysis-value">{periodogram.cyclesObserved !== null && periodogram.cyclesObserved !== undefined ? periodogram.cyclesObserved.toFixed(1) : 'n/a'}</span>
                                    </div>
                                </div>
                            ) : (
                                missingCycle && (
                                    <div className="stellar-analysis-details__grid">
                                        <div className="analysis-row" title={missingCycle.explanation}>
                                            <span className="analysis-label">Result:</span>
                                            <span className="analysis-value">{missingCycle.value}</span>
                                        </div>
                                    </div>
                                )
                            )}
                        </div>
                    )}

                    {transitCandidate && (
                        <div className="stellar-analysis-details__result">
                            <div
                                className="stellar-analysis-details__result-title"
                                title="Brightness drops at regular intervals, like a planet crossing its star or two stars eclipsing each other."
                            >
                                Repeating dip
                            </div>
                            {transitIsSignificant ? (
                                <div className="stellar-analysis-details__grid">
                                    <div className="analysis-row">
                                        <span className="analysis-label">{transitCandidate.verdict === 'detected' ? 'Detected period:' : 'Possible period:'}</span>
                                        <span className="analysis-value">{formatPeriod(transitCandidate.periodDays)}</span>
                                    </div>
                                    <div className="analysis-row" title="How much the star dims during a dip, in magnitudes.">
                                        <span className="analysis-label">Depth:</span>
                                        <span className="analysis-value">{Number(transitCandidate.transitDepthMag).toFixed(4)} mag</span>
                                    </div>
                                    <div className="analysis-row" title="How long each dip lasts.">
                                        <span className="analysis-label">Duration:</span>
                                        <span className="analysis-value">{Number(transitCandidate.transitDurationHours).toFixed(2)} hrs</span>
                                    </div>
                                    <div className="analysis-row" title="How many separate dips were seen, and how many measurements fall inside them.">
                                        <span className="analysis-label">Dips seen:</span>
                                        <span className="analysis-value">{transitCandidate.transitCount} ({transitCandidate.pointsInTransit} measurements)</span>
                                    </div>
                                    <div
                                        className="analysis-row"
                                        title="How often random scatter would make a dip pattern this strong. Lower is more convincing."
                                    >
                                        <span className="analysis-label">Chance of noise:</span>
                                        <span className="analysis-value">{formatFalseAlarmProbability(transitCandidate.falseAlarmProbability)}</span>
                                    </div>
                                </div>
                            ) : (
                                missingDip && (
                                    <div className="stellar-analysis-details__grid">
                                        <div className="analysis-row" title={missingDip.explanation}>
                                            <span className="analysis-label">Result:</span>
                                            <span className="analysis-value">{missingDip.value}</span>
                                        </div>
                                    </div>
                                )
                            )}
                        </div>
                    )}
                </div>
            )}

            {(periodSearchNote || canAnalyze || analysisError) && (
                <div className="stellar-analysis-details__section">
                    <div className="stellar-analysis-details__section-title">Period Search</div>
                    {periodSearchNote && (
                        <div className="stellar-analysis-details__note" title={periodSearchNoteDetail || undefined}>
                            {periodSearchNote}
                        </div>
                    )}
                    {analysisError && (
                        <div className="stellar-analysis-details__note stellar-analysis-details__note--error">
                            {analysisError}
                        </div>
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
        </div>
    );
};
