/**
 * @file CalibrationLibraryPanel.tsx
 * @description The calibration library, laid out for the narrow top-row panel.
 * The selected camera's darks, biases, flats and noise are side by side, each with its count (from
 * `camera_totals`) and a table that scrolls inside itself; in a narrow window they are one under the other.
 * The camera picker, a small refresh button, "Measure Noise" (CameraNoise.tsx) and "Download Frames" are in
 * the panel header. Each table is in order. It has every setting that tells two sets apart, and leaves out a column that is empty for this
 * camera, such as the temperature of a camera without a sensor for it. The sets, with
 * their counts and health, are what the library reports (`calibration:query`),
 * read every 10 seconds. The library measures new frames when it takes them in.
 * While the view shows a past night, "Download Frames" is greyed with the
 * reason, because it changes the live library. Reading and refreshing still work.
 */

import React, { useMemo, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useIsDisplayActive } from '../../common/context/DisplayActiveContext';
import { SectionPanel } from '../../common/components/SectionPanel';
import { IngestFramesModal } from '../../common/components/IngestFramesModal';
import { PopoverSelect } from '../../common/components/PopoverSelect';
import { QualityPanelState } from '../../common/components/quality/QualityPanelState';
import { useIngestionManager } from '../../common/hooks/useIngestionManager';
import { CALIBRATION_INGESTION_CHANNEL } from '../../common/context/IngestionJobsContext';
import { callBackend } from '../../common/services/backendApi';
import { useObservatoryNight } from '../ObservatoryNightContext';
import { HealthChip } from './calibrationHealth';
import { findCamera, MeasureNoiseModal, NoiseTable } from './CameraNoise';
import type { CameraProfile } from '../../common/hooks/useEquipmentConfiguration';
import type { CalibrationSet } from '../../common/types/backendTypes';
import '../../common/components/quality/quality.css';
import '../observatoryManager.css';
import { Button } from '../../common/components/Button';

/** One set of a `calibration:query` list: what the library returns, and a key no other set has. */
type LibraryRow = CalibrationSet & { row_key: string };

/** The kinds of frame the library holds. */
type CalibrationKind = 'dark' | 'bias' | 'flat';

/** How often to read the library again in the background, in milliseconds. */
const CALIBRATION_POLL_INTERVAL_MS = 10000;

/** The name of each table. */
const TABLE_TITLES: Record<CalibrationKind, string> = { dark: 'Darks', bias: 'Biases', flat: 'Flats' };

/**
 * Formats a temperature slot.
 * @param celsius The temperature in degrees Celsius, or nothing.
 * @return For example "-9 °C", or a dash when the frames record none.
 */
export function formatTemperature(celsius: number | null | undefined): string {
    if (celsius == null) return '—';
    return `${Number(celsius.toFixed(1))} °C`;
}

/**
 * Formats an exposure time: milliseconds under one second ("10 ms", "0.25 ms"), seconds otherwise ("30 s").
 * @param seconds The exposure in seconds, or nothing.
 * @return The text, or a dash when the exposure is missing.
 */
export function formatExposure(seconds: number | null | undefined): string {
    if (seconds == null) return '—';
    if (seconds >= 1) return `${Number(seconds.toPrecision(6))} s`;
    return `${Number((seconds * 1000).toPrecision(3))} ms`;
}

/** One column of a table: its heading, its cell and the value the rows are sorted by. */
interface CalibrationColumn {
    header: string;
    cell: (row: LibraryRow) => React.ReactNode;
    sortValue: (row: LibraryRow) => string | number;
    /** False when the row has nothing to show here. A column with nothing in any row is left out. */
    hasValue: (row: LibraryRow) => boolean;
    /** True for numbers, which line up on the right. */
    isNumber?: boolean;
}

/** The filter's name, or nothing for frames taken without one. */
const filterName = (row: LibraryRow): string => (row.filter && String(row.filter) !== 'None' ? String(row.filter) : '');

const EXPOSURE: CalibrationColumn = {
    header: 'Exposure', cell: (row) => formatExposure(row.exposure_s), sortValue: (row) => row.exposure_s ?? 0, hasValue: () => true, isNumber: true,
};
const GAIN: CalibrationColumn = {
    header: 'Gain', cell: (row) => row.gain ?? '—', sortValue: (row) => row.gain ?? 0, hasValue: (row) => row.gain != null, isNumber: true,
};
const OFFSET: CalibrationColumn = {
    header: 'Offset', cell: (row) => row.offset ?? '—', sortValue: (row) => row.offset ?? 0, hasValue: (row) => Boolean(row.offset), isNumber: true,
};
const TEMPERATURE: CalibrationColumn = {
    header: 'Temp', cell: (row) => formatTemperature(row.sensor_temperature_c), sortValue: (row) => row.sensor_temperature_c ?? 0, hasValue: (row) => row.sensor_temperature_c != null, isNumber: true,
};
const TELESCOPE: CalibrationColumn = {
    header: 'Telescope', cell: (row) => row.telescope || '—', sortValue: (row) => row.telescope ?? '', hasValue: (row) => Boolean(row.telescope),
};
const FILTER: CalibrationColumn = {
    header: 'Filter', cell: (row) => filterName(row) || '—', sortValue: filterName, hasValue: (row) => filterName(row) !== '',
};

