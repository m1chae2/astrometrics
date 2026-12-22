import React, { ReactNode } from 'react';
import { GenericDisplayLayout } from '../common/components/GenericDisplayLayout';
import { ConfirmDialog, type Props as ConfirmDialogProps } from '../common/components/ConfirmDialog';
import { AddTargetModal } from '../common/components/AddTargetModal';
import { FitsHeaderModal } from '../common/components/FitsHeaderModal';
import './imageProcessingDisplay.css';

/**
 * Props for the ImageProcessingLayout component.
 */
interface ImageProcessingLayoutProps {
    leftPanel: ReactNode;
    centerPanel: ReactNode;
    rightPanel: ReactNode;
    // Modals state
    isAddModalOpen: boolean;
    onCloseAddModal: () => void;
    onAddTargetSubmit: (name: string, ra: string, dec: string) => Promise<void>;

    /** The delete window of the target. */
    deleteDialog: ConfirmDialogProps;

    /** The delete window of the ticked files. */
    fileDeleteDialog: ConfirmDialogProps;

    isHeaderModalOpen: boolean;
    onCloseHeaderModal: () => void;
    targetId: string | null;
    selectedHeaderPath: string | null;
}

/**
 * Pure Layout component for Image Processing Display.
 * Orchestrates positions of panels and global modals.
 */
export const ImageProcessingLayout: React.FC<ImageProcessingLayoutProps> = ({
    leftPanel,
    centerPanel,
    rightPanel,
    isAddModalOpen,
    onCloseAddModal,
    onAddTargetSubmit,
    deleteDialog,
    fileDeleteDialog,
    isHeaderModalOpen,
    onCloseHeaderModal,
    targetId,
    selectedHeaderPath
}) => {
    return (
        <>
            <AddTargetModal
                isOpen={isAddModalOpen}
                onClose={onCloseAddModal}
                onAdd={onAddTargetSubmit}
            />
            <GenericDisplayLayout
                className="image-processing-display"
                leftPanel={leftPanel}
                centerPanel={centerPanel}
                rightPanel={rightPanel}
            />
            <ConfirmDialog {...deleteDialog} />
            <ConfirmDialog {...fileDeleteDialog} />
            <FitsHeaderModal
                isOpen={isHeaderModalOpen}
                onClose={onCloseHeaderModal}
                targetId={targetId}
                filePath={selectedHeaderPath}
            />
        </>
    );
};
