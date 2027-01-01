import React, { useCallback, useState } from 'react';
import { usePersistentFlag } from '../../common/hooks/usePersistentFlag';
import { SectionPanel } from '../../common/components/SectionPanel';
import { CollapsibleColumn } from '../../common/components/CollapsibleColumn';
import { SwitchDisplayButton } from '../../common/components/SwitchDisplayButton';
import { FitsViewerManager, FitsRendererHandle } from '../../common/fitsViewer/FitsViewerManager';
import { FileBrowser, FileBrowserToolbar } from '../fileBrowser/FileBrowser';
import type { FileItem } from '../fileBrowser/FileBrowser';
import type { FrameStatusInfo } from '../../common/utils/frameStatus';
import { AstrometryOverlayObject, AstrometryOverlayStar } from '../../common/services/astronomyService';
import { Button } from '../../common/components/Button';
import { DisplayModeSelect } from '../../common/fitsViewer/DisplayModeSelect';
import type { DisplayMode } from '../../common/fitsViewer/displayMode';
import { DetectionsToggle } from '../../common/fitsViewer/DetectionsToggle';
import { OverlayLegend } from '../../common/fitsViewer/OverlayLegend';
import { resolveTargetFramePath } from '../../common/services/imaging/measurementPath';
import type { BlinkState } from '../hooks/useBlinkPair';
import type { BlinkFocus } from '../utils/blinkView';
import type { RestoreView } from '../../common/fitsViewer/hooks/useViewPlacement';
import type { SavedViewport } from '../../common/utils/imageViewStore';

/** Shown under an Auto Stretch picture, which holds no pixel values. */

interface ViewerPanelContainerProps {
  // Viewer Props
  fitsRendererRef: React.RefObject<FitsRendererHandle | null>;
  imageUrl: string | null;
  imageBlob: Blob | null;
  imageFrameInfo: any;
  loading: boolean;
  error: string | null;
  selectedTarget: string;
  autoPanTrigger: number;
  disableStretch: boolean;
  /** How the viewer draws the image: Linear or Auto Stretch. */
  displayMode: DisplayMode;
  onDisplayModeChange: (mode: DisplayMode) => void;
  overlayStars?: AstrometryOverlayStar[];
  /** Galaxies, nebulae and galaxy groups seen on the stack picture. */
  overlayObjects?: AstrometryOverlayObject[];
  showAstrometryOverlay?: boolean;
  onToggleAstrometryOverlay?: () => void;
  isLoadingOverlay?: boolean;
  onStarClick?: (star: AstrometryOverlayStar) => void;
  selectedStarId?: string | null;
  /** True when the target has a stack; raw frames are then shown turned to match it. */
  matchStackTurn?: boolean;
  /** The Blink comparison of the picked frame with a typical frame of its night. */
  blink?: BlinkState;
  /** The file the viewer is showing, when it is not the picked file (the typical frame while blinking). */
  shownFile?: string | null;
  /** The star to center in the picture on screen, from Blink. */
  focusStar?: BlinkFocus | null;
  /** True while the Detections overlay is on. */
  detectionsEnabled: boolean;
  /** Called when the Detections switch is changed. */
  onDetectionsChange: (enabled: boolean) => void;
  /** A saved view for the viewer to put back, or null. */
  restoreView?: RestoreView | null;
  /** Called when the viewer's zoom or center changes. */
  onViewChange?: (view: SavedViewport) => void;

  // File Browser Props
  allFiles: any[];
  filteredFiles: any[];
  fileFilterText: string;
  setFileFilterText: (text: string) => void;
  fileBrowserCamera: string;
  setFileBrowserCamera: (camera: string) => void;
  selectedOptic?: string;
  setSelectedOptic?: (optic: string) => void;
  checkedFiles: Set<string>;
  handleRequestDeleteFiles: (paths: string[]) => void;
  onOpenHeaderModal: (path?: string) => void;
  onFileClick: (path: string | null) => void;
  selectedFile: string | null;
  toggleFile: (path: string | null) => void;
  toggleAllFiles: () => void;
  analysisResults: any;
  /** Each frame's status by file path, for the File Browser's Status column. */
  frameStatuses?: ReadonlyMap<string, FrameStatusInfo>;
  /** The frames the stacker set aside, listed in the File Browser. */
  setAsideFiles?: FileItem[];
  /** Puts one set-aside frame back into the target. */
  onPutBackFrame?: (path: string) => void;
}

/**
 * Component encapsulating the FITS viewer and File Browser sections.
 */