/** The columns of each table, after which come Count and Health. The rows are sorted by them, first column first. */
const COLUMNS: Record<CalibrationKind, CalibrationColumn[]> = {
    dark: [EXPOSURE, GAIN, OFFSET, TEMPERATURE],
    bias: [GAIN, OFFSET],
    flat: [TELESCOPE, FILTER, GAIN, OFFSET],
};

/**
 * Orders two rows by a table's columns.
 * @param columns The columns, the most important first.
 * @return A comparison for `sort`.
 */
function byColumns(columns: CalibrationColumn[]) {
    return (first: LibraryRow, second: LibraryRow): number => {
        for (const { sortValue } of columns) {
            const a = sortValue(first);
            const b = sortValue(second);
            if (a !== b) return a < b ? -1 : 1;
        }
        return 0;
    };
}

/** Properties of {@link CalibrationLibraryPanel}. */
export interface CalibrationLibraryPanelProps {
    /** The cameras in the settings, with their recorded noise. */
    cameras?: CameraProfile[];
    /** Whether the cameras are still being read. */
    camerasLoading?: boolean;
    /** The error text of a failed read of the cameras, or null. */
    camerasError?: string | null;
    /** Reads the cameras again. */
    onReloadCameras?: () => void;
}

/**
 * Shows the calibration library as one table.
 * @param props See {@link CalibrationLibraryPanelProps}.
 * @return The panel.
 */
