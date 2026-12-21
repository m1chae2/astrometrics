/**
 * @fileoverview The Stellar Analysis column of the Astronomy Manager. It answers in short label and
 * value rows: what kind of star it is (the probable type, its range, the confidence, the catalog type),
 * which lines its spectrum shows (each with its depth or height), and whether it has a
 * repeating brightness pattern (the period, the cycles observed and the dips). Every row shows always, and
 * a section hides when it has nothing to show. The panel shows no hover text.
 */

import React from 'react';
import '../styles/astronomyManager.css';
import {
    MISSING_VALUE_TEXT,
    describeClassification,
    formatCatalogSpectralType,
    formatFeatureDepth,
    formatPeriod,
    displayableFeatures,
    groupFeaturesByKind,
    isSignificantVerdict,
    plainFeatureName,
} from '../../common/utils/starDisplayFormat';
import { StarSpectralFeatureTransfer } from '../../common/types/backendTypes';
import { Button } from '../../common/components/Button';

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
 * One labeled value: a row of a summary section.
 * @param props The label and the value.
 * @return The row.
 */
const DetailRow: React.FC<{ label: string; value: React.ReactNode }> = ({ label, value }) => (
    <div className="analysis-row">
        <span className="analysis-label">{label}</span>
        <span className="analysis-value">{value}</span>
    </div>
);

/**
 * Words a found line: the verdict with its depth (absorption) or height (emission).
 * @param feature A detected or possible line.
 * @return For example "Possible · 14%", or just "Found" when no depth was measured.
 */
function describeFoundFeature(feature: StarSpectralFeatureTransfer): string {
    const verdict = feature.verdict === 'detected' ? 'Found' : 'Possible';
    const depth = formatFeatureDepth(feature);
    return depth === MISSING_VALUE_TEXT ? verdict : `${verdict} · ${depth}`;
}

/** One label and value row of a summary box. */
interface SummaryRow {
    label: string;
    value: string;
}

/**
 * Renders short rows on the kind of star, the lines found and the brightness.
 */
