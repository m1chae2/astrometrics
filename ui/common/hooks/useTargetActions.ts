/**
 * @file useTargetActions.ts
 * @description Shared hook for target-related actions (save, delete, create).
 */
import { useState } from 'react';
import { useTargetContext } from '../context/TargetContext';
import { fetchTargetObject, updateTargetById, deleteObject, createTarget } from '../services/targetService';
import type { DeleteAnswer } from '../types/backendTypes';
import { FRAMES_STAY, countDeletedThings } from '../utils/describeDelete';
import { emitToast } from '../utils/emitToast';
import { emit as emitEvent } from '../utils/eventBus';
import { reportError } from '../utils/reportError';

/**
 * Shared hook for common target operations.
 * Consolidates business logic that was previously duplicated across displays.
 */
export function useTargetActions() {
    const {
        selectedTarget, setSelectedTarget, pendingTarget, setPendingTarget,
        catalogId, commonName, invalidate
    } = useTargetContext();

    const activeTarget = pendingTarget || selectedTarget;
    const [deletion, setDeletion] = useState<{ id: string; answer: DeleteAnswer | null } | null>(null);

    /**
     * Saves changes made to the currently selected target.
     */
    const saveTarget = async (): Promise<void> => {
        if (!activeTarget) {
            emitToast('No target selected', 'error');
            return;
        }
        try {
            // Fetch current serialized object to pick up values we don't edit directly.
            const existing = await fetchTargetObject(activeTarget);
            const existingObj = (existing ?? {}) as Record<string, unknown>;

            const objectInfo: Record<string, unknown> = {};
            const newId = catalogId || activeTarget;
            objectInfo['id'] = String(newId);

            // Handle common name priority
            objectInfo['common_name'] = commonName ||
                (existingObj['common_name'] as string) ||
                (existingObj['common_name'] as string) ||
                '';

            await updateTargetById(activeTarget, objectInfo);

            // Notify other components that targets have been updated.
            emitEvent('targetsUpdated', { id: activeTarget });
            emitToast(`Saved changes to ${newId}`, 'success', 'database');

            // Update selection if the ID has changed.
            if (newId !== activeTarget) {
                setSelectedTarget(newId);
            }
            invalidate('targets', [activeTarget, String(newId)]);
        } catch (err) {
            reportError(err, 'saveTarget');
        }
    };

    /** Opens the delete window for the selected target. */
    const requestDeleteTarget = (): void => {
        if (activeTarget) setDeletion({ id: activeTarget, answer: null });
    };

    /**
     * Deletes the target the window names. A target with results is not
     * deleted at once: the window then shows the list, and the next click
     * deletes it.
     */
    const confirmDeleteTarget = async (): Promise<void> => {
        if (!deletion) return;
        const { id, answer } = deletion;
        try {
            const next = await deleteObject(id, answer?.token ?? undefined);
            if (!next.deleted) {
                setDeletion({ id, answer: next });
                return;
            }
            setDeletion(null);
            if (next.failed.length > 0) {
                emitToast(`${next.failed.length} files of ${id} could not be deleted, so ${id} stays. Delete it again to finish.`, 'error');
            } else {
                emitToast(`Deleted ${id}`, 'success');
                setSelectedTarget('');
                setPendingTarget('');
            }
            invalidate('targets', [id]);
        } catch {
            // The service has shown the error. The list may be out of date now.
            setDeletion(null);
        }
    };

    /** What the delete window shows. Closed while nothing is being deleted. */
    const deleteDialog = {
        open: deletion !== null,
        title: 'Delete Target',
        message: deletion?.answer
            ? `Deleting ${deletion.id} removes ${countDeletedThings(deletion.answer)}. ${FRAMES_STAY}`
            : `Delete ${deletion?.id ?? ''}? ${FRAMES_STAY}`,
        items: deletion?.answer?.files ?? [],
        confirmLabel: deletion?.answer ? 'Delete all of this' : 'Delete',
        onConfirm: () => void confirmDeleteTarget(),
        onCancel: () => setDeletion(null),
    };

    /**
     * Creates a new target in the catalog.
     */
    const handleCreateTarget = async (name: string, ra?: string, dec?: string): Promise<void> => {
        try {
            await createTarget(name, ra, dec);
            invalidate('targets');
            emitToast(`Created target ${name}`, 'success');
        } catch (err) {
            reportError(err, 'createTarget');
        }
    };

    return { saveTarget, requestDeleteTarget, deleteDialog, handleCreateTarget };
}
