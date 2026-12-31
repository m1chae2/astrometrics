/**
 * @file ObservationEditor.tsx
 * @description The observation editor: the Image Planner works on the one observation
 * picked in the library or in the Execution Queue. Its title names the target. The first line is for the
 * whole target: when it is to run, the dither and "Add missing darks". The second is for one set of
 * pictures: it adds a row, or saves the row whose pencil was pressed. An observation that has pictures
 * cannot be changed: its rows are then only read. One in tonight's queue has its note under them, since
 * no list shows it; the panel then grows with the note.
 * Last Image, with Image Quality beside it, takes the rest of the column, with Test Image in its head.
 * With nothing picked, the planner's fields and buttons are off.
 */
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Checkbox } from '../common/components/Checkbox';
import { ImagePlanner, ImageConfig } from './ImagePlanner';
import { StartLine } from './StartLine';
import { DitherSettings } from './DitherSettings';
import { ImageRow } from './ImageRow';
import { PlanItem } from './context/PlanningContext';
import { ExposureTable } from './ExposureTable';
import { ObservationNote } from './ObservationNote';
import { SectionPanel } from '../common/components/SectionPanel';
import { InfoButton } from '../common/components/InfoButton';
import { useCommandAvailability } from '../common/hooks/useCommandAvailability';
import { useOptionalAstrometrics } from '../common/context/AstrometricsContext';
import { captureTestFrame } from '../common/services/imaging/captureService';
import { emitToast } from '../common/utils/emitToast';
import { DitherConfig, ExposureRequest, FilterType, FrameType, Observation, ObservatoryCapability, ObservationTiming } from '../common/types/backendTypes';
import { ditherValuesOf, frameTypeFromLabel, labelFromFrameType } from './observationModel';
import { useAvailableFilters } from './hooks/useAvailableFilters';
import '../common/styles/panels.css';
import './observationLibrary.css';
import { Button } from '../common/components/Button';

/** The words shown by each editor panel while nothing is picked. */
export const NO_OBSERVATION_MESSAGE = 'Select a target';

export interface ObservationEditorProps {
    /** The observation shown, or null when none is picked. */
    edited: Observation | null;
    onAddExposure: (request: ExposureRequest) => void;
    onUpdateExposure: (index: number, request: ExposureRequest) => void;
    onRemoveExposure: (index: number) => void;
    onChangeDither: (dither: DitherConfig) => void;
    /** True when the shown observation is in tonight's queue already. */
    isTonight?: boolean;
    /** Replaces all exposure rows, to add or take out the missing darks. */
    onSetExposures?: (rows: ExposureRequest[]) => void;
    /** Saves when the observation is to run. */
    onChangeTiming?: (timing: ObservationTiming, timingAt: string | null) => void;
    /**
     * Saves the note; resolves to false when refused. It names the observation, because the field may
     * still be saving its text when another one is picked. Omit to leave out the field.
     */
    onSaveNote?: (observation: Observation, note: string) => Promise<boolean>;
    /** Text of a refused save (for example a revision conflict), or null. Stays until dismissed. */
    errorMessage?: string | null;
    onDismissError?: () => void;
    /** The place of the exposure row loaded into the Image Planner, or null when a new row is made. */
    editingIndex?: number | null;
    onEditingIndexChange?: (index: number | null) => void;
    /** Set when the open suggestion was removed by a refresh: the notice text and the save action. */
    removedNotice?: { text: string; onSave: () => void } | null;
    /** Shown to the right of the Image Planner. */
    beside?: React.ReactNode;
}

/**
 * Shows the editor panels and the Last Image panel.
 * @param props See {@link ObservationEditorProps}.
 * @return The editor element.
 */
