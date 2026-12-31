import React, { useEffect, useState, useRef } from 'react';
import { fetchTargetObject, sendTargetToPhone, fetchTargetFrameHeader, fetchTargetFiles } from '../../common/services/targetService';
import { fetchStackSummary } from '../../common/services/imaging/stackReviewService';
import { reportError } from '../../common/utils/reportError';
import { newestStack } from '../../common/hooks/targetListFiltering';
import { getTargetsUpdatedVersion } from '../../common/utils/targetsUpdatedVersion';
import { FrameFilterGroup, TargetDetails } from './targetDetails/TargetDetails';
import { SectionPanel } from '../../common/components/SectionPanel';
import { CollapsibleColumn } from '../../common/components/CollapsibleColumn';
import { ListActions } from '../../common/components/ListActions';
import type { KindLink, StackTransfer } from '../../common/types/backendTypes';
import '../../common/styles/panels.css';
import { Button } from '../../common/components/Button';

/**
 * Props for the TargetDetailsManager component.
 */
export interface TargetDetailsManagerProps {
  /** The ID of the currently selected target. */
  selectedTarget?: string;
  /** Primary catalog identifier (e.g., M31, NGC 1234). */
  catalogId?: string;
  /** Conversational name for the target (e.g., Andromeda Galaxy). */
  commonName?: string;
  /** Callback fired when the catalog ID is edited. */
  onCatalogIdChange?: (value: string) => void;
  /** Callback fired when the common name is edited. */
  onCommonNameChange?: (value: string) => void;
  /** Callback to trigger persisting the target to disk. */
  onSaveTarget?: () => void;
  /** Callback to trigger deleting the target from the library. */
  onDeleteTarget?: () => void;
  /** FITS path of the picture the Image Viewer shows; Send to Phone sends the JPEG beside it. The target's newest picture when omitted. */
  picturePath?: string | null;
  /** The stack behind the shown picture, whose exposure and frames are listed. The newest stack when omitted. */
  stackPath?: string | null;
  /** True when the whole right column is folded to a thin strip. */
  collapsed?: boolean;
  /** Called with the new fold state when the Information title or the strip is clicked. */
  onCollapsedChange?: (collapsed: boolean) => void;
}

/** A frame as far as the list of frames needs it. */
interface ListedFrame {
  filter?: string | { name?: string } | null;
  exposure_s?: number | string | null;
}

/**
 * Gives the name a filter is listed under. Pictures with no filter are "Light".
 *
 * @param filter The filter of a frame or a stack.
 * @returns The name.
 */
const filterLabel = (filter: ListedFrame['filter']): string => {
  const name = typeof filter === 'object' ? filter?.name : filter;
  return !name || name.toUpperCase() === 'NONE' ? 'Light' : name;
};

/**
 * Counts frames by filter and exposure time.
 *
 * @param frames The frames, each with its own count.
 * @returns One group per filter, the longest exposures first.
 */
const groupFrames = (frames: (ListedFrame & { count?: number })[]): FrameFilterGroup[] => {
  const counts: Record<string, Record<number, number>> = {};
  for (const frame of frames) {
    const exposure = Number(frame.exposure_s);
    if (!(exposure > 0)) continue;
    const byExposure = (counts[filterLabel(frame.filter)] ??= {});
    const rounded = Math.round(exposure);
    byExposure[rounded] = (byExposure[rounded] ?? 0) + (frame.count ?? 1);
  }
  return Object.entries(counts).map(([filterName, byExposure]) => ({
    filterName,
    exposures: Object.entries(byExposure)
      .sort(([first], [second]) => Number(second) - Number(first))
      .map(([duration, count]) => ({ duration: Number(duration), count })),
  }));
};

/**
 * Lists the frames that are in a stack. The stack's summary names each exposure time and its
 * count. When the summary does not add up to the stack's own frame count (an old stack, or a job
 * that made several), only that count is given.
 *
 * @param targetId The target.
 * @param stack The stack.
 * @returns The groups, empty when the stack's frames are not known.
 */
