/**
 * @file CalibrationLibraryPanel.tsx
 * @description The calibration library, laid out for the narrow top-row panel.
 * Line 1: the camera picker and a small square refresh button. Line 2: the selected camera's Darks, Biases and Flats counts
 * (from `camera_totals`), which are also the three tabs that pick the table.
 * "Download Frames" is in the panel header, like the other panels' header
 * buttons. The table of the chosen kind is shown below and scrolls inside the
 * panel: Darks (Exposure, Offset, Temp, Count, Health), Biases (Gain, Offset,
 * Count, Health) or Flats (Filter, Gain, Offset, Count, Health). The sets, with
 * their counts and health, are what the library reports (`calibration:query`),
 * read every 10 seconds. The library measures new frames when it takes them in.
 * Choosing a row shows the plain reason behind its health.
 * While the view shows a past night, "Download Frames" is greyed with the
 * reason, because it changes the live library. Reading and refreshing still work.
 */

import React, { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useIsDisplayActive } from '../../common/context/DisplayActiveContext';
import { SectionPanel } from '../../common/components/SectionPanel';
import { IngestFramesModal } from '../../common/components/IngestFramesModal';
import { PopoverSelect } from '../../common/components/PopoverSelect';
import { Tabs } from '../../common/components/Tabs';
import { QualityPanelState } from '../../common/components/quality/QualityPanelState';
import { useIngestionManager } from '../../common/hooks/useIngestionManager';
import { CALIBRATION_INGESTION_CHANNEL } from '../../common/context/IngestionJobsContext';
import { callBackend } from '../../common/services/backendApi';
import { useObservatoryNight } from '../ObservatoryNightContext';
import { HealthChip, HealthDetail, healthWord } from './calibrationHealth';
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

/** The columns of each table, after which come Count and Health. */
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

/**
 * Shows the calibration library as one table.
 * @return The panel.
 */