export const StellarAnalysisDetails: React.FC<StellarAnalysisDetailsProps> = ({
    astronomyData,
    onAnalyze,
    isAnalyzing = false,
    analysisError = null,
}) => {
    const photometry = astronomyData?.photometry;
    const periodogram = photometry?.periodogram;
    const transitCandidate = photometry?.transitCandidate;
    const spectroscopy = astronomyData?.spectroscopy;

    const timestamps: string[] = photometry?.timestamps ?? [];
    const pointCount = timestamps.length;

    const measuredSpectralType: string = spectroscopy?.selfDeterminedSpectralType || '';
    const testedFeatures = (spectroscopy?.features ?? []) as StarSpectralFeatureTransfer[];
    // A glowing-gas source (such as a nebula) is described by its emission lines, not by a star type.
    const isGlowingGas = spectroscopy?.isEmissionLineSource === true;
    const featureGroups = groupFeaturesByKind(displayableFeatures(testedFeatures));
    const nebulaLines = testedFeatures.filter((feature) => feature.verdict === 'nebula_light');
    // Emission and absorption features are listed apart. A section shows when a feature of its kind was tested
    // (the emission section also shows when nebula light was seen, so that its note has a place).
    const featureSections = [
        {
            title: 'Emission Features',
            found: featureGroups.emission.filter((feature) => isSignificantVerdict(feature.verdict)),
            visible: featureGroups.emission.length > 0 || nebulaLines.length > 0,
            showNebulaNote: nebulaLines.length > 0,
        },
        {
            title: 'Absorption Features',
            found: featureGroups.absorption.filter((feature) => isSignificantVerdict(feature.verdict)),
            visible: featureGroups.absorption.length > 0,
            showNebulaNote: false,
        },
    ].filter((section) => section.visible);
    const periodogramIsSignificant = isSignificantVerdict(periodogram?.verdict);
    const transitIsSignificant = isSignificantVerdict(transitCandidate?.verdict);
    const hasSearchResult = !!periodogram || !!transitCandidate;

    // A photometry run already searches the target's own star and its brightest stars. The button is for
    // any other star, so it is only offered while a star has no result.
    // The library says whether the light curve is long enough for each search.
    const canRunPeriodSearch = astronomyData?.canRunPeriodSearch === true;
    const canRunTransitSearch = astronomyData?.canRunTransitSearch === true;
    const canAnalyze = !!onAnalyze && canRunPeriodSearch && !hasSearchResult;

    const classification = describeClassification(spectroscopy);
    const wavelengthCount: number = spectroscopy?.wavelengthsAngstrom?.length ?? 0;
    const hasSpectrum =
        astronomyData?.hasSpectra === true ||
        wavelengthCount > 0 ||
        !!measuredSpectralType ||
        testedFeatures.length > 0 ||
        isGlowingGas;
    const catalogTypeText = formatCatalogSpectralType(astronomyData?.spectralType);

    if (pointCount === 0 && !hasSpectrum && !periodogram && !transitCandidate) {
        return (
            <div className="stellar-analysis-details">
                <div className="stellar-analysis-details__empty">
                    <span>This star has no light curve or spectrum to analyze.</span>
                </div>
            </div>
        );
    }

    // Star Classification: the class with plain words, then what the catalog lists.
    const kindRows: SummaryRow[] = [];
    if (isGlowingGas) {
        kindRows.push({ label: 'Object', value: 'Glowing gas (nebula)' });
    } else if (classification) {
        kindRows.push({ label: 'Probable type', value: classification.spectralClass });
        if (classification.rangeText) kindRows.push({ label: 'Range', value: classification.rangeText });
        if (classification.probabilityText) kindRows.push({ label: 'Confidence', value: classification.probabilityText });
        if (catalogTypeText !== MISSING_VALUE_TEXT) kindRows.push({ label: 'Catalog', value: catalogTypeText });
    } else if (hasSpectrum) {
        kindRows.push({ label: 'Probable type', value: 'Not found' });
    }

    // Brightness: the result of each search for a repeating pattern.
    const brightnessRows: SummaryRow[] = [];
    // Each search has its own row: Period for the periodogram, Dips for the transit (dip) search.
    if (periodogram) {
        let periodValue = 'None found';
        if (periodogramIsSignificant) {
            const period = formatPeriod(periodogram.bestPeriodDays);
            periodValue = periodogram.verdict === 'detected' ? period : `${period} · possible`;
        } else if (periodogram.verdict === 'insufficient_data') {
            periodValue = 'Too few measurements';
        }
        brightnessRows.push({ label: 'Period', value: periodValue });
        if (periodogramIsSignificant && periodogram.cyclesObserved !== null && periodogram.cyclesObserved !== undefined) {
            brightnessRows.push({ label: 'Cycles observed', value: Number(periodogram.cyclesObserved).toFixed(1) });
        }
    }
    if (transitCandidate) {
        let dipValue = 'None found';
        if (transitIsSignificant) {
            const period = formatPeriod(transitCandidate.periodDays);
            dipValue = transitCandidate.verdict === 'detected' ? `Every ${period}` : `Every ${period} · possible`;
        } else if (transitCandidate.verdict === 'insufficient_data') {
            dipValue = 'Too few measurements';
        }
        brightnessRows.push({ label: 'Dips', value: dipValue });
        if (transitIsSignificant) {
            brightnessRows.push({ label: 'Dip depth', value: `${Number(transitCandidate.transitDepthMag).toFixed(4)} mag` });
            brightnessRows.push({ label: 'Dip length', value: `${Number(transitCandidate.transitDurationHours).toFixed(2)} hrs` });
            if (transitCandidate.transitCount !== null && transitCandidate.transitCount !== undefined) {
                brightnessRows.push({ label: 'Dips seen', value: String(transitCandidate.transitCount) });
            }
        }
    }

    // A short line for the panel.
    let periodSearchNote = '';
    if (!hasSearchResult && pointCount > 0) {
        if (!canRunPeriodSearch) {
            periodSearchNote = `Too few measurements for a period analysis; this star has ${pointCount}.`;
        } else {
            periodSearchNote = 'The period analysis has not been run yet.';
        }
    }
    const showBrightness = brightnessRows.length > 0 || !!periodSearchNote || canAnalyze || !!analysisError;

    return (
        <div className="stellar-analysis-details">
            {kindRows.length > 0 && (
                <div className="stellar-analysis-details__section">
                    <div className="stellar-analysis-details__section-title">
                        {isGlowingGas ? 'What kind of object' : 'Star Classification'}
                    </div>
                    <div className="stellar-analysis-details__grid">
                        {kindRows.map((row) => (
                            <DetailRow key={row.label} label={row.label} value={row.value} />
                        ))}
                    </div>
                </div>
            )}

            {featureSections.map((section) => (
                <div key={section.title} className="stellar-analysis-details__section">
                    <div className="stellar-analysis-details__section-title">{section.title}</div>
                    <div className="stellar-analysis-details__grid">
                        {section.found.length > 0 ? (
                            section.found.map((feature) => (
                                <DetailRow
                                    key={`${feature.name}|${feature.lineType}`}
                                    label={plainFeatureName(feature.name)}
                                    value={describeFoundFeature(feature)}
                                />
                            ))
                        ) : (
                            <DetailRow label="Features" value="None found" />
                        )}
                    </div>
                    {section.showNebulaNote && (
                        <p className="stellar-analysis-details__note">
                            Nebula light: {nebulaLines.map((feature) => plainFeatureName(feature.name)).join(', ')}
                        </p>
                    )}
                </div>
            ))}

            {showBrightness && (
                <div className="stellar-analysis-details__section">
                    <div className="stellar-analysis-details__section-title">Brightness</div>
                    {brightnessRows.length > 0 && (
                        <div className="stellar-analysis-details__grid">
                            {brightnessRows.map((row) => (
                                <DetailRow key={row.label} label={row.label} value={row.value} />
                            ))}
                        </div>
                    )}
                    {periodSearchNote && (
                        <p className="stellar-analysis-details__note">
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
        </div>
    );
};