export const ViewerPanelContainer: React.FC<ViewerPanelContainerProps> = ({
  fitsRendererRef, imageUrl, imageBlob, imageFrameInfo, loading, error, selectedTarget,
  autoPanTrigger, disableStretch, displayMode, onDisplayModeChange,
  overlayStars, overlayObjects, showAstrometryOverlay, onToggleAstrometryOverlay, isLoadingOverlay, onStarClick,
  selectedStarId, matchStackTurn, blink, shownFile, focusStar,
  detectionsEnabled, onDetectionsChange, restoreView, onViewChange,
  allFiles, filteredFiles, fileFilterText, setFileFilterText, fileBrowserCamera, setFileBrowserCamera, selectedOptic, setSelectedOptic,
  checkedFiles, handleRequestDeleteFiles, onOpenHeaderModal, onFileClick, selectedFile,
  toggleFile, toggleAllFiles, analysisResults, frameStatuses, setAsideFiles, onPutBackFrame
}) => {
  // True while the picture is at its smallest zoom (the fit), so the zoom-out button is off.
  const [viewAtMinimumZoom, setViewAtMinimumZoom] = useState(false);
  // True while the File Browser is folded down to a tab bar, which gives the viewer the full height.
  const [browserCollapsed, setBrowserCollapsed] = usePersistentFlag('astrometrics:imageProcessing:browserCollapsed', false);

  /** Finds the FITS file on screen: the file picked in the browser, else the light frame being shown. */
  const resolveMeasurePath = useCallback(async (): Promise<string | null> => {
    if (shownFile ?? selectedFile) return shownFile ?? selectedFile;
    if (imageFrameInfo && imageFrameInfo.exposureS !== null && imageFrameInfo.objectId) {
      return resolveTargetFramePath(
        imageFrameInfo.objectId, imageFrameInfo.gain, imageFrameInfo.exposureS, imageFrameInfo.index ?? 0
      );
    }
    return null;
  }, [shownFile, selectedFile, imageFrameInfo]);

  return (
    <div className="image-processing-display__center">
      <SectionPanel
        title="FITS Viewer"
        className="image-processing-display__viewer-section"
        titleEnd={showAstrometryOverlay
          ? <OverlayLegend stars={overlayStars ?? []} objects={overlayObjects ?? []} />
          : undefined}
        headerContent={
          <div className="fits-header-controls">
            <DisplayModeSelect mode={displayMode} onChange={onDisplayModeChange} />
            <DetectionsToggle enabled={detectionsEnabled} onChange={onDetectionsChange} />
            <Button
              size="small"
              active={showAstrometryOverlay}
              onClick={onToggleAstrometryOverlay}
              disabled={isLoadingOverlay}
            >
              {isLoadingOverlay ? "Getting stars" : "Astrometry"}
            </Button>
            {blink?.applies && (
              <>
                <Button
                  size="small"
                  active={blink.blinkOn}
                  disabled={!blink.ready}
                  onClick={blink.toggle}
                >
                  Blink
                </Button>
                {blink.note && (
                  <span className="fits-header-controls__note" data-testid="blink-note">{blink.note}</span>
                )}
              </>
            )}
            <Button size="small" onClick={() => fitsRendererRef.current?.zoomIn()}>+</Button>
            <Button size="small" aria-label="Zoom out" disabled={viewAtMinimumZoom} onClick={() => fitsRendererRef.current?.zoomOut()}>-</Button>
            <Button size="small" onClick={() => fitsRendererRef.current?.zoomToFit()}>Fit</Button>
            <Button size="small" aria-label="Actual size" onClick={() => fitsRendererRef.current?.zoomToScale(1.0)}>1:1</Button>
            <SwitchDisplayButton targetDisplay="Image Viewer" selectedTarget={selectedTarget} />
          </div>
        }
      >
        <FitsViewerManager
          ref={fitsRendererRef}
          onMinimumZoomChange={setViewAtMinimumZoom}
          imageUrl={imageUrl}
          imageBlob={imageBlob}
          frameInfo={imageFrameInfo}
          loading={loading}
          error={error}
          selectedTarget={selectedTarget}
          autoPanTrigger={autoPanTrigger}
          disableStretch={disableStretch}
          stretch={displayMode === 'auto-stretch'}
          overlayStars={overlayStars}
          overlayObjects={overlayObjects}
          showOverlay={showAstrometryOverlay}
          onStarClick={onStarClick}
          selectedStarId={selectedStarId}
          showDetections={detectionsEnabled}
          matchStackTurn={matchStackTurn}
          resolveMeasurePath={resolveMeasurePath}
          acceptPrefetch={Boolean(blink?.ready)}
          focusStar={focusStar}
          restoreView={restoreView}
          onViewChange={onViewChange}
        />
      </SectionPanel>
      <CollapsibleColumn
        collapsed={browserCollapsed}
        side="bottom"
        onCollapsedChange={setBrowserCollapsed}
        stripTitle="File Browser"
        selectedLabel={`${filteredFiles.length} frames`}
      >
        <SectionPanel
          title="File Browser"
          className="image-processing-display__browser-section"
          onTitleClick={() => setBrowserCollapsed(true)}
          headerContent={
            <div className="image-processing-display__browser-header">
              <FileBrowserToolbar
                className="file-browser__toolbar--header"
                files={allFiles}
                searchTerm={fileFilterText}
                onSearchChange={setFileFilterText}
                selectedCamera={fileBrowserCamera}
                onCameraChange={setFileBrowserCamera}
                selectedOptic={selectedOptic}
                onOpticChange={setSelectedOptic}
                checkedFiles={checkedFiles}
                onDeleteFiles={handleRequestDeleteFiles}
                onShowHeader={() => onOpenHeaderModal(selectedFile || undefined)}
              />
            </div>
          }
        >
          <FileBrowser
            files={filteredFiles}
            searchTerm={fileFilterText}
            onSearchChange={setFileFilterText}
            rejectedFiles={analysisResults?.rejected_files || []}
            onSelectFile={onFileClick}
            selectedFile={selectedFile}
            onDeleteFiles={handleRequestDeleteFiles}
            checkedFiles={checkedFiles}
            onToggleFile={toggleFile}
            onToggleAll={toggleAllFiles}
            selectedCamera={fileBrowserCamera}
            frameStatuses={frameStatuses}
            setAsideFiles={setAsideFiles}
            onPutBackFrame={onPutBackFrame}
          />
        </SectionPanel>
      </CollapsibleColumn>
    </div>
  );
};
