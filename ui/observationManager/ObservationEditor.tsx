/**
 * @file ObservationEditor.tsx
 * @description The observation editor: the Image Planner works on the one observation
 * picked in the library or in the Execution Queue. Its title names the target. The first line is for the
 * whole target: when it is to run, the dither and "Add missing darks". The second is for one set of
 * pictures: it adds a row, or saves the row whose pencil was pressed. An observation that has pictures
 * cannot be changed: its rows are then only read, with "Plan Again" and how many frames were taken; the
 * one being taken shows the rows alone.
 * Last Image takes the rest of the column, with Test Image in its head.
 * With nothing picked, the planner's fields and buttons are off under "Select a target".
 */
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Checkbox } from '../common/components/Checkbox';
import { ImagePlanner, ImageConfig } from './ImagePlanner';
import { StartLine } from './StartLine';
import { DitherSettings } from './DitherSettings';
import { LastImageViewer } from './LastImageViewer';
import { PlanItem } from './context/PlanningContext';
import { ExposureTable } from './ExposureTable';
import { SectionPanel } from '../common/components/SectionPanel';
import { InfoButton } from '../common/components/InfoButton';
import { useCommandAvailability } from '../common/hooks/useCommandAvailability';
import { useOptionalAstrometrics } from '../common/context/AstrometricsContext';
import { captureTestFrame } from '../common/services/imaging/captureService';
import { emitToast } from '../common/utils/emitToast';
import { DitherConfig, ExposureRequest, FilterType, FrameType, Observation, ObservatoryCapability, ObservationTiming } from '../common/types/backendTypes';
import { capturedFramesText, ditherValuesOf, frameTypeFromLabel, isPlanFixed, labelFromFrameType } from './observationModel';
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
    /** Called when the user chooses Plan Again on an observation that has pictures. */
    onPlanAgain?: (edited: Observation) => void;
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
    onChangeTiming, onSetExposures, isTonight = false, onPlanAgain, errorMessage = null, onDismissError,
    editingIndex = null, onEditingIndexChange, removedNotice = null, beside,
}) => {
    /** Test image is a device command: greyed while another program controls the equipment and while a session runs. */
    const availability = useCommandAvailability();
    const isSessionRunning = !!useOptionalAstrometrics()?.session?.controlsLocked;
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
        type: labelFromFrameType(request.frameType),
        count: request.count,
        exposure_s: request.exposureS,
        filter: request.filter ?? FilterType.NONE,
        delay_s: request.delayS ?? 0,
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
    const lightTimes = new Set(requests.filter((row) => row.frameType === FrameType.LIGHT).map((row) => row.exposureS));
    const ownDarks = requests.filter((row) => row.frameType === FrameType.DARK);
    const matchingDarks = ownDarks.filter((row) => lightTimes.has(row.exposureS));
    const missingDarks = (edited?.missing_calibration ?? []).filter(
        (row) => row.frameType === FrameType.DARK && !ownDarks.some((own) => own.exposureS === row.exposureS)
    );
    const offersDarks = missingDarks.length > 0 || matchingDarks.length > 0;

    /** Adds a new row, or replaces the row being edited. */
    const handleAddRow = (type: string, count: number, exposure: number, filter: string, delay: number) => {
        const request: ExposureRequest = {
            frameType: frameTypeFromLabel(type),
            filter: filter as FilterType,
            exposureS: exposure,
            count,
            delayS: delay,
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
        emitToast(`Capturing test frame: ${exposure}s ${filter || ''} ${type}`.replace(/\s+/g, ' '), 'info');
        const jobId = await captureTestFrame({
            targetId: edited.target_id,
            exposureS: exposure,
            imageType: type,
            filterName: filter || undefined,
        });
        emitToast(
            jobId ? 'Test frame capture started' : 'Test frame capture failed',
            jobId ? 'success' : 'error'
        );
    };

    const hasPictures = !!edited && isPlanFixed(edited);
    // What was sent to the telescope at the start of a session cannot change.
    const isSent = !!edited && isTonight && isSessionRunning;
    const isFixed = hasPictures || isSent;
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
                className="target-planner__planner"
            >
                        {edited?.reason && edited.status !== 'complete' && edited.status !== 'suggested' && (
                            <p className="image-planner__hint">{edited.reason}</p>
                        )}
                        {isSent && !hasPictures && !isBeingTaken && (
                            <p className="image-planner__hint">A session is running, so the plan cannot change.</p>
                        )}
                        {edited && isFixed && requests.length > 0 && (
                            <ExposureTable rows={requests} target={edited.target_id} />
                        )}
                        {edited && hasPictures && !isBeingTaken && (
                            <div className="target-planner__fixed">
                                {onPlanAgain && (
                                    <Button variant="primary" size="small" fit onClick={() => onPlanAgain(edited)}>
                                        Plan Again
                                    </Button>
                                )}
                                {edited.captured && (
                                    <span className="target-planner__frames">{capturedFramesText(edited.captured)}</span>
                                )}
                            </div>
                        )}
                        {!edited && <p className="image-planner__hint">{NO_OBSERVATION_MESSAGE}</p>}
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
                                    <DitherSettings
                                        enabled={dither.enabled}
                                        everyN={dither.everyN}
                                        scale={dither.pixels}
                                        onChange={(enabled, everyNFrames, pixels) =>
                                            onChangeDither({ enabled, everyNFrames, pixels })}
                                    />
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
            </SectionPanel>
            {beside}
            </div>
            <div className="target-planner__last-image">
                <LastImageViewer
                    actions={edited && !isFixed && (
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
        </div>
    );
};
