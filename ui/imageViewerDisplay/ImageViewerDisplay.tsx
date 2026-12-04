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
import { useColorPreview } from './hooks/useColorPreview';
import { useTargetStackPath } from './hooks/useTargetStackPath';
import type { PictureChoice } from './targetViewerManager/TargetViewerManager';
import { GenericDisplayLayout } from '../common/components/GenericDisplayLayout';
import { useReportModeReady } from '../common/utils/appBootReadiness';
import { CitedFramesPanel } from './citedFrames/CitedFramesPanel';
import { useOpenedFrame } from './citedFrames/useOpenedFrame';
import './imageViewerDisplay.css';

/** The picture shown first for a target that has a color picture: the color one. */
const DEFAULT_PICTURE_CHOICE: PictureChoice = 'color';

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

  const { imageUrl, imageBlob, previewBlob, loading, error } = useTargetImage(
    activeTarget,
    handleImageLoaded
  );
  useReportModeReady('Image Viewer', !loading);
  // Warm the pictures of the targets just above and below the selected one in the list.
  useNeighborPrefetch(items.map((item) => ({ id: item.id, hasImage: Boolean(item.isProcessed) })), activeTarget, !loading && !error);
  // A frame opened from the Evidence list is shown in place of the target's image.
  const { openedFrame, openFrame, closeFrame } = useOpenedFrame();
  // Black and white or color, for targets that have a color picture. Color comes first: it is the
  // picture made from the stacks of both cameras. Black and white is one click away on the switch,
  // and the choice is kept while the app runs. A target with no color picture shows black and white.
  const [pictureChoice, setPictureChoice] = useState<PictureChoice>(DEFAULT_PICTURE_CHOICE);
  const colorPreview = useColorPreview(activeTarget, pictureChoice === 'color');
  const colorAvailable = Boolean(colorPreview.colorPreviewPath) && !openedFrame;
  // While the color picture is still being read, the black-and-white picture stays on screen, so the
  // viewer keeps its zoom and position when the color picture takes its place.
  const showColor = colorAvailable && pictureChoice === 'color'
    && (Boolean(colorPreview.imageUrl) || Boolean(colorPreview.error) || !imageUrl);
  // The imaging stack behind the picture: the Astrometry switch labels its named stars. Both the
  // black-and-white and the color picture are drawn on the stack's processed picture grid.
  const stackPath = useTargetStackPath(selectedTarget, reloadKey);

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
      imageUrl={openedFrame ? openedFrame.imageUrl : showColor ? colorPreview.imageUrl : imageUrl}
      imageBlob={openedFrame ? openedFrame.imageBlob : showColor ? colorPreview.imageBlob : imageBlob}
      previewBlob={openedFrame || showColor ? null : previewBlob}
      loading={openedFrame ? openedFrame.loading : showColor ? colorPreview.loading : loading}
      error={openedFrame ? openedFrame.error : showColor ? colorPreview.error : error}
      selectedTarget={selectedTarget}
      stackPath={stackPath}
      singleFrameShown={Boolean(openedFrame)}
      colorPicturePath={showColor ? colorPreview.colorPreviewPath : null}
      pictureChoice={colorAvailable ? pictureChoice : undefined}
      onPictureChoiceChange={setPictureChoice}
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
      pictureShown={showColor ? 'color' : 'mono'}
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