export const CalibrationLibraryPanel: React.FC = () => {
    // The ingest button changes the live library, so a past night greys it.
    const { isLive } = useObservatoryNight();
    const [isIngestModalOpen, setIsIngestModalOpen] = useState(false);
    const [chosenCamera, setChosenCamera] = useState<string | null>(null);
    const [activeKind, setActiveKind] = useState<CalibrationKind>('dark');
    const [expandedKey, setExpandedKey] = useState<string | null>(null);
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
    const activeRows = tableRows[activeKind];

    /** Reads the library again. */
    const refreshAll = () => {
        setRequestedRefresh(true);
        void query.refetch().finally(() => setRequestedRefresh(false));
    };

    /**
     * Gives the cells, after the first two, that a kind's table shows before Count.
     * @param row One set.
     * @return The cells for this kind.
     */
    const leadingCells = (row: LibraryRow): React.ReactNode => {
        if (activeKind === 'dark') {
            return (
                <>
                    <td>{formatExposure(row.exposure_s)}</td>
                    <td className="data-table-cell-right">{row.offset ?? '—'}</td>
                    <td className="data-table-cell-right">{formatTemperature(row.sensor_temperature_c)}</td>
                </>
            );
        }
        if (activeKind === 'bias') {
            return (
                <>
                    <td>{row.gain ?? '—'}</td>
                    <td className="data-table-cell-right">{row.offset ?? '—'}</td>
                </>
            );
        }
        return (
            <>
                <td>{row.filter ?? '—'}</td>
                <td>{row.gain ?? '—'}</td>
                <td className="data-table-cell-right">{row.offset ?? '—'}</td>
            </>
        );
    };
    const leadingHeaders: Record<CalibrationKind, string[]> = {
        dark: ['Exposure', 'Offset', 'Temp'],
        bias: ['Gain', 'Offset'],
        flat: ['Filter', 'Gain', 'Offset'],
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
        body = (
            <div id="calibration-darks" className="calibration-section">
                {activeRows.length === 0 ? (
                    <div className="calibration-no-data">No {TABLE_TITLES[activeKind].toLowerCase()} frames found</div>
                ) : (
                    <div className="calibration-table-container">
                        <table className="calibration-table" aria-label={TABLE_TITLES[activeKind]}>
                            <thead>
                                <tr>
                                    {leadingHeaders[activeKind].map((header, index) => (
                                        <th key={header} className={index > 0 && header !== 'Filter' && header !== 'Gain' ? 'data-table-cell-right' : undefined}>
                                            {header}
                                        </th>
                                    ))}
                                    <th className="data-table-cell-right">Count</th>
                                    <th>Health</th>
                                </tr>
                            </thead>
                            <tbody>
                                {activeRows.map((row) => {
                                    const rowKey = row.row_key;
                                    const expanded = expandedKey === rowKey;
                                    return (
                                        <React.Fragment key={rowKey}>
                                            <tr>
                                                {leadingCells(row)}
                                                <td className="data-table-cell-right">{row.frame_count}</td>
                                                <td>
                                                    <Button
                                                        variant="ghost"
                                                        className="calibration-health-button"
                                                        aria-expanded={expanded}
                                                        aria-label={`Health of this set: ${healthWord(row.status).word}. Show the reason.`}
                                                        onClick={() => setExpandedKey(expanded ? null : rowKey)}
                                                    >
                                                        <HealthChip health={row} />
                                                    </Button>
                                                </td>
                                            </tr>
                                            {expanded && (
                                                <tr className="calibration-health-row">
                                                    <td colSpan={leadingHeaders[activeKind].length + 2}>
                                                        <HealthDetail health={row} />
                                                    </td>
                                                </tr>
                                            )}
                                        </React.Fragment>
                                    );
                                })}
                            </tbody>
                        </table>
                    </div>
                )}
            </div>
        );
    }

    return (
        <SectionPanel
            title="Calibration Library"
            refreshing={requestedRefresh && !query.isPending}
            className="calibration-panel"
            id="calibrationLibrary"
            headerContent={
                <Button
                    variant="primary"
                    size="small"
                    disabled={!isLive}
                    onClick={() => setIsIngestModalOpen(true)}
                >
                    {ingestionState.isActive ? 'Downloading…' : 'Download Frames'}
                </Button>
            }
        >
            <div className="calibration-controls">
                <div className="calibration-line">
                    <div className="calibration-camera-select">
                        <span>Camera:</span>
                        <PopoverSelect
                            label="Camera"
                            options={cameras.map((camera) => ({ id: camera, label: camera }))}
                            selectedId={selectedCamera || null}
                            onSelect={(id) => setChosenCamera(id ?? '')}
                            disabled={cameras.length === 0}
                            placeholder="No cameras"
                            fill
                        />
                    </div>
                    <Button
                        variant="primary"
                        size="square"
                        fit
                        onClick={refreshAll}
                        aria-label="Refresh calibration library"
                    >
                        ↻
                    </Button>
                </div>
                {cameras.length > 0 && (
                    <div className="calibration-line">
                        <Tabs
                            tabs={[
                                { id: 'dark', label: 'Darks', count: darkCount },
                                { id: 'bias', label: 'Biases', count: biasCount },
                                { id: 'flat', label: 'Flats', count: flatCount },
                            ]}
                            selectedId={activeKind}
                            onChange={(kind) => {
                                setActiveKind(kind as CalibrationKind);
                                setExpandedKey(null);
                            }}
                            ariaLabel="Frames for the selected camera"
                            idPrefix="calibration-kind"
                            size="compact"
                            className="calibration-kind-tabs"
                        />
                    </div>
                )}
            </div>
            {body}
            <IngestFramesModal
                isOpen={isIngestModalOpen}
                onClose={() => setIsIngestModalOpen(false)}
                ingestionState={ingestionState}
            />
        </SectionPanel>
    );
};