export const CalibrationLibraryPanel: React.FC<CalibrationLibraryPanelProps> = ({
    cameras: cameraProfiles = [], camerasLoading = false, camerasError = null, onReloadCameras = () => undefined,
}) => {
    // The ingest button changes the live library, so a past night greys it.
    const { isLive } = useObservatoryNight();
    const [isIngestModalOpen, setIsIngestModalOpen] = useState(false);
    const [chosenCamera, setChosenCamera] = useState<string | null>(null);
    const [isMeasuring, setIsMeasuring] = useState(false);
    const measureButtonRef = useRef<HTMLButtonElement>(null);
    const ingestionState = useIngestionManager('Calibration', CALIBRATION_INGESTION_CHANNEL);
    // True while a read that the user (or an event such as a finished download) asked for runs.
    // The 10 second poll is not one of these, so its quiet reads draw no moving bar.
    const [requestedRefresh, setRequestedRefresh] = useState(false);

    // Hidden displays stay mounted, so the poll waits until the Observatory Manager is shown.
    const isDisplayActive = useIsDisplayActive();
    const query = useQuery({
        queryKey: ['calibrationLibrary'],
        queryFn: () => callBackend('calibration:query', { detail: 'counts' }),
        refetchInterval: isDisplayActive ? CALIBRATION_POLL_INTERVAL_MS : false,
    });

    // Cameras and totals as the library returned them.
    const cameraTotals = useMemo(() => query.data?.camera_totals ?? [], [query.data]);
    const cameras = useMemo(() => cameraTotals.map((entry) => String(entry.camera)), [cameraTotals]);
    const selectedCamera = chosenCamera !== null && cameras.includes(chosenCamera) ? chosenCamera : (cameras[0] ?? '');
    const selectedTotals = cameraTotals.find((entry) => entry.camera === selectedCamera);
    const rowsOf = (rows: Record<string, any>[] | null | undefined) =>
        ((rows ?? []) as LibraryRow[]).filter((row) => row.camera === selectedCamera);
    const darkCount = Number(selectedTotals?.dark_count ?? 0);
    const biasCount = Number(selectedTotals?.bias_count ?? 0);
    const flatCount = Number(selectedTotals?.flat_count ?? 0);
    const tableRows: Record<CalibrationKind, LibraryRow[]> = {
        dark: rowsOf(query.data?.darks),
        bias: rowsOf(query.data?.biases),
        flat: rowsOf(query.data?.flats),
    };
    // The settings may spell the camera's name in another way than the library.
    const selectedProfile = findCamera(cameraProfiles, selectedCamera);

    /** Reads the library again. */
    const refreshAll = () => {
        onReloadCameras();
        setRequestedRefresh(true);
        void query.refetch().finally(() => setRequestedRefresh(false));
    };

    /**
     * Draws the table of one kind of frame.
     * @param kind The kind.
     * @param count How many frames of it the camera has.
     * @return The heading and the table.
     */
    const renderKind = (kind: CalibrationKind, count: number) => {
        const rows = [...tableRows[kind]].sort(byColumns(COLUMNS[kind]));
        const columns = COLUMNS[kind].filter((column) => rows.some(column.hasValue));
        return (
            <section className={`calibration-group calibration-group--${kind}`}>
                <h4 className="calibration-group__title">{TABLE_TITLES[kind]} <span>{count}</span></h4>
                {rows.length === 0 ? <div className="calibration-no-data">None yet</div> : (
                    <div className="calibration-table-container">
                        <table className="calibration-table" aria-label={TABLE_TITLES[kind]}>
                            <thead>
                                <tr>
                                    {columns.map(({ header, isNumber }) => (
                                        <th key={header} className={isNumber ? 'data-table-cell-right' : undefined}>{header}</th>
                                    ))}
                                    <th className="data-table-cell-right">Count</th>
                                    <th>Health</th>
                                </tr>
                            </thead>
                            <tbody>
                                {rows.map((row) => (
                                    <tr key={row.row_key}>
                                        {columns.map(({ header, cell, isNumber }) => (
                                            <td key={header} className={isNumber ? 'data-table-cell-right' : undefined}>{cell(row)}</td>
                                        ))}
                                        <td className="data-table-cell-right">{row.frame_count}</td>
                                        <td><HealthChip health={row} /></td>
                                    </tr>
                                ))}
                            </tbody>
                        </table>
                    </div>
                )}
            </section>
        );
    };

    let body: React.ReactNode;
    if (query.isPending) {
        body = <QualityPanelState state="loading" loadingShape="rows" subject="calibration library" />;
    } else if (query.isError) {
        body = <QualityPanelState state="error" subject="calibration library" onRetry={() => void query.refetch()} />;
    } else if (cameras.length === 0) {
        body = (
            <QualityPanelState
                state="empty"
                emptyMessage="No calibration frames yet. Use the Download Frames button to add darks, biases or flats."
            />
        );
    } else {
        let noise: React.ReactNode = <NoiseTable settings={selectedProfile?.sensor_noise ?? []} />;
        if (camerasLoading) noise = <QualityPanelState state="loading" loadingShape="rows" subject="camera noise" />;
        else if (camerasError) noise = <QualityPanelState state="error" subject="camera noise" onRetry={onReloadCameras} />;
        body = (
            <div className="calibration-groups">
                {renderKind('dark', darkCount)}
                {renderKind('bias', biasCount)}
                <div className="calibration-groups__column">
                    {renderKind('flat', flatCount)}
                    <section className="calibration-group">
                        <h4 className="calibration-group__title">Noise</h4>
                        {noise}
                    </section>
                </div>
            </div>
        );
    }

    return (
        <SectionPanel
            title="Calibration Library"
            refreshing={requestedRefresh && !query.isPending}
            className="calibration-panel"
            id="calibrationLibrary"
            headerContent={(
                <div className="calibration-controls">
                    <PopoverSelect
                        label="Camera"
                        options={cameras.map((camera) => ({ id: camera, label: camera }))}
                        selectedId={selectedCamera || null}
                        onSelect={(id) => setChosenCamera(id ?? '')}
                        disabled={cameras.length === 0}
                        placeholder="No cameras"
                        size="compact"
                    />
                    <Button variant="secondary" size="small" fit onClick={refreshAll} aria-label="Refresh calibration library">
                        ↻
                    </Button>
                    <Button
                        ref={measureButtonRef}
                        variant="secondary"
                        size="small"
                        fit
                        disabled={!isLive || !selectedProfile}
                        onClick={() => setIsMeasuring(true)}
                    >
                        Measure Noise
                    </Button>
                    <Button variant="primary" size="small" fit disabled={!isLive} onClick={() => setIsIngestModalOpen(true)}>
                        {ingestionState.isActive ? 'Downloading…' : 'Download Frames'}
                    </Button>
                </div>
            )}
        >
            {body}
            {isMeasuring && isLive && selectedProfile && (
                <MeasureNoiseModal
                    cameraName={selectedProfile.name}
                    suggested={tableRows.flat[0]}
                    onClose={() => {
                        setIsMeasuring(false);
                        measureButtonRef.current?.focus();
                    }}
                    onSaved={onReloadCameras}
                />
            )}
            <IngestFramesModal
                isOpen={isIngestModalOpen}
                onClose={() => setIsIngestModalOpen(false)}
                ingestionState={ingestionState}
            />
        </SectionPanel>
    );
};
