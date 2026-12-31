import React, { useMemo, useState, useEffect } from 'react';
import { TabView } from '../../common/components/TabView';
import { SectionPanel } from '../../common/components/SectionPanel';
import { CollapsibleColumn } from '../../common/components/CollapsibleColumn';
import { Tabs } from '../../common/components/Tabs';

import { useTargetContext } from '../../common/context/TargetContext';
import { ProcessingStatus } from './ProcessingStatus';
import { StackedImagePanel } from './StackedImagePanel';
import { CalibrationLine } from './CalibrationLine';
import { ImageDetailsManager } from '../imageDetailsManager/ImageDetailsManager';
import { JobHistoryList } from './JobHistoryList';
import { StarShapesSummary } from './StarShapesSummary';
import { StackingGainSection } from './StackingGainSection';

import { useImageProcessingContext } from '../context/ImageProcessingContext';
import { refreshTarget } from '../../common/services/targetService';
import { useGroupedFrameStats } from '../hooks/useGroupedFrameStats';
import { chooseCalibrationScope } from '../utils/calibrationLine';
import { FrameStatusReport, GroupedFrameStat, ListedStack, ProcessingJob, StackConfigurationRef } from '../../common/types/backendTypes';
import type { FrameStatusInfo } from '../../common/utils/frameStatus';
import { getMultiOpticStatus } from '../utils/opticSelection';
import { chooseAnalysisSelection, chooseStageSelection, NO_SOURCE_TO_ANALYZE_REASON, type AnalysisStage } from '../utils/analysisSelection';

interface FrameAnalysisPanelProps {
  // Data Tab Props
  allFiles: any[];
  filteredFiles: any[];
  checkedFiles: Set<string>;
  handleSelectFile: (path: string | null) => void;
  /** The File Browser's camera, or "All". */
  fileBrowserCamera?: string;
  /** The File Browser's optic in whole millimeters as text, or "". */
  fileBrowserOptic?: string;
  /** Every stack of the target (images and spectra), newest first. */
  stacks?: readonly ListedStack[];
  /** The stack in use: the chosen one, or the default. Analysis, the file list and the overlay use it. */
  currentStack?: ListedStack | null;
  /** Called with the file of the stack the person chose. */
  onChooseStack?: (stackPath: string) => void;

  // Control Props
  handleAddImages: () => void;
  setIsAddModalOpen: (open: boolean) => void;
  selectedFile: string | null;
  onShowHeader?: (path: string) => void;
  /** The backend's per-frame statuses, including set-aside frames, or `null` until read. */
  frameReport?: FrameStatusReport | null;
  /** The File Browser's status of each frame by path. */
  frameStatuses?: ReadonlyMap<string, FrameStatusInfo>;

  // Fold state, held by the screen because the Image Controls tab can sit in the viewer's bottom bar.
  analysisCollapsed: boolean;
  setAnalysisCollapsed: (collapsed: boolean) => void;
  controlsCollapsed: boolean;
  setControlsCollapsed: (collapsed: boolean) => void;
}

/**
 * Component for the right-hand side panel of the Image Processing Display.
 * Handles frame analysis results, exposure statistics, and image controls.
 */