const stackFrameGroups = async (targetId: string | undefined, stack: StackTransfer): Promise<FrameFilterGroup[]> => {
  const total = stack.frames_stacked;
  if (total == null) return [];
  const summary = targetId && stack.created_at && stack.stacked_image
    ? await fetchStackSummary(targetId, stack.stacked_image).catch(() => null)
    : null;
  const used = (summary?.exposure_groups ?? []).filter((group) => !group.left_out_reason);
  if (used.reduce((sum, group) => sum + Number(group.frames_stacked), 0) === total && total > 0) {
    return groupFrames(used.map((group) => (
      { filter: stack.filter, exposure_s: group.exposure_s, count: Number(group.frames_stacked) }
    )));
  }
  return [{ filterName: filterLabel(stack.filter), exposures: [], frameCount: total }];
};

/**
 * Lists the pictures the library holds of a target that has no stack.
 *
 * @param targetId The target.
 * @param target The target's record.
 * @returns The groups.
 */
const libraryFrameGroups = async (
  targetId: string | undefined, target: { frames?: ListedFrame[] },
): Promise<FrameFilterGroup[]> => {
  const own = groupFrames(Array.isArray(target.frames) ? target.frames : []);
  if (own.length > 0 || !targetId) return own;
  try {
    const answer = await fetchTargetFiles(targetId);
    return groupFrames(Array.isArray(answer?.files) ? answer.files as ListedFrame[] : []);
  } catch {
    return [];
  }
};

/**
 * Manager component for target details.
 * Orchestrates fetching target data, parsing FITS headers for exposure times,
 * listing the frames of the shown stack by filter, and sending the target's picture to a phone.
 *
 * @param props - TargetDetailsManagerProps controlling the currently viewed target and edit handlers.
 */
