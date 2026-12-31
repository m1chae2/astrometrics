/**
 * @file StackedImagePanel.tsx
 * @description Component displaying the stack in use for a target (an image stack or a spectrum),
 * with options to view FITS headers and preview the stack in the viewer. A target with more than
 * one stack gets a chooser listing every stack, each keyed by the path of its file.
 */
import React, { useEffect, useState } from 'react';
import { fetchTargetFrameHeader } from '../../common/services/targetService';
import { StackSummaryPanel } from './StackSummaryPanel';
import { Button } from '../../common/components/Button';
import { DetailRow } from '../../common/components/DetailList';
import { PopoverSelect } from '../../common/components/PopoverSelect';
import type { ListedStack } from '../../common/types/backendTypes';
import { stackChoiceOptions } from '../utils/stackChoices';
import {
    formatPlateScale, formatRotation, headerEntriesToCards, measurePlateGeometry,
} from '../../common/fitsViewer/plateGeometry';
import type { PlateGeometry } from '../../common/fitsViewer/plateGeometry';

interface StackedImagePanelProps {
    /** The stack in use, or null when the target has none. */
    stack: ListedStack | null;
    targetId: string | null;
    selectedFile?: string | null;
    onView: (path: string | null) => void;
    onShowHeader?: (path: string) => void;
    /** Changes when a stack finishes, so the stack summary reads again. */
    stackRefreshKey?: string | number;
    /** Every stack of the target, newest first. The chooser shows when there are two or more. */
    stacks?: readonly ListedStack[];
    /** Called with the file of the stack the person chose. */
    onChooseStack?: (stackPath: string) => void;
}

/** What one stack's own FITS header tells: its exposure time and its plate solution. */
interface StackHeaderInfo {
    exposure: number | null;
    geometry: PlateGeometry | null;
}

const NO_HEADER_INFO: StackHeaderInfo = { exposure: null, geometry: null };

/**
 * Reads one stack's FITS header, silently. A stack with no readable header gives no values.
 *
 * @param stackPath File path of the stack, or an empty string when there is none.
 * @param targetId Target the stack belongs to.
 * @returns The exposure time and plate geometry of that stack only.
 */
const useStackHeaderInfo = (stackPath: string | undefined, targetId: string | null): StackHeaderInfo => {
    const [info, setInfo] = useState<{ path: string; value: StackHeaderInfo } | null>(null);

    useEffect(() => {
        const normTarget = targetId ? targetId.toLowerCase().replace(/[^a-z0-9]/g, '') : '';
        const normPath = stackPath ? stackPath.toLowerCase().replace(/[^a-z0-9]/g, '') : '';
        if (!stackPath || !targetId || !normPath.includes(normTarget)) {
            return;
        }
        let cancelled = false;
        fetchTargetFrameHeader(targetId, stackPath, { silent: true })
            .then(entries => {
                if (cancelled || !entries) return;
                const exptimeEntry = entries.find(e => e.key.toUpperCase() === 'EXPTIME');
                const parsed = exptimeEntry && exptimeEntry.value != null ? parseFloat(String(exptimeEntry.value)) : NaN;
                setInfo({
                    path: stackPath,
                    value: {
                        exposure: !isNaN(parsed) && parsed > 0 ? parsed : null,
                        geometry: measurePlateGeometry(headerEntriesToCards(entries)),
                    },
                });
            })
            .catch(() => {
                if (!cancelled) setInfo(null);
            });
        return () => { cancelled = true; };
    }, [stackPath, targetId]);

    return info && info.path === stackPath ? info.value : NO_HEADER_INFO;
};

/**
 * The block of the stack in use, an image or a spectrum: one list of the chooser, the file with its
 * buttons, the plate scale and rotation (only when the stack's own header holds a plate solution),
 * and the stack's details below. The exposure and plate values come from the stack's own FITS header.
 */
export const StackedImagePanel: React.FC<StackedImagePanelProps> = ({
    stack,
    targetId,
    selectedFile,
    onView,
    onShowHeader,
    stackRefreshKey,
    stacks = [],
    onChooseStack,
}) => {
    const stackPath = stack?.stacked_image ?? '';
    const header = useStackHeaderInfo(stackPath || undefined, targetId);
    const filename = stackPath.split(/[/\\]/).pop() || stackPath;
    const isViewing = selectedFile === stackPath;
    // The picker is shown only when there is more than one stack to choose from.
    const showPicker = stacks.length > 1 && Boolean(onChooseStack);

    if (!stack) return null;
    return (
        <div className="stacked-image-panel-container">
            <StackSummaryPanel targetId={targetId} stackPath={stackPath} kind={stack.is_spectrum ? 'spectral' : 'imaging'}
                refreshKey={stackRefreshKey} exposureS={header.exposure}>
                {showPicker && (
                    <DetailRow label="Stack" data-testid="stack-choice-row">
                        <PopoverSelect
                            label="Stack to show"
                            options={stackChoiceOptions(stacks)}
                            selectedId={stackPath}
                            onSelect={(id) => { if (id && onChooseStack) onChooseStack(id); }}
                            size="compact"
                        />
                    </DetailRow>
                )}
                <DetailRow label="File">
                    <div className="stack-summary__file">
                        <span className="stack-summary__file-name">{filename}</span>
                        <span className="stacked-image-panel__actions">
                            {onShowHeader && (
                                <Button variant="secondary" size="small" onClick={() => onShowHeader(stackPath)}>
                                    Header Info
                                </Button>
                            )}
                            <Button variant="primary" size="small" active={isViewing} onClick={() => onView(stackPath)}>
                                {isViewing ? 'Viewing' : 'View'}
                            </Button>
                        </span>
                    </div>
                </DetailRow>
                {header.geometry && (
                    <>
                        <DetailRow label="Plate scale" data-testid="stack-plate-scale">{formatPlateScale(header.geometry)}</DetailRow>
                        <DetailRow label="Rotation" data-testid="stack-plate-rotation">{formatRotation(header.geometry)}</DetailRow>
                    </>
                )}
            </StackSummaryPanel>
        </div>
    );
};