export const FrameAnalysisPanel: React.FC<FrameAnalysisPanelProps> = ({
  allFiles, filteredFiles, checkedFiles,
  handleSelectFile, fileBrowserCamera = 'All', fileBrowserOptic = '',
  stacks = [], currentStack = null, onChooseStack,
  handleAddImages, setIsAddModalOpen,
  selectedFile, onShowHeader, frameReport = null, frameStatuses,
  analysisCollapsed, setAnalysisCollapsed, controlsCollapsed, setControlsCollapsed
}) => {
  const {
    selectedTarget, commonName, catalogId,
    setPendingTarget, forceReload, invalidate,
    reloadKey
  } = useTargetContext();

    const {
      isProcessing, logLines, cancelProcessingJob, cancelAnalysisJob, clearLogs,
      startProcessing, isAnalyzing, startAnalysis, jobError,
      jobHistory, loadingHistory, onSelectJob, targetActiveJobs, activeJobId,
      openSiril, requestJobHistory
    } = useImageProcessingContext();

  // The exposure of each frame in seconds: the File Browser's list, then the set-aside frames' records.
  const exposureS = useMemo(() => {
    const seconds = new Map<string, number>();
    const add = (path: string, value: number | null | undefined) => {
      if (value !== null && value !== undefined && Number.isFinite(value) && value > 0) seconds.set(path, value);
    };
    for (const file of allFiles ?? []) add(file.path, file.exposure_s);
    for (const frame of frameReport?.frames ?? []) if (!seconds.has(frame.path)) add(frame.path, frame.exposure_s);
    return seconds;
  }, [allFiles, frameReport]);

  // The row last picked in the list: one of an earlier night is in neither of the lists below.
  const [pickedJob, setPickedJob] = useState<ProcessingJob | null>(null);
  const handleSelectJob = (job: ProcessingJob) => {
    setPickedJob(job);
    onSelectJob(job);
  };
  // The selected job's own record decides the log panel's header; a running job is looked up live first.
  const selectedJobStatus = useMemo(() => {
    if (!activeJobId) return null;
    const known = [...(targetActiveJobs ?? []), ...(jobHistory ?? []), ...(pickedJob ? [pickedJob] : [])];
    return known.find(job => job.id === activeJobId)?.status ?? null;
  }, [activeJobId, targetActiveJobs, jobHistory, pickedJob]);

  const [activeAnalysisTab, setActiveAnalysisTab] = useState('data');
  // The job history only shows on the Analysis tab, so it is read when that tab is first opened.
  useEffect(() => {
    if (activeAnalysisTab === 'analysis') requestJobHistory?.();
  }, [activeAnalysisTab, requestJobHistory]);
  // The grouped light frames for the calibration line. They share the stacking panel's kept answer,
  // so showing the display again or going back to a target does not ask the backend again.
  const groupedFrames = useGroupedFrameStats(selectedTarget);
  const lightStats = useMemo<GroupedFrameStat[]>(() => groupedFrames.groups ?? [], [groupedFrames.groups]);

  // Calibration follows the one camera and optic a stack or analysis uses: the stack in use, when the
  // File Browser is not narrowed to a camera.
  const stackConfiguration = useMemo<StackConfigurationRef | null>(
    () => (currentStack
      ? {
          camera: currentStack.camera ?? '',
          focal_length_mm: currentStack.focal_length_mm ?? null,
          label: currentStack.configuration_key,
        }
      : null),
    [currentStack],
  );
  const calibrationScope = useMemo(
    () => chooseCalibrationScope(fileBrowserCamera, fileBrowserOptic, stackConfiguration),
    [fileBrowserCamera, fileBrowserOptic, stackConfiguration],
  );

  const multiCameraStatus = useMemo(() => {
    const filesToConsider = checkedFiles.size > 0
      ? allFiles?.filter(f => checkedFiles.has(f.path)) || []
      : filteredFiles;
    if (filesToConsider.length === 0) return { hasMultiple: false, cameras: [] as string[] };
    const cameras = new Set<string>();
    filesToConsider.forEach(f => { if (f.camera) cameras.add(f.camera); });
    return { hasMultiple: cameras.size > 1, cameras: Array.from(cameras) };
  }, [checkedFiles, allFiles, filteredFiles]);

  // Frames from more than one optic cannot be stacked together.
  const multiOpticStatus = useMemo(() => {
    const filesToConsider = checkedFiles.size > 0
      ? allFiles?.filter(f => checkedFiles.has(f.path)) || []
      : filteredFiles;
    return getMultiOpticStatus(filesToConsider);
  }, [checkedFiles, allFiles, filteredFiles]);

  const filterStatus = useMemo(() => {
    const filesToConsider = checkedFiles.size > 0
      ? allFiles?.filter(f => checkedFiles.has(f.path)) || []
      : filteredFiles;
    if (filesToConsider.length === 0) return { hasMultiple: false, filterType: null, filters: [] as string[] };
    const filters = new Set(filesToConsider.map(f => f.filter));
    return {
      hasMultiple: filters.size > 1,
      filterType: filters.size === 1 ? Array.from(filters)[0] : null,
      filters: Array.from(filters)
    };
  }, [checkedFiles, allFiles, filteredFiles]);

  // The frames the Stack Frames click sends: the ticked frames, or every listed frame when none is
  // ticked. Check Frames checks the same frames.
  const framesToStack = (): string[] =>
    checkedFiles.size > 0 ? Array.from(checkedFiles) : filteredFiles.map(f => f.path);

  // What the Analyze actions would send right now.
  const selectionInput = {
    filterType: filterStatus.filterType,
    stackPath: currentStack?.stacked_image ?? null,
    stackIsSpectrum: Boolean(currentStack?.is_spectrum),
    stacks,
    checkedFiles,
    filteredFilePaths: filteredFiles.map(f => f.path),
  };
  const analysisSelection = chooseAnalysisSelection(selectionInput);

  // Frame Analysis folded: the whole right column, Image Controls too, is just a strip on the right edge.
  if (analysisCollapsed) {
    return (
      <CollapsibleColumn
        collapsed
        side="right"
        onCollapsedChange={setAnalysisCollapsed}
        stripTitle="Frame Analysis"
      >
        {null}
      </CollapsibleColumn>
    );
  }

  return (
    <div className="image-processing-display__right panel-group">
      <SectionPanel
        title="Frame Analysis"
        onTitleClick={() => setAnalysisCollapsed(true)}
        className="image-processing-display__analysis-section frame-analysis-panel flex-fill"
        headerContent={
          <Tabs
            className="frame-analysis-panel__tabs"
            tabs={[
              { id: 'analysis', label: 'Analysis' },
              { id: 'data', label: 'Data' },
            ]}
            selectedId={activeAnalysisTab}
            onChange={setActiveAnalysisTab}
            ariaLabel="Frame Analysis views"
            idPrefix="frame-analysis"
          />
        }
      >
        <TabView
          noHeader={true}
          activeTabId={activeAnalysisTab}
          tabs={[
            {
              id: 'analysis',
              label: 'Analysis',
              content: (
                <>

                  <ProcessingStatus
                    isProcessing={isProcessing || isAnalyzing}
                    jobStatus={selectedJobStatus}
                    hasSelectedJob={Boolean(activeJobId)}
                    logLines={logLines}
                    onCancel={isProcessing ? cancelProcessingJob : (isAnalyzing ? cancelAnalysisJob : undefined)}
                    onClear={clearLogs}
                  />
                  <JobHistoryList
                    targetId={selectedTarget}
                    jobs={jobHistory}
                    pinnedJobs={targetActiveJobs}
                    loading={loadingHistory}
                    onSelectJob={handleSelectJob}
                    activeJobId={activeJobId}
                  />
                </>
              )
            },
            {
              id: 'data',
              label: 'Data',
              content: (
                <>
                  <StackedImagePanel
                    stack={currentStack}
                    targetId={selectedTarget}
                    selectedFile={selectedFile}
                    onView={handleSelectFile}
                    onShowHeader={onShowHeader}
                    stackRefreshKey={`${reloadKey}-${isProcessing ? 'busy' : 'idle'}`}
                    stacks={stacks}
                    onChooseStack={onChooseStack}
                  />
                  <StarShapesSummary
                    frameReport={frameReport}
                    frameStatuses={frameStatuses}
                    exposureS={exposureS}
                    selectedPath={selectedFile}
                    onSelectFrame={handleSelectFile}
                  />
                  <StackingGainSection
                    targetId={selectedTarget}
                    stackPath={currentStack && !currentStack.is_spectrum ? currentStack.stacked_image : ''}
                    refreshKey={`${reloadKey}-${isProcessing ? 'busy' : 'idle'}`}
                  />
                  <CalibrationLine lightFrames={lightStats} scope={calibrationScope} />
                </>
              )
            }
          ]}
        />
      </SectionPanel>
      {controlsCollapsed ? (
        <SectionPanel
          title="Image Controls"
          collapsed="down"
          onTitleClick={() => setControlsCollapsed(false)}
        >
          {null}
        </SectionPanel>
      ) : (
      <SectionPanel
        title="Image Controls"
        className="flex-auto"
        onTitleClick={() => setControlsCollapsed(true)}
      >
        <ImageDetailsManager
          selectedTarget={selectedTarget}
          commonName={commonName}
          catalogId={catalogId}
          setPendingTarget={setPendingTarget}
          setReloadKey={forceReload}
          onProcess={filteredFiles.length > 0 ? () => startProcessing(framesToStack()) : undefined}
          framesToStack={filteredFiles.length > 0 ? framesToStack : undefined}
          onCancel={cancelProcessingJob}
          onCancelAnalysis={cancelAnalysisJob}
          onShowPicture={handleSelectFile}
          onAddImages={handleAddImages}
          onAddTarget={() => setIsAddModalOpen(true)}
          isProcessing={isProcessing}
          jobError={jobError}
          hasMultipleCameras={multiCameraStatus.hasMultiple}
          selectedCameras={multiCameraStatus.cameras}
          hasMultipleOptics={multiOpticStatus.hasMultiple}
          selectedOptics={multiOpticStatus.focalLengths}
          hasNoFiles={checkedFiles.size === 0 && filteredFiles.length === 0}
          hasMultipleFilters={filterStatus.hasMultiple}
          selectedFilters={filterStatus.filters}
          onAnalyze={() => {
            if (analysisSelection) {
              startAnalysis(
                analysisSelection.paths, analysisSelection.filterType, analysisSelection.stages, analysisSelection.stackPath
              );
            }
          }}
          analyzeDisabledReason={analysisSelection ? undefined : NO_SOURCE_TO_ANALYZE_REASON}
          analysisSelectionInput={selectionInput}
          onAnalyzeStage={(stage: AnalysisStage) => {
            const stageSelection = chooseStageSelection(selectionInput, stage);
            if (stageSelection) {
              startAnalysis(stageSelection.paths, stageSelection.filterType, [stage], stageSelection.stackPath);
            }
          }}
          isAnalyzing={isAnalyzing}
          onOpenSiril={() => {
            openSiril();
          }}
          onReindex={selectedTarget ? async () => {
            await refreshTarget(selectedTarget, true);
            invalidate('targets', [selectedTarget]);
          } : undefined}
        />
      </SectionPanel>
      )}
    </div>
  );
};
