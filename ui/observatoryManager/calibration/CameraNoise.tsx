/**
 * @file CameraNoise.tsx
 * @description The Noise tab of the calibration library: the gain and read noise of one camera for each of
 * its settings, and the window that measures them from the flats and biases in the library. A measurement is
 * shown first, and is written to the library only when the user presses Save.
 */

import React, { useEffect, useRef, useState } from 'react';
import { BaseModal } from '../../common/components/BaseModal';
import { Button } from '../../common/components/Button';
import { StatusChip, type StatusChipStatus } from '../../common/components/StatusChip';
import { TextInput } from '../../common/components/TextInput';
import type { CameraProfile } from '../../common/hooks/useEquipmentConfiguration';
import { callBackend } from '../../common/services/backendApi';
import {
    MeasurementStatus,
    NoiseEvidenceStatus,
    type CameraNoiseSetting,
    type SensorNoiseMeasurement,
} from '../../common/types/backendTypes';

/** The word and the chip look for how well a value is known. */
const EVIDENCE: Record<NoiseEvidenceStatus, { word: string; chip: StatusChipStatus }> = {
    [NoiseEvidenceStatus.MEASURED]: { word: 'Measured', chip: 'ok' },
    [NoiseEvidenceStatus.PARTLY_MEASURED]: { word: 'Partly measured', chip: 'info' },
    [NoiseEvidenceStatus.DESIGN_ESTIMATE]: { word: 'Tentative', chip: 'warning' },
};

/** The binning of frames taken without any. */
const NO_BINNING = '1x1';

/**
 * Gives a camera name without case, spaces and punctuation, so that two spellings of it are the same.
 * @param name The name.
 * @return The letters and digits, in lower case.
 */
const nameKey = (name: string): string => name.toLowerCase().replace(/[^\p{L}\p{N}]/gu, '');

/**
 * Finds the settings of a camera that the library names. An image header can spell the name in its own way.
 * @param cameras The cameras in the settings.
 * @param libraryName The name in the library.
 * @return The camera, or undefined when the settings do not have it.
 */
export function findCamera(cameras: CameraProfile[], libraryName: string): CameraProfile | undefined {
    const wanted = nameKey(libraryName);
    return cameras.find((camera) => [camera.name, ...(camera.aliases ?? [])].some((name) => nameKey(name) === wanted));
}

/**
 * Formats a number, or a dash when it is missing.
 * @param value The number.
 * @param digits Decimal places.
 * @return The text.
 */
function formatNumber(value: number | null | undefined, digits: number): string {
    return typeof value === 'number' ? value.toFixed(digits) : '—';
}

/**
 * Shows the recorded gain and read noise of a camera, one row for each setting. A column that says nothing
 * for this camera is left out, as in the other tables of the panel.
 * @param props.settings The recorded settings.
 * @return The table, or a short line when nothing is recorded.
 */
export const NoiseTable: React.FC<{ settings: CameraNoiseSetting[] }> = ({ settings }) => {
    if (settings.length === 0) return <div className="calibration-no-data">Not measured yet</div>;
    const hasOffset = settings.some((setting) => Boolean(setting.offset));
    const hasTemperature = settings.some((setting) => setting.temperatureC != null);
    const hasBinning = settings.some((setting) => String(setting.binning) !== NO_BINNING);
    const rows = [...settings].sort((first, second) => (first.gain ?? 0) - (second.gain ?? 0) || (first.offset ?? 0) - (second.offset ?? 0));
    return (
        <div className="calibration-table-container">
            <table className="calibration-table" aria-label="Noise">
                <thead>
                    <tr>
                        <th>Gain</th>
                        {hasOffset && <th className="data-table-cell-right">Offset</th>}
                        {hasBinning && <th className="data-table-cell-right">Binning</th>}
                        {hasTemperature && <th className="data-table-cell-right">Temp</th>}
                        <th className="data-table-cell-right">e⁻/ADU</th>
                        <th className="data-table-cell-right">Read noise (e⁻)</th>
                        <th>Status</th>
                    </tr>
                </thead>
                <tbody>
                    {rows.map((setting) => (
                        <tr key={`${setting.gain}-${setting.offset}-${setting.binning}-${setting.temperatureC}`}>
                            <td>{setting.gain ?? '—'}</td>
                            {hasOffset && <td className="data-table-cell-right">{setting.offset ?? '—'}</td>}
                            {hasBinning && <td className="data-table-cell-right">{setting.binning}</td>}
                            {hasTemperature && (
                                <td className="data-table-cell-right">{setting.temperatureC == null ? '—' : `${Number(setting.temperatureC.toFixed(1))} °C`}</td>
                            )}
                            <td className="data-table-cell-right">{formatNumber(setting.gainEPerAdu?.value, 3)}</td>
                            <td className="data-table-cell-right">{formatNumber(setting.readNoise?.value, 2)}</td>
                            <td><StatusChip status={EVIDENCE[setting.status].chip} label={EVIDENCE[setting.status].word} /></td>
                        </tr>
                    ))}
                </tbody>
            </table>
        </div>
    );
};

