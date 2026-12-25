/**
 * @file ObservationEditor.tsx
 * @description The observation editor: the Image Planner and the Image List work on the one observation
 * picked in the library or in the Execution Queue. The Image Planner has two tabs: Exposures adds rows
 * and Dither edits the dither. The Image List below it shows the exposure rows, with "Add to Tonight" and
 * "Delete Observation" in its header. An observation that has pictures cannot be changed: the planner
 * then says so, offers "Plan Again" and shows how many frames were taken. Last Image takes the column on the right. With nothing picked,
 * each panel says "Choose an observation or New Observation".
 */
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { ImagePlanner } from './ImagePlanner';
import { ImageList } from './ImageList';
import { DitherSettings } from './DitherSettings';
import { LastImageViewer } from './LastImageViewer';
import { PlanItem } from './context/PlanningContext';
import { SectionPanel } from '../common/components/SectionPanel';
import { ConfirmDialog } from '../common/components/ConfirmDialog';
import { TabPanel, Tabs, type TabDefinition } from '../common/components/Tabs';
import { EmptyState } from '../common/components/EmptyState';
import { InfoButton } from '../common/components/InfoButton';
import { useCommandAvailability } from '../common/hooks/useCommandAvailability';
import { useOptionalAstrometrics } from '../common/context/AstrometricsContext';
import { captureTestFrame } from '../common/services/imaging/captureService';
import { emitToast } from '../common/utils/emitToast';
import { DitherConfig, ExposureRequest, FilterType, Observation, ObservatoryCapability } from '../common/types/backendTypes';
import { capturedFramesText, ditherValuesOf, frameTypeFromLabel, isPlanFixed, labelFromFrameType } from './observationModel';
import { useAvailableFilters } from './hooks/useAvailableFilters';
import '../common/styles/panels.css';
import './observationLibrary.css';
import { Button } from '../common/components/Button';

/** The two views of the Image Planner panel. */
const PLANNER_TABS: TabDefinition[] = [
    { id: 'exposures', label: 'Exposures' },
    { id: 'dither', label: 'Dither' },
];

/** Prefix of the Image Planner tab and panel element ids. */
const PLANNER_TABS_ID_PREFIX = 'image-planner';

/** The words shown by each editor panel while nothing is picked. */
export const NO_OBSERVATION_MESSAGE = 'Choose an observation or New Observation';

export interface ObservationEditorProps {
    /** The observation shown, or null when none is picked. */
    edited: Observation | null;
    onAddExposure: (request: ExposureRequest) => void;
    onUpdateExposure: (index: number, request: ExposureRequest) => void;
    onRemoveExposure: (index: number) => void;
    onChangeDither: (dither: DitherConfig) => void;
    /** Called when the user chooses Add to Tonight. */
    onAddToTonight: (edited: Observation) => void;
    /** True when the shown observation is in tonight's queue already. */
    isTonight?: boolean;
    /** Called when the user chooses Plan Again on an observation that has pictures. */
    onPlanAgain?: (edited: Observation) => void;
    /** Text of a refused save (for example a revision conflict), or null. Stays until dismissed. */
    errorMessage?: string | null;
    onDismissError?: () => void;
    /** Called after the user confirms Delete Observation. Omit to hide it. */
    onDelete?: (edited: Observation) => void;
    /** Set when the open suggestion was removed by a refresh: the notice text and the save action. */
    removedNotice?: { text: string; onSave: () => void } | null;
}

/**
 * Shows the editor panels and the Last Image panel.
 * @param props See {@link ObservationEditorProps}.
 * @return The editor element.
 */
