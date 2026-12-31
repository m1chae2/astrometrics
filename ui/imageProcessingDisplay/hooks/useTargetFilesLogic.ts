import { useState, useEffect, useMemo, useCallback, useLayoutEffect, useRef } from 'react';
import { fetchTargetFiles } from '../../common/services/targetService';
import { deleteFiles } from '../../common/services/imaging/imageService';
import { emitToast } from '../../common/utils/emitToast';
import { useOnValueChange } from './useOnValueChange';
import { matchesQuery } from '../../common/utils/searchLogic';
import { FileItem } from '../fileBrowser/FileBrowser';
import { putBackFrames } from '../../common/services/imaging/frameReviewService';
import { useFrameStatuses } from './useFrameStatuses';
import { buildFrameStatusLookup } from '../../common/utils/frameStatus';
import type { DeleteAnswer, ListedStack } from '../../common/types/backendTypes';
import { buildOpticOptions, chooseDefaultOptic, filterFilesByCamera, filterFilesByOptic } from '../utils/opticSelection';
import { chooseDefaultStack } from '../utils/stackChoices';

/**
 * Hook to manage file listing, filtering, and deletion for a target.
 *
 * @param selectedTarget - The ID of the currently selected target.
 * @param reloadKey - A key to trigger reloading of files.
 * @returns Object containing file state and handlers.
 *
 * @example
 * const { allFiles, filteredFiles, handleDelete } = useTargetFilesLogic('target-1', 0);
 */
