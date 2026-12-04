import React, { useCallback, useState } from 'react';
import { RadioListManager } from '../common/radioList/RadioListManager';
import { TargetListFilterPanel } from '../common/radioList/TargetListFilterPanel';
import { useTargetListLogic } from '../common/hooks/useTargetListLogic';
import { ListActions } from '../common/components/ListActions';
import { ConfirmDialog } from '../common/components/ConfirmDialog';
import { TargetViewerManager } from './targetViewerManager/TargetViewerManager';
import { usePersistentFlag } from '../common/hooks/usePersistentFlag';
import { TargetDetailsManager } from './targetDetailsManager/TargetDetailsManager';
import { useTargetContext } from '../common/context/TargetContext';
import { useTargetActions } from '../common/hooks/useTargetActions';
import { on as onEvent, emit as emitEvent } from '../common/utils/eventBus';
import { useRemoteStatusContext } from '../common/context/RemoteStatusContext';
import { useTargetImage } from './hooks/useTargetImage';
import { useNeighborPrefetch } from './hooks/useNeighborPrefetch';
import { useTargetPictures } from './hooks/useTargetPictures';
import { chooseDefaultPicture } from '../common/utils/pictureChoice';
import { GenericDisplayLayout } from '../common/components/GenericDisplayLayout';
import { useReportModeReady } from '../common/utils/appBootReadiness';
import { CitedFramesPanel } from './citedFrames/CitedFramesPanel';
import { useOpenedFrame } from './citedFrames/useOpenedFrame';
import './imageViewerDisplay.css';

/**
 * Main component for the target display view.
 * Coordinates target selection, viewing, and detail management.
 */
export const ImageViewerDisplay: React.FC = () => {
  const {
    selectedTarget,
    setSelectedTarget,
    pendingTarget,
    setPendingTarget,
    reloadKey,
    forceReload,
    catalogId,
    setCatalogId,
    commonName,
    setCommonName,
  } = useTargetContext();

  const { remoteTargets } = useRemoteStatusContext();
  const {
    items,
    filterPanel,
    filterText,
    setFilterText,
    highlightedIds,
    isLoading: isTargetListLoading,
  } = useTargetListLogic(reloadKey, pendingTarget, selectedTarget, setPendingTarget, setSelectedTarget, remoteTargets, false);

  const { saveTarget, confirmDeleteTarget } = useTargetActions();

  const [showDeleteConfirm, setShowDeleteConfirm] = useState(false);

  /** Callback to clear pending state once an image is successfully loaded. */
  const handleImageLoaded = useCallback((target: string) => {
    setSelectedTarget(target);
    setPendingTarget('');
  }, [setSelectedTarget, setPendingTarget]);

  const activeTarget = selectedTarget || pendingTarget;

  // Every picture of the target, newest first. The viewer opens on the newest picture of the default
  // configuration, else the newest of all; the picture chooser lists the rest. The choice is kept for this target while the app runs.
  const { pictures, loaded: picturesLoaded } = useTargetPictures(activeTarget);
  const [choice, setChoice] = useState<{ targetId: string; picturePath: string } | null>(null);
  const picture = pictures.find((candidate) => candidate.path === (choice?.targetId === activeTarget ? choice.picturePath : ''))
    ?? chooseDefaultPicture(pictures);
  const { imageUrl, imageBlob, previewBlob, loading, error } = useTargetImage(
    activeTarget,
    picture?.path ?? null,
    picturesLoaded,
    handleImageLoaded
  );
  useReportModeReady('Image Viewer', !loading);
  // Warm the pictures of the targets just above and below the selected one in the list.
  useNeighborPrefetch(items.map((item) => ({ id: item.id, hasImage: Boolean(item.isProcessed) })), activeTarget, !loading && !error);
  // A frame opened from the Evidence list is shown in place of the target's image.
  const { openedFrame, openFrame, closeFrame } = useOpenedFrame();
  // The stack behind the picture: the Astrometry switch labels its named stars. A stack's black and
  // white and color pictures are drawn on the same pixel grid, so the labels fit both.
  const stackPath = activeTarget === selectedTarget ? picture?.stackPath ?? null : null;

  const handleDeleteTarget = () => {
    if (activeTarget) setShowDeleteConfirm(true);
  };

  const confirmDelete = async () => {
    await confirmDeleteTarget();
    setShowDeleteConfirm(false);
  };

  /** Handles immediate target selection from the list. */
  const handleTargetSelect = useCallback((id: string) => {
    closeFrame();
    setSelectedTarget(id);
    setPendingTarget(id);
  }, [setSelectedTarget, setPendingTarget, closeFrame]);

  // The whole left column folds to a thin strip; the choice is remembered for this viewer.
  const [targetListCollapsed, setTargetListCollapsed] = usePersistentFlag('astrometrics:imageViewer:targetListCollapsed', false);

  // The right column (Information and Target Controls) folds to one strip, remembered separately.
  const [detailsCollapsed, setDetailsCollapsed] = usePersistentFlag('astrometrics:imageViewer:detailsCollapsed', false);

  const leftPanel = (
    <RadioListManager
      className="target-display__targets-manager"
      title="Targets"
      collapsed={targetListCollapsed}
      onCollapsedChange={setTargetListCollapsed}
      hideLabel="Hide target list"
      showLabel="Show target list"
      items={items}
      selectedId={selectedTarget}
      pendingId={pendingTarget}
      onSelect={handleTargetSelect}
      topPanel={<TargetListFilterPanel {...filterPanel} />}
      topPanelTitle="Filter Targets"
      filterText={filterText}
      onFilterTextChange={setFilterText}
      highlightedIds={highlightedIds}
      isLoading={isTargetListLoading}
      loadingMessage="Loading targets"
      emptyMessage="No targets in the catalog."
    />
  );

  const centerPanel = (
    <TargetViewerManager
      imageUrl={openedFrame ? openedFrame.imageUrl : imageUrl}
      imageBlob={openedFrame ? openedFrame.imageBlob : imageBlob}
      previewBlob={openedFrame ? null : previewBlob}
      loading={openedFrame ? openedFrame.loading : loading}
      error={openedFrame ? openedFrame.error : error}
      selectedTarget={selectedTarget}
      stackPath={stackPath}
      singleFrameShown={Boolean(openedFrame)}
      pictures={openedFrame ? undefined : pictures}
      picturePath={picture?.path ?? null}
      onPicturePathChange={(picturePath) => setChoice({ targetId: activeTarget, picturePath })}
    />
  );

  const rightPanel = (
    <TargetDetailsManager
      selectedTarget={activeTarget}
      catalogId={catalogId}
      commonName={commonName}
      onCatalogIdChange={setCatalogId}
      onCommonNameChange={setCommonName}
      onSaveTarget={saveTarget}
      onDeleteTarget={handleDeleteTarget}
      picturePath={picture?.path ?? null}
      collapsed={detailsCollapsed}
      onCollapsedChange={setDetailsCollapsed}
    />
  );

  return (
    <>
      <CitedFramesPanel onOpenFrame={openFrame} onClosed={closeFrame} />
      <GenericDisplayLayout
        className="target-display-container"
        leftPanel={leftPanel}
        centerPanel={centerPanel}
        rightPanel={rightPanel}
      />
      <ConfirmDialog
        open={showDeleteConfirm}
        title="Delete Target"
        message={`Are you sure you want to delete ${activeTarget}?`}
        onConfirm={confirmDelete}
        onCancel={() => setShowDeleteConfirm(false)}
      />
    </>
  );
};