export const ObservationEditor: React.FC<ObservationEditorProps> = ({
    edited, onAddExposure, onUpdateExposure, onRemoveExposure, onChangeDither,
    onChangeTiming, onSaveNote, onSetExposures, isTonight = false, errorMessage = null, onDismissError,
    editingIndex = null, onEditingIndexChange, removedNotice = null, beside,
}) => {
    /** Test image is a device command: greyed while another program controls the equipment and while a session runs. */
    const availability = useCommandAvailability();
    const isSessionRunning = !!useOptionalAstrometrics()?.session?.controls_locked;
    const cameraCommandable = !isSessionRunning
        && availability.canCommandCapability(ObservatoryCapability.CAPTURE_ORCHESTRATION);
    const cameraReason = isSessionRunning
        ? 'A session is running or paused.'
        : availability.reasonForCapability(ObservatoryCapability.CAPTURE_ORCHESTRATION);
    const setEditingIndex = (index: number | null) => onEditingIndexChange?.(index);
    // Escape leaves the row being edited, unless a list or a dialog took the key.
    useEffect(() => {
        if (editingIndex === null) return undefined;
        /** Cancels on Escape. */
        const handleKey = (event: KeyboardEvent) => {
            if (event.key === 'Escape' && !event.defaultPrevented) onEditingIndexChange?.(null);
        };
        window.addEventListener('keydown', handleKey);
        return () => window.removeEventListener('keydown', handleKey);
    }, [editingIndex, onEditingIndexChange]);
    // Lifted state of the Image Planner's inputs.
    const [imgType, setImgType] = useState('Light');
    const [imgCount, setImgCount] = useState(1);
    const [imgExposure, setImgExposure] = useState(60);
    const [imgFilter, setImgFilter] = useState<string>(FilterType.NONE);
    /** The observatory's configured filters, as the library names them. */
    const { filters: availableFilters } = useAvailableFilters();
    // Start the planner on the first configured filter once the list arrives.
    useEffect(() => {
        if (availableFilters.length > 0 && !availableFilters.includes(imgFilter)) setImgFilter(availableFilters[0]);
    }, [availableFilters, imgFilter]);
    const [imgDelay, setImgDelay] = useState(0);

    const requests = edited?.plan?.exposures ?? [];
    const listItems: PlanItem[] = requests.map((request, index) => ({
        id: String(index),
        type: labelFromFrameType(request.frame_type),
        count: request.count,
        // An observation's own rows always name an exposure: the library refuses one without.
        exposure_s: request.exposure_s ?? 0,
        filter: request.filter ?? FilterType.NONE,
        delay_s: request.delay_s ?? 0,
        name: undefined,
    }));
    // The row and the values below must stay the same objects between draws: the planner fills its fields
    // again whenever it gets a new one, and the package is read once a minute, which would undo what the user is typing.
    const editedRow = editingIndex !== null ? listItems[editingIndex] ?? null : null;
    const editedRowKey = JSON.stringify(editedRow);
    const editingItem = useMemo<PlanItem | null>(() => JSON.parse(editedRowKey), [editedRowKey]);
    const plannerValues = useMemo(
        () => ({ type: imgType, count: imgCount, exposure: imgExposure, filter: imgFilter, delay: imgDelay }),
        [imgType, imgCount, imgExposure, imgFilter, imgDelay],
    );
    const dither = ditherValuesOf(edited?.plan?.dither);

    // "Add missing darks": the dark rows the library says are missing, and those that belong to a light row.
    const lightTimes = new Set(requests.filter((row) => row.frame_type === FrameType.LIGHT).map((row) => row.exposure_s));
    const ownDarks = requests.filter((row) => row.frame_type === FrameType.DARK);
    const matchingDarks = ownDarks.filter((row) => lightTimes.has(row.exposure_s));
    const missingDarks = (edited?.missing_calibration ?? []).filter(
        (row) => row.frame_type === FrameType.DARK && !ownDarks.some((own) => own.exposure_s === row.exposure_s)
    );
    const offersDarks = missingDarks.length > 0 || matchingDarks.length > 0;

    /** Adds a new row, or replaces the row being edited. */
    const handleAddRow = (type: string, count: number, exposure: number, filter: string, delay: number) => {
        const request: ExposureRequest = {
            frame_type: frameTypeFromLabel(type),
            filter: filter as FilterType,
            exposure_s: exposure,
            count,
            delay_s: delay,
        };
        if (editingIndex !== null) {
            onUpdateExposure(editingIndex, request);
            setEditingIndex(null);
        } else {
            onAddExposure(request);
        }
    };

    /** The values the planner shows now, a row being edited included. */
    const shown = useRef<ImageConfig | null>(null);
    const handleShown = useCallback((values: ImageConfig) => { shown.current = values; }, []);

    /** Captures one test frame with the planner's current settings. */
    const handleTestImage = async () => {
        if (!cameraCommandable || !shown.current) return;
        const { type, exposure, filter } = shown.current;
        if (!edited) {
            emitToast('Choose an observation before capturing a test frame', 'error');
            return;
        }
        const jobId = await captureTestFrame({
            targetId: edited.target_id,
            exposureS: exposure,
            imageType: type,
            filterName: filter || undefined,
        });
        // The camera's state and Last Image show that it started; only a failure is said.
        if (!jobId) emitToast('Test frame capture failed', 'error');
    };

    const hasPictures = !!edited?.is_plan_fixed;
    /** A target of tonight while a session runs: only its exposures can change, until the telescope begins it. */
    const isInSession = isTonight && isSessionRunning;
    const isFixed = hasPictures || (isInSession && edited?.status === 'running');
    /** The one the telescope is on: it shows its rows and nothing to press. */
    const isBeingTaken = edited?.status === 'running';

    return (
        <div className="target-planner">
            {errorMessage && (
                <div className="observation-library__error" role="alert">
                    <span>{errorMessage}</span>
                    <Button size="small" onClick={onDismissError}>Dismiss</Button>
                </div>
            )}
            {removedNotice && (
                <div className="observation-library__error" role="alert">
                    <span>{removedNotice.text}</span>
                    <Button variant="primary" size="small" onClick={removedNotice.onSave}>
                        Save as Observation
                    </Button>
                </div>
            )}
            <div className="weather-row">
            <SectionPanel
                title={edited ? `Image Planner – ${edited.target_id}` : 'Image Planner'}
                className={edited && isTonight && onSaveNote
                    ? 'target-planner__planner target-planner__planner--noted' : 'target-planner__planner'}
            >
                        {edited && isFixed && requests.length > 0 && (
                            <ExposureTable rows={requests} target={edited.target_id} />
                        )}
                        {/* Heard, not shown: the greyed fields say it on screen, and the panel keeps its height. */}
                        {!edited && <p className="screen-reader-only">{NO_OBSERVATION_MESSAGE}</p>}
                        {!isFixed && (
                            // One place for the fields, so what was typed in them stays when nothing is picked.
                            <fieldset className="image-planner__form" disabled={!edited}>
                                <div className="image-planner__target">
                                    {onChangeTiming && !isSessionRunning && (
                                        <StartLine
                                            key={edited?.id ?? ''}
                                            timing={edited?.plan?.timing ?? ObservationTiming.SOONEST}
                                            timingAt={edited?.plan?.timing_at ?? null}
                                            onChange={onChangeTiming}
                                        />
                                    )}
                                    {!isInSession && (
                                        <DitherSettings
                                            enabled={dither.enabled}
                                            everyN={dither.everyN}
                                            scale={dither.pixels}
                                            onChange={(enabled, everyNFrames, pixels) =>
                                                onChangeDither({ enabled, every_n_frames: everyNFrames, pixels })}
                                        />
                                    )}
                                    {!isSessionRunning && onSetExposures && offersDarks && (
                                        <Checkbox
                                            size="compact"
                                            label="Add missing darks"
                                            checked={missingDarks.length === 0}
                                            onChange={(event) => onSetExposures(event.target.checked
                                                ? [...requests, ...missingDarks]
                                                : requests.filter((row) => !matchingDarks.includes(row)))}
                                        />
                                    )}
                                </div>
                                <ImagePlanner
                                    onAdd={handleAddRow}
                                    editingItem={editingItem}
                                    onCancel={() => setEditingIndex(null)}
                                    onRemove={() => {
                                        if (editingIndex === null) return;
                                        onRemoveExposure(editingIndex);
                                        setEditingIndex(null);
                                    }}
                                    onShown={handleShown}
                                    filterOptions={availableFilters}
                                    values={plannerValues}
                                    onChange={(values) => {
                                        setImgType(values.type);
                                        setImgCount(values.count);
                                        setImgExposure(values.exposure);
                                        setImgFilter(values.filter);
                                        setImgDelay(values.delay);
                                    }}
                                />
                            </fieldset>
                        )}
                        {edited && isTonight && onSaveNote && (
                            <ObservationNote
                                key={edited.id}
                                observationId={edited.id}
                                target={edited.target_id}
                                note={edited.notes ?? ''}
                                reason={edited.suggestion?.reason}
                                readOnly={isInSession}
                                onSave={(note) => onSaveNote(edited, note)}
                            />
                        )}
            </SectionPanel>
            {beside}
            </div>
            <ImageRow
                actions={edited && !isFixed && !isInSession && (
                    <>
                        {!cameraCommandable && <InfoButton label="Why unavailable?" text={cameraReason} />}
                        <Button
                            size="small"
                            fit
                            onClick={handleTestImage}
                            disabled={!cameraCommandable}
                            aria-disabled={!cameraCommandable}
                        >
                            Test Image
                        </Button>
                    </>
                )}
            />
        </div>
    );
};
