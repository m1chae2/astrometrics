/**
 * @file ImageQualityPanel.tsx
 * @description The Image Quality panel beside Last Image: four measurements of the picture shown there,
 * each yellow when it is off, and one word on the picture in the panel's head. A picture of spectra has three
 * measurements of its own. A value that is not known, or that belongs to another picture, shows a dash. While
 * a new picture is being measured the head says Processing; for a picture with nothing to measure, such as a
 * dark, it says nothing. The backend measures and judges.
 */
import React, { useEffect, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { callBackend } from '../common/services/backendApi';
import { BackendError } from '../common/services/backendError';
import { useIsDisplayActive } from '../common/context/DisplayActiveContext';
import { SectionPanel } from '../common/components/SectionPanel';
import { StatusChip } from '../common/components/StatusChip';
import { UI_EVENTS, type ImageQuality } from '../common/types/backendTypes';
import { socketClient } from '../common/utils/socketClient';
import './ImageQualityPanel.css';

/** The rows: their names, where their value and its judgment are, and how a value is written. */
interface Row {
    name: string;
    value: 'star_width_arcsec' | 'drift_px' | 'saturated_stars_percent' | 'camera_noise_percent'
        | 'spectrum_brightness_percent' | 'spectrum_width_px';
    isOff?: 'star_width_is_off' | 'drift_is_off' | 'saturated_stars_is_off' | 'camera_noise_is_off'
        | 'spectrum_brightness_is_off';
    write: (value: number) => string;
}

/** The rows for a picture of stars. */
const STAR_ROWS: Row[] = [
    { name: 'Star width', value: 'star_width_arcsec', isOff: 'star_width_is_off', write: (v) => `${v.toFixed(1)}″` },
    { name: 'Drift', value: 'drift_px', isOff: 'drift_is_off', write: (v) => `${v.toFixed(1)} px` },
    {
        name: 'Saturated stars', value: 'saturated_stars_percent', isOff: 'saturated_stars_is_off',
        write: (v) => `${Math.round(v)}%`,
    },
    {
        name: 'Camera noise', value: 'camera_noise_percent', isOff: 'camera_noise_is_off',
        write: (v) => `${Math.round(v)}%`,
    },
];

/** The rows for a picture of spectra, whose stars are streaks. */
const SPECTRUM_ROWS: Row[] = [
    {
        name: 'Spectrum brightness', value: 'spectrum_brightness_percent', isOff: 'spectrum_brightness_is_off',
        write: (v) => `${Math.round(v)}%`,
    },
    { name: 'Spectrum width', value: 'spectrum_width_px', write: (v) => `${v.toFixed(1)} px` },
    { name: 'Drift', value: 'drift_px', write: (v) => `${v.toFixed(1)} px` },
];

/** The words for the library's check of a picture. An unknown one is not shown. */
const VERDICT_WORDS: Record<string, string> = {
    good: 'Good',
    clouded: 'Clouds',
    trailed: 'Trailed',
    out_of_focus: 'Out of focus',
    drifting: 'Drifting',
};

/** How long a new picture may take to be measured. Some never are. */
const PROCESSING_LIMIT_MS = 60_000;

/**
 * Shows the quality of one picture.
 * @param props ``picture`` is the file of the picture in Last Image, or null before there is one.
 * @return The panel.
 */
export const ImageQualityPanel: React.FC<{ picture: string | null }> = ({ picture }) => {
    const isDisplayActive = useIsDisplayActive();
    // A backend from before this panel has no such method: it is asked once and then left alone.
    const [isMissing, setIsMissing] = useState(false);
    /** The picture that was waited for long enough. */
    const [givenUpOn, setGivenUpOn] = useState<string | null>(null);
    const { data, refetch } = useQuery<ImageQuality | null>({
        queryKey: ['image-quality', picture],
        queryFn: async () => {
            try {
                return await callBackend('images:last_quality', {}, { silent: true });
            } catch (error) {
                if (error instanceof BackendError && error.code === 'not_found') setIsMissing(true);
                throw error;
            }
        },
        enabled: isDisplayActive && !!picture && !isMissing,
        retry: false,
        refetchOnWindowFocus: false,
    });
    useEffect(() => {
        if (isMissing || !picture) return undefined;
        /** Reads again when a measurement has been stored. */
        const handleAction = (action: string) => {
            if (action === UI_EVENTS['quality:measured']) void refetch();
        };
        socketClient.on('action', handleAction);
        return () => { socketClient.off('action', handleAction); };
    }, [isMissing, picture, refetch]);
    useEffect(() => {
        if (!picture) return undefined;
        const timer = setTimeout(() => setGivenUpOn(picture), PROCESSING_LIMIT_MS);
        return () => clearTimeout(timer);
    }, [picture]);
    // Values of another picture never stand beside this one.
    const quality = data && data.path === picture ? data : null;
    /** Whether the last picture with values showed spectra. Its rows stay until the next one has values. */
    const [wasSpectral, setWasSpectral] = useState(false);
    const verdictWord = VERDICT_WORDS[quality?.verdict ?? ''];
    const hasValues = [...STAR_ROWS, ...SPECTRUM_ROWS].some((row) => typeof quality?.[row.value] === 'number');
    const isSpectral = hasValues ? !!quality?.is_spectral : wasSpectral;
    if (isSpectral !== wasSpectral) setWasSpectral(isSpectral);
    const isProcessing = !!picture && !isMissing && !verdictWord && !hasValues && givenUpOn !== picture
        && quality?.is_measurable !== false;

    return (
        <SectionPanel
            title="Image Quality"
            className="image-quality"
            headerContent={(
                <span className="image-quality__verdict">
                    {verdictWord && (
                        <StatusChip status={quality?.verdict === 'good' ? 'ok' : 'warning'} label={verdictWord} />
                    )}
                    {isProcessing && <StatusChip status="info" label="Processing" />}
                </span>
            )}
        >
            <dl className="image-quality__rows">
                {(isSpectral ? SPECTRUM_ROWS : STAR_ROWS).map((row) => {
                    const value = quality?.[row.value];
                    const isKnown = value !== null && value !== undefined;
                    const isOff = isKnown && !!row.isOff && !!quality?.[row.isOff];
                    return (
                        <div key={row.name} className="image-quality__row">
                            <dt>{row.name}</dt>
                            <dd className={isOff ? 'image-quality__off' : undefined}>
                                {isKnown ? row.write(value) : '–'}
                                {isOff && <span className="screen-reader-only">, off</span>}
                            </dd>
                        </div>
                    );
                })}
            </dl>
        </SectionPanel>
    );
};