export const ObservationEditor: React.FC<ObservationEditorProps> = ({
    edited, onAddExposure, onUpdateExposure, onRemoveExposure, onChangeDither,
    onAddToTonight, isTonight = false, onPlanAgain, errorMessage = null, onDismissError,
    onDelete, removedNotice = null,
}) => {
    /** Test image is a device command: greyed while another program controls the equipment and while a session runs. */
    const availability = useCommandAvailability();
    const isSessionRunning = !!useOptionalAstrometrics()?.session?.controlsLocked;
    const cameraCommandable = !isSessionRunning
        && availability.canCommandCapability(ObservatoryCapability.CAPTURE_ORCHESTRATION);
    const cameraReason = isSessionRunning
        ? 'A session is running or paused.'
        : availability.reasonForCapability(ObservatoryCapability.CAPTURE_ORCHESTRATION);
    /** The Image Planner tab shown: Exposures or Dither. */
    const [plannerTab, setPlannerTab] = useState('exposures');
    /** Index of the exposure row being edited in the Image Planner, if any. */
    const [editingIndex, setEditingIndex] = useState<number | null>(null);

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

    /** True while the Delete confirmation is open. */
    const [isConfirmingDelete, setIsConfirmingDelete] = useState(false);
    /** The Delete Observation button, so focus can return to it when the dialog is cancelled. */
    const deleteButtonRef = useRef<HTMLButtonElement>(null);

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

    /** Captures one test frame with the planner's current settings. */
    const handleTestImage = async (type: string, _count: number, exposure: number, filter: string) => {
        if (!cameraCommandable) return;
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

    /** Closes the Delete dialog and puts focus back on the Delete button. */
    const closeDeleteDialog = () => {
        setIsConfirmingDelete(false);
        window.setTimeout(() => deleteButtonRef.current?.focus(), 0);
    };

    /** Runs the delete after the user confirmed. */
    const confirmDelete = () => {
        setIsConfirmingDelete(false);
        if (edited && onDelete) onDelete(edited);
    };

    const canAdd = !!edited && !removedNotice && !isTonight && !isSessionRunning;
    const hasPictures = !!edited && isPlanFixed(edited);
    // What was sent to the telescope at the start of a session cannot change.
    const isSent = !!edited && isTonight && isSessionRunning;
    const isFixed = hasPictures || isSent;

    return (
        <div className="target-planner">
            <ConfirmDialog
                open={isConfirmingDelete}
                title="Delete Observation"
                message={`Delete the observation of ${edited?.target_id ?? ''}? This cannot be undone.`}
                confirmLabel="Delete"
                onCancel={closeDeleteDialog}
                onConfirm={confirmDelete}
            />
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
            <div className="target-planner__top-row">
                <div className="target-planner__left-column">
                    <SectionPanel
                        title="Image Planner"
                        className="target-planner__planner"
                        headerContent={!cameraCommandable ? <InfoButton label="Why unavailable?" text={cameraReason} /> : undefined}
                    >
                        {isSent && !hasPictures && (
                            <div className="target-planner__fixed">
                                <span>A session is running or paused, so tonight&apos;s plan cannot change.</span>
                            </div>
                        )}
                        {edited && hasPictures && (
                            <div className="target-planner__fixed">
                                <span>
                                    This observation has pictures, so its plan cannot change. To take more of{' '}
                                    {edited.target_id}, plan it again.
                                </span>
                                {onPlanAgain && (
                                    <Button variant="primary" size="small" onClick={() => onPlanAgain(edited)}>
                                        Plan Again
                                    </Button>
                                )}
                                {edited.captured && (
                                    <span className="target-planner__frames">{capturedFramesText(edited.captured)}</span>
                                )}
                            </div>
                        )}
                        {!edited && <EmptyState message={NO_OBSERVATION_MESSAGE} />}
                        {edited && !isFixed && (
                            <>
                                <Tabs
                                    tabs={PLANNER_TABS}
                                    selectedId={plannerTab}
                                    onChange={setPlannerTab}
                                    ariaLabel="Image Planner views"
                                    idPrefix={PLANNER_TABS_ID_PREFIX}
                                />
                                <TabPanel idPrefix={PLANNER_TABS_ID_PREFIX} tabId="exposures" selected={plannerTab === 'exposures'}>
                                    <ImagePlanner
                                        onAdd={handleAddRow}
                                        editingItem={editingItem}
                                        onCancel={() => setEditingIndex(null)}
                                        onTestImage={handleTestImage}
                                        testImageUnavailableReason={cameraCommandable ? null : cameraReason}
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
                                </TabPanel>
                                <TabPanel idPrefix={PLANNER_TABS_ID_PREFIX} tabId="dither" selected={plannerTab === 'dither'}>
                                    <DitherSettings
                                        enabled={dither.enabled}
                                        everyN={dither.everyN}
                                        scale={dither.pixels}
                                        onChange={(enabled, everyNFrames, pixels) =>
                                            onChangeDither({ enabled, everyNFrames, pixels })}
                                    />
                                </TabPanel>
                            </>
                        )}
                    </SectionPanel>
                    <SectionPanel
                        title="Image List"
                        className="target-planner__image-list"
                        headerContent={edited ? (
                            <span className="target-planner__header-actions">
                                <Button
                                    variant="primary"
                                    size="small"
                                    fit
                                    disabled={!canAdd}
                                    onClick={() => onAddToTonight(edited)}
                                >
                                    Add to Tonight
                                </Button>
                                {onDelete && !isFixed && (
                                    <Button
                                        variant="danger"
                                        size="small"
                                            fit
                                        ref={deleteButtonRef}
                                        onClick={() => setIsConfirmingDelete(true)}
                                    >
                                        Delete Observation
                                    </Button>
                                )}
                            </span>
                        ) : undefined}
                    >
                        {edited ? (
                            <div className="image-list-scroll-container">
                                <ImageList
                                    items={listItems}
                                    onRemove={isFixed ? undefined : (_, itemId) => onRemoveExposure(Number(itemId))}
                                    onEdit={isFixed ? undefined : (item) => setEditingIndex(Number(item.id))}
                                />
                            </div>
                        ) : (
                            <EmptyState message={NO_OBSERVATION_MESSAGE} />
                        )}
                    </SectionPanel>
                </div>
                <div className="target-planner__right-column">
                    <LastImageViewer />
                </div>
            </div>
        </div>
    );
};