/** Properties of {@link MeasureNoiseModal}. */
export interface MeasureNoiseModalProps {
    /** The camera's name in the settings. */
    cameraName: string;
    /** The setting to offer first: that of flats in the library. */
    suggested?: { gain?: number | null; offset?: number | null };
    onClose: () => void;
    /** Called after a measurement is saved. */
    onSaved: () => void;
}

/**
 * Shows the window that measures a camera's gain and read noise at one setting.
 * @param props See {@link MeasureNoiseModalProps}.
 * @return The window.
 */
export const MeasureNoiseModal: React.FC<MeasureNoiseModalProps> = ({ cameraName, suggested, onClose, onSaved }) => {
    const [gain, setGain] = useState(String(suggested?.gain ?? ''));
    const [offset, setOffset] = useState(String(suggested?.offset ?? ''));
    const [busy, setBusy] = useState(false);
    const [measurement, setMeasurement] = useState<SensorNoiseMeasurement | null>(null);
    const [error, setError] = useState<string | null>(null);
    const gainRef = useRef<HTMLInputElement>(null);
    useEffect(() => { gainRef.current?.focus(); }, []);

    const isNumber = (text: string) => text.trim() !== '' && Number.isFinite(Number(text));
    const canMeasure = !busy && isNumber(gain) && isNumber(offset);
    const canSave = !busy && measurement?.status === MeasurementStatus.MEASURED && !measurement.saved;

    /** Changes one field. A result for another setting must not be saved for this one. */
    const change = (setValue: (value: string) => void) => (event: React.ChangeEvent<HTMLInputElement>) => {
        setValue(event.target.value);
        setMeasurement(null);
        setError(null);
    };

    /**
     * Measures, and saves the result when asked to.
     * @param save True to write it to the library.
     */
    const measure = async (save: boolean) => {
        setBusy(true);
        setError(null);
        try {
            const result = await callBackend('calibration:measure_sensor_noise', {
                camera_id: cameraName, gain: Number(gain), offset: Number(offset), save,
            });
            setMeasurement(result);
            if (save && result.saved) {
                onSaved();
                onClose();
            } else if (save) {
                setError('The measurement could not be saved.');
            }
        } catch (caught) {
            setError(caught instanceof Error ? caught.message : 'The measurement failed.');
        } finally {
            setBusy(false);
        }
    };

    return (
        <BaseModal isOpen onClose={onClose} title="Measure Noise">
            <form
                className="noise-form"
                onSubmit={(event) => {
                    event.preventDefault();
                    if (canMeasure) void measure(false);
                }}
            >
                <p className="noise-form__camera">{cameraName}</p>
                <div className="noise-form__fields">
                    <label>
                        <span>Gain</span>
                        <TextInput ref={gainRef} value={gain} onChange={change(setGain)} disabled={busy} />
                    </label>
                    <label>
                        <span>Offset</span>
                        <TextInput value={offset} onChange={change(setOffset)} disabled={busy} />
                    </label>
                </div>
                {error && <p role="alert">{error}</p>}
                {measurement && !error && (
                    <p role="status" data-testid="noise-measurement">
                        {measurement.status === MeasurementStatus.MEASURED
                            ? `${formatNumber(measurement.gainEPerAdu, 3)} e⁻/ADU, read noise ${formatNumber(measurement.readNoiseE, 2)} e⁻`
                            : `Not measured${measurement.reason ? `: ${measurement.reason}` : ''}`}
                    </p>
                )}
                <div className="noise-form__actions">
                    <Button type="submit" fit variant={canSave ? 'secondary' : 'primary'} disabled={!canMeasure}>
                        {busy ? 'Measuring…' : 'Measure'}
                    </Button>
                    {canSave && <Button fit variant="primary" onClick={() => void measure(true)}>Save</Button>}
                </div>
            </form>
        </BaseModal>
    );
};