export const useTargetFilesLogic = (selectedTarget: string, reloadKey: number, shouldFetch: boolean = true) => {
    // See the matching comment in useStackingJob.ts: deriving "is loading"
    // from a pending-vs-settled key comparison (rather than a boolean this
    // hook's own effect toggles) keeps it correct the instant `shouldFetch`
    // flips true, even when that flip happens one render after some other
    // state (e.g. the shared target list confirming this target is local)
    // resolves -- a plain effect-toggled flag would read stale for that one
    // render, which is exactly the render callers gating "fully loaded" on
    // it (see ImageProcessingDisplay.tsx's app boot readiness check) would
    // otherwise sample.
    const pendingFilesKey = selectedTarget && shouldFetch ? `${selectedTarget}:${reloadKey}` : null;
    const [settledFilesKey, setSettledFilesKey] = useState<string | null>(null);
    const isLoadingFiles = pendingFilesKey !== null && settledFilesKey !== pendingFilesKey;

    // Each frame's status (with the frames set aside).
    const frameReview = useFrameStatuses(selectedTarget, shouldFetch);

    const [allFiles, setAllFiles] = useState<FileItem[]>([]);
    const [exposureCounts, setExposureCounts] = useState<Record<string, number>>({});
    const [fileFilterText, setFileFilterText] = useState('');
    const [selectedFile, setSelectedFile] = useState<string | null>(null);
    const [totalExposure, setTotalExposure] = useState<number>(0);
    // Every stack of the target (images and spectra), newest first (empty when it has none).
    const [stacks, setStacks] = useState<ListedStack[]>([]);
    // The path of the stack the person chose. null means "not chosen yet, use the default stack".
    const [chosenStackPath, setChosenStackPath] = useState<string | null>(null);

    // The optic the user picked: null means "not picked yet, use the default",
    // and '' means the user chose "All optics". The default follows the newest
    // frame, so it can change when new frames arrive. A picked optic does not.
    const [chosenOptic, setChosenOptic] = useState<string | null>(null);

    // The camera picked in the File Browser ('All' shows every camera). It lives
    // here so the Stack button uses the same frames the File Browser shows.
    const [selectedCamera, setSelectedCameraState] = useState('All');
    // A new camera may not have the optic that was picked, so the optic goes
    // back to its default for that camera.
    const setSelectedCamera = useCallback((camera: string) => {
        setSelectedCameraState(camera);
        setChosenOptic(null);
    }, []);

    // File Deletion State
    const [fileDeletion, setFileDeletion] = useState<{ paths: string[]; targetId: string; listed: DeleteAnswer } | null>(null);

    /** The target on screen, for answers that arrive after the user moved on to another one. */
    const shownTargetRef = useRef(selectedTarget);
    useLayoutEffect(() => { shownTargetRef.current = selectedTarget; }, [selectedTarget]);

    const loadTargetFiles = useCallback((targetId: string, settledKey: string) => {
        fetchTargetFiles(targetId).then(res => {
            // A late answer would put another target's stacks and frames under this one's name.
            if (shownTargetRef.current !== targetId) return;
            const mappedFiles: FileItem[] = (res.files || []).map(f => ({
                path: f.path,
                name: f.name,
                camera: f.camera ?? '',
                gain: f.gain ?? null,
                exposure_s: f.exposure_s ?? null,
                offset: f.offset ?? null,
                filter: f.filter ?? '',
                date: f.date ?? '',
                focal_length_mm: f.focal_length_mm ?? null,
            }));

            setAllFiles(mappedFiles);
            setExposureCounts(res.exposure_counts || {});
            setStacks(res.stacks ?? []);
            setTotalExposure(res.total_exposure ?? 0);
        }).catch(err => {
            console.error("Failed to load target files", err);
            if (shownTargetRef.current !== targetId) return;
            setAllFiles([]);
            setStacks([]);
            setTotalExposure(0);
            setExposureCounts({});
        }).finally(() => {
            if (shownTargetRef.current === targetId) setSettledFilesKey(settledKey);
        });
    }, []);


    // Forget the previous target's files while rendering, before any effect runs.
    // A reset done in an effect would come one commit late, and in that commit the
    // old stack path and the old picked file would be asked for again under the
    // new target (including when a paused display is shown again after a switch).
    // Showing the display again with the same target changes nothing here.
    const [filesOwnerTarget, setFilesOwnerTarget] = useState(selectedTarget);
    if (filesOwnerTarget !== selectedTarget) {
        setFilesOwnerTarget(selectedTarget);
        setStacks([]);
        setChosenStackPath(null);
        setSelectedFile(null);
        setAllFiles([]);
        setExposureCounts({});
        setTotalExposure(0);
        setChosenOptic(null);
        setSelectedCameraState('All');
    }

    useEffect(() => {
        if (!selectedTarget || !shouldFetch) {
            setAllFiles([]);
            return;
        }
        loadTargetFiles(selectedTarget, `${selectedTarget}:${reloadKey}`);
    }, [selectedTarget, reloadKey, loadTargetFiles, shouldFetch]);

    // Optic choices and their frame counts are for the selected camera only.
    const opticOptions = useMemo(
        () => buildOpticOptions(filterFilesByCamera(allFiles, selectedCamera)),
        [allFiles, selectedCamera],
    );
    const defaultOptic = useMemo(() => chooseDefaultOptic(allFiles, selectedCamera), [allFiles, selectedCamera]);
    const selectedOptic = chosenOptic ?? defaultOptic;

    // The stack in use: the chosen one, or else the newest stack of the default configuration (the
    // newest stack overall when that configuration has none). A choice that is no longer listed (the
    // stack was remade or removed) falls back to that default.
    const currentStack = useMemo(
        () => stacks.find(stack => stack.stacked_image === chosenStackPath) ?? chooseDefaultStack(stacks),
        [chosenStackPath, stacks],
    );

    // Each picture's status as the screen shows it: the stack in use judges the pictures of its own
    // camera, optic and filter. The File Browser and the frame status timeline both show these.
    const statuses = useMemo(
        () => buildFrameStatusLookup(frameReview.report, currentStack?.stacked_image),
        [frameReview.report, currentStack?.stacked_image],
    );

    const filteredFiles = useMemo(() => {
        const opticFiles = filterFilesByOptic(filterFilesByCamera(allFiles, selectedCamera), selectedOptic);
        if (!fileFilterText) return opticFiles;
        return opticFiles.filter(f => matchesQuery({ ...f, status: statuses.get(f.path)?.filterText }, fileFilterText));
    }, [allFiles, fileFilterText, selectedCamera, selectedOptic, statuses]);

    // The frames the stacker moved into `_excluded`. They are not part of the target's frames, so
    // they stay out of every stack and delete; the File Browser shows them so none disappears.
    const setAsideFiles = useMemo<FileItem[]>(
        () => (frameReview.report?.frames ?? [])
            .filter(frame => frame.state === 'set_aside')
            .map(frame => ({
                path: frame.path,
                name: frame.name,
                camera: frame.camera ?? '',
                gain: null,
                exposure_s: frame.exposure_s ?? null,
                offset: frameReview.report?.set_aside_offsets?.[frame.path] ?? null,
                filter: frame.filter ?? '',
                date: frame.date ?? '',
            })),
        [frameReview.report],
    );

    /** Moves one set-aside frame back into the target, then reads the frames and statuses again. */
    const putBackFrame = useCallback(async (path: string) => {
        if (!selectedTarget) return;
        try {
            const restored = await putBackFrames(selectedTarget, [path]);
            if (restored.length > 0) {
                emitToast('Put the frame back. Every later stack uses it.', 'success');
            } else {
                emitToast('The frame could not be put back: its old place is taken or it has no record.', 'warning');
            }
            loadTargetFiles(selectedTarget, `${selectedTarget}:${reloadKey}`);
            frameReview.reload();
        } catch (e) {
            emitToast(`Failed to put the frame back: ${e}`, 'error');
        }
    }, [selectedTarget, reloadKey, loadTargetFiles, frameReview]);

    /** Asks the backend for the list of files a delete would remove, and shows it. */
    const handleRequestDeleteFiles = async (paths: string[]) => {
        if (!selectedTarget || paths.length === 0) return;
        const listed = await deleteFiles(paths, selectedTarget);
        if (listed?.token) setFileDeletion({ paths, targetId: selectedTarget, listed });
    };

    /** Deletes the files the window lists. */
    const confirmDeleteFiles = async () => {
        if (!fileDeletion) return;
        const { paths, targetId, listed } = fileDeletion;
        setFileDeletion(null);
        const done = await deleteFiles(paths, targetId, listed.token ?? undefined);
        if (!done) return;
        if (done.failed.length > 0) {
            emitToast(`${done.failed.length} files could not be deleted: ${done.failed[0].reason}`, 'error');
        } else {
            emitToast(`Deleted ${done.files.length} files.`, 'success');
        }
        loadTargetFiles(targetId, `${targetId}:${reloadKey}`);
    };

    /** What the delete window of the ticked files shows. */
    const fileDeleteDialog = {
        open: fileDeletion !== null,
        title: 'Delete Files',
        message: `Delete ${fileDeletion?.listed.files.length ?? 0} frame files from your disk? This cannot be undone. Stacks stay.`,
        items: fileDeletion?.listed.files ?? [],
        onConfirm: () => void confirmDeleteFiles(),
        onCancel: () => setFileDeletion(null),
    };

    // The frames ticked for batch actions (delete, stack, check).
    const [storedTicks, setCheckedFiles] = useState<Set<string>>(new Set());

    // Ticked frames belong to one target. Switching targets clears them, so a
    // stack, analysis or delete never acts on frames picked for another target.
    useOnValueChange(selectedTarget, () => {
        setCheckedFiles(new Set());
    });

    // Delete and Stack must only act on what the File Browser lists, so a frame
    // hidden by the camera, optic or search loses its tick.
    const listedPaths = useMemo(() => new Set(filteredFiles.map(file => file.path)), [filteredFiles]);
    const checkedFiles = useMemo(
        () => new Set(Array.from(storedTicks).filter(path => listedPaths.has(path))),
        [storedTicks, listedPaths],
    );
    // Drop the hidden ticks for good, while rendering, so they do not come back when
    // the frame is listed again. An empty file list means the list is still being
    // read (or could not be read), not that frames were hidden, so the ticks wait.
    if (shouldFetch && allFiles.length > 0 && checkedFiles.size < storedTicks.size) {
        setCheckedFiles(checkedFiles);
    }

    const toggleFile = useCallback((path: string | null) => {
        if (!path) return;
        const newSet = new Set(storedTicks);
        if (newSet.has(path)) newSet.delete(path);
        else newSet.add(path);
        setCheckedFiles(newSet);
    }, [storedTicks]);

    const toggleAllFiles = useCallback((filesToToggle?: FileItem[]) => {
        // The File Browser also shows set-aside frames. They are not listed here,
        // so they cannot be ticked.
        const targets = (filesToToggle || filteredFiles).filter(f => listedPaths.has(f.path));
        if (targets.length === 0) return;

        const allChecked = targets.every(f => storedTicks.has(f.path));
        const newSet = new Set(storedTicks);

        if (allChecked) {
            // Uncheck only those in the current list
            targets.forEach(f => newSet.delete(f.path));
        } else {
            // Check all in the current list
            targets.forEach(f => newSet.add(f.path));
        }
        setCheckedFiles(newSet);
    }, [storedTicks, filteredFiles, listedPaths]);

    return {
        allFiles,
        isLoadingFiles,
        filteredFiles,
        exposureCounts,
        fileFilterText,
        setFileFilterText,
        selectedCamera,
        setSelectedCamera,
        opticOptions,
        selectedOptic,
        setSelectedOptic: setChosenOptic,
        selectedFile,
        setSelectedFile,
        handleRequestDeleteFiles,
        fileDeleteDialog,
        checkedFiles,
        setCheckedFiles,
        toggleFile,
        toggleAllFiles,
        stacks,
        currentStack,
        setChosenStackPath,
        totalExposure,
        frameStatuses: statuses,
        frameReport: frameReview.report,
        setAsideFiles,
        putBackFrame,
    };
};
