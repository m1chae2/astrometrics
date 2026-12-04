/**
 * @file useTargetStackPath.ts
 * @description Finds the imaging stack of a target for the Image Viewer. The Astrometry switch names the
 * stars of this stack, and its processed picture is the one the viewer shows. The target record names
 * the stack (`stacking.stackedImage`); a target with no imaging stack gives null.
 */
import { useEffect, useState } from 'react';
import { fetchTargetObject } from '../../common/services/targetService';

/**
 * Reads the path of a target's imaging stack.
 *
 * @param targetId The target shown in the viewer, or an empty value for none.
 * @param reloadKey Changes when the library changed, so the record is read again.
 * @returns The stack's file path, or null while it is read and when the target has none.
 */
export function useTargetStackPath(targetId: string | null | undefined, reloadKey = 0): string | null {
  const [found, setFound] = useState<{ targetId: string; stackPath: string | null } | null>(null);

  useEffect(() => {
    if (!targetId) return undefined;
    let cancelled = false;
    void fetchTargetObject(targetId).then((record) => {
      if (cancelled) return;
      const stackPath = record?.stacking?.stackedImage;
      setFound({ targetId, stackPath: typeof stackPath === 'string' && stackPath !== '' ? stackPath : null });
    });
    return () => {
      cancelled = true;
    };
  }, [targetId, reloadKey]);

  // A path read for another target is never shown for this one.
  return found && found.targetId === targetId ? found.stackPath : null;
}