export const TargetDetailsManager: React.FC<TargetDetailsManagerProps> = ({
  selectedTarget,
  catalogId,
  commonName,
  onCatalogIdChange,
  onCommonNameChange,
  onSaveTarget,
  onDeleteTarget,
  picturePath = null,
  stackPath = null,
  collapsed = false,
  onCollapsedChange,
}) => {
  const [camera, setCamera] = useState<string>('');
  const [telescope, setTelescope] = useState<string>('');
  const [kind, setKind] = useState<string | null>(null);
  const [kindLink, setKindLink] = useState<KindLink | null>(null);
  const [expTime, setExpTime] = useState<string>('');
  const [filterGroups, setFilterGroups] = useState<FrameFilterGroup[]>([]);
  const [ra, setRa] = useState<string>('');
  const [dec, setDec] = useState<string>('');

  const cacheRef = useRef<Map<string, unknown>>(new Map());
  // Counts the readings, so that a slow answer about an earlier choice is dropped.
  const readingRef = useRef(0);
  const cacheVersionRef = useRef<number>(getTargetsUpdatedVersion());

  const updateTargetState = React.useCallback(async (obj: any) => {
    const reading = ++readingRef.current;
    const isOutdated = (): boolean => reading !== readingRef.current;
    // The equipment, exposure and frames are those of the stack on screen, else of the newest one.
    const stacks: StackTransfer[] = obj.stacks ?? [];
    const stack = stacks.find((candidate) => stackPath && candidate.stacked_image === stackPath)
      ?? newestStack<StackTransfer>(stacks);
    setCamera(stack?.camera ?? '');
    setTelescope(stack?.telescope ?? '');
    setKind(obj.kind ?? null);
    setKindLink(obj.kind_link ?? null);
    setRa(obj.ra ?? '');
    setDec(obj.dec ?? '');

    const idVal = (obj.id ?? obj.ID ?? obj.name ?? selectedTarget ?? '') as string;
    const commonVal = (obj.common_name ?? obj.common ?? '') as string;

    onCatalogIdChange?.(idVal);
    onCommonNameChange?.(commonVal);

    // With a stack, the frames are the ones in it. Without one, they are every picture in the library.
    const groups = stack
      ? await stackFrameGroups(selectedTarget, stack)
      : await libraryFrameGroups(selectedTarget, obj);
    if (isOutdated()) return;
    setFilterGroups(groups);

    const processedPath = stack?.stacked_image;

    let exptimeSec: number | null = null;
    const isFits = typeof processedPath === 'string' && (processedPath.toLowerCase().endsWith('.fits') || processedPath.toLowerCase().endsWith('.fit'));

    if (processedPath && isFits && selectedTarget) {
      try {
        const entries = await fetchTargetFrameHeader(selectedTarget, processedPath, { silent: true });
        if (entries) {
          const exptimeEntry = entries.find(e => e.key.toUpperCase() === 'EXPTIME');
          if (exptimeEntry && exptimeEntry.value != null) {
            const parsed = parseFloat(String(exptimeEntry.value));
            if (!isNaN(parsed) && parsed > 0) {
              exptimeSec = parsed;
            }
          }
        }
      } catch {
        // Header fetch failed
      }
    }

    if (isOutdated()) return;
    if (exptimeSec === null || exptimeSec === 0) {
      const exp = obj.exposure_s ?? obj.total_exposure ?? 0;
      exptimeSec = typeof exp === 'number' ? exp : parseFloat(String(exp)) || 0;
    }

    if (exptimeSec >= 3600) {
      setExpTime(`${(exptimeSec / 3600).toFixed(1)}h`);
    } else if (exptimeSec >= 60) {
      setExpTime(`${(exptimeSec / 60).toFixed(0)}m`);
    } else {
      setExpTime(`${exptimeSec}s`);
    }

    try {
      cacheRef.current.set(selectedTarget || '', obj);
    } catch {
      // Ignore cache.
    }
  }, [selectedTarget, stackPath]);

  useEffect(() => {
    // Clear the cache when targets were updated elsewhere in the app. This is
    // checked here (not with a listener) so it also works when this display
    // was paused while the update happened.
    const currentVersion = getTargetsUpdatedVersion();
    if (cacheVersionRef.current !== currentVersion) {
      cacheVersionRef.current = currentVersion;
      try {
        cacheRef.current.clear();
      } catch {
        // Ignore cache clear failures.
      }
    }

    let cancelled = false;
    if (!selectedTarget) {
      setCamera('');
      setTelescope('');
      setKind(null);
      setKindLink(null);
      setExpTime('');
      setRa('');
      setDec('');
      onCatalogIdChange?.('');
      onCommonNameChange?.('');
      return;
    }

    const cached = cacheRef.current.get(selectedTarget);
    if (cached) {
      const cachedObject = cached as any;
      updateTargetState(cachedObject);
    } else {
      fetchTargetObject(selectedTarget)
        .then((obj) => {
          if (cancelled || !obj) return;
          updateTargetState(obj);
        })
        .catch((err) => {
          reportError(err, 'TargetDetailsManager');
        });
    }

    return () => {
      cancelled = true;
    };
  }, [selectedTarget, updateTargetState]);

  /** Sends the JPEG of the picture on screen to the connected phone. */
  const handleSendToPhone = async (): Promise<void> => {
    if (!selectedTarget) return;
    try {
      await sendTargetToPhone(selectedTarget, picturePath);
    } catch (err) {
      // The backend call has already shown the error toast.
      reportError(err, 'TargetDetailsManager');
    }
  };

  // Folded: the whole right column, Target Controls too, is just a strip on the right edge.
  if (collapsed && onCollapsedChange) {
    return (
      <CollapsibleColumn
        collapsed
        side="right"
        onCollapsedChange={onCollapsedChange}
        stripTitle="Information"
      >
        {null}
      </CollapsibleColumn>
    );
  }

  return (
    <div className="target-details-manager panel-group">
      <SectionPanel
        title="Information"
        className="flex-fill target-details-manager__panel"
        onTitleClick={onCollapsedChange ? () => onCollapsedChange(true) : undefined}
      >
        <TargetDetails
          catalogId={catalogId}
          commonName={commonName}
          kind={kind}
          kindLink={kindLink}
          camera={camera}
          telescope={telescope}
          expTime={expTime}
          filterGroups={filterGroups}
          ra={ra}
          dec={dec}
          onCatalogIdChange={onCatalogIdChange}
          onCommonNameChange={onCommonNameChange}
        />
      </SectionPanel>

      <SectionPanel title="Target Controls" className="flex-auto">
        <ListActions>
          <Button onClick={handleSendToPhone} disabled={!selectedTarget}>Send to Phone</Button>
          <Button onClick={onSaveTarget}>Save Target</Button>
          <Button onClick={onDeleteTarget}>Delete Target</Button>
        </ListActions>
      </SectionPanel>

    </div>
  );
};
