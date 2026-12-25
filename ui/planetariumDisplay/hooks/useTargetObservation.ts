/**
 * @module useTargetObservation
 * @fileoverview Gives the Planetarium its planning actions: "Plan this target", "Add to Tonight" and
 * "Send framing to the plan". All work on the waiting observation of the chosen target. When the target
 * has none, the backend plans it (`plan:create_observation`), and it also adds a missing catalog target
 * to the library. A refusal stays as visible text until the user dismisses it.
 */

import { useCallback, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { callBackend } from '../../common/services/backendApi';
import { BackendError } from '../../common/services/backendError';
import { useToast } from '../../common/hooks/useToast';
import { OBSERVATIONS_QUERY_KEY, TONIGHT_PACKAGE_QUERY_KEY } from '../../common/queries/observationQueryKeys';
import type { Framing, Observation, ObservationPackage } from '../../common/types/backendTypes';

/** The observation found or made for a target, and whether this call made it. */
interface EnsuredObservation {
  /** The observation. */
  observation: Observation;
  /** True when this call created it. */
  wasCreated: boolean;
}

/** Settings only the information card uses. */
interface TargetObservationOptions {
  /**
   * The target's id in the library. The backend looks targets up by id, so this is sent in
   * place of the shown name, which may be a common name such as "Hercules Globular Cluster".
   */
  libraryId?: string;
  /** Whether to read tonight's package, to tell if the target is in it. */
  watchesTonight?: boolean;
}

/**
 * Reduces a target name the way the library matches ids: spaces, underscores and capital
 * letters do not count.
 *
 * @param name The name or id.
 * @returns The comparison key.
 */
function libraryKey(name: string): string {
  return name.toLowerCase().replace(/[ _]/g, '');
}

/**
 * Tells whether a package already holds an observation of one of these names.
 *
 * @param tonight Tonight's package, or null or undefined when there is none or it is not read yet.
 * @param names The names and ids the target goes by.
 * @returns True when an observation's target matches one of them.
 */
function holdsTarget(tonight: ObservationPackage | null | undefined, names: string[]): boolean {
  const keys = new Set(names.map(libraryKey));
  return (tonight?.observations ?? []).some((observation) => keys.has(libraryKey(observation.target_id)));
}

/**
 * Reads tonight's package from the backend.
 *
 * @returns The package, or null when none was made yet.
 */
function readTonight() {
  return callBackend('plan:current_package', {}, { silent: true });
}

/**
 * Provides the planning actions for one target.
 *
 * @param targetName The chosen target's name, or null when none is chosen.
 * @param isLibraryTarget Whether the target is already in the library (only changes the toast words).
 * @param options The library id, and whether to watch tonight's package.
 * @returns The three actions, whether the target is in tonight, the working flag, and the refusal
 *   text with its dismiss function.
 */
export function useTargetObservation(
  targetName: string | null,
  isLibraryTarget: boolean,
  { libraryId, watchesTonight = false }: TargetObservationOptions = {},
) {
  const queryClient = useQueryClient();
  const toast = useToast();
  const [isWorking, setIsWorking] = useState(false);
  const [refusal, setRefusal] = useState<string | null>(null);
  // Set at once, so a second click cannot start before the screen shows the button as busy.
  const isAddingRef = useRef(false);
  const backendName = libraryId ?? targetName;
  const { data: tonight } = useQuery({
    queryKey: TONIGHT_PACKAGE_QUERY_KEY,
    queryFn: readTonight,
    enabled: watchesTonight && targetName !== null,
  });
  const targetNames = [targetName, libraryId].filter((name): name is string => Boolean(name));
  const isInTonight = holdsTarget(tonight, targetNames);

  /** Finds the target's waiting plan or suggestion, or plans it. Throws what the backend refuses with. */
  const ensureObservation = useCallback(async (target: string): Promise<EnsuredObservation> => {
    const waiting = await callBackend(
      'plan:list_observations', { target, status: ['planned', 'suggested'] }, { silent: true },
    );
    const existing = waiting.find((candidate) => candidate.status === 'planned') ?? waiting[0];
    if (existing) return { observation: existing, wasCreated: false };
    const created = await callBackend('plan:create_observation', { target }, { silent: true });
    void queryClient.invalidateQueries({ queryKey: OBSERVATIONS_QUERY_KEY });
    return { observation: created, wasCreated: true };
  }, [queryClient]);

  /** Plans the target, or says it is planned or suggested already. */
  const planTarget = useCallback(async (): Promise<void> => {
    if (targetName === null || backendName === null || isWorking) return;
    setIsWorking(true);
    setRefusal(null);
    try {
      const { observation, wasCreated } = await ensureObservation(backendName);
      if (!wasCreated) {
        toast.show(`${targetName} is ${observation.status} already`, 'info');
      } else if (isLibraryTarget) {
        toast.show(`Planned ${targetName}`, 'success');
      } else {
        toast.show(`${targetName} is now a library target and is planned`, 'success');
      }
    } catch (error) {
      setRefusal(`Could not plan ${targetName}: ${(error as Error).message}`);
    } finally {
      setIsWorking(false);
    }
  }, [targetName, backendName, isWorking, isLibraryTarget, ensureObservation, toast]);

  /**
   * Puts the target in tonight's package, planning it first when needed. A target that is in
   * the package is left alone: adding it again would plan it a second time.
   */
  const addToTonight = useCallback(async (): Promise<void> => {
    if (targetName === null || backendName === null || isWorking || isAddingRef.current) return;
    isAddingRef.current = true;
    setIsWorking(true);
    setRefusal(null);
    try {
      // Read again just before writing: another window may have added it.
      const current = await readTonight();
      if (holdsTarget(current, [targetName, backendName])) {
        queryClient.setQueryData(TONIGHT_PACKAGE_QUERY_KEY, current);
        return;
      }
      const { observation } = await ensureObservation(backendName);
      const saved = await callBackend('plan:add_to_tonight', { observation_id: observation.id }, { silent: true });
      queryClient.setQueryData(TONIGHT_PACKAGE_QUERY_KEY, saved);
      void queryClient.invalidateQueries({ queryKey: OBSERVATIONS_QUERY_KEY });
      const count = saved.observations?.length ?? 0;
      toast.show(`Added ${targetName} to tonight (${count} ${count === 1 ? 'target' : 'targets'})`, 'success');
    } catch (error) {
      setRefusal(`Could not add ${targetName} to tonight: ${(error as Error).message}`);
    } finally {
      isAddingRef.current = false;
      setIsWorking(false);
    }
  }, [targetName, backendName, isWorking, ensureObservation, queryClient, toast]);

  /** Writes the framing to the target's plan, planning the target first when needed. */
  const sendFraming = useCallback(async (framing: Framing): Promise<void> => {
    if (targetName === null || backendName === null || isWorking) return;
    setIsWorking(true);
    setRefusal(null);
    try {
      const { observation } = await ensureObservation(backendName);
      await callBackend(
        'plan:edit_observation',
        {
          observation_id: observation.id,
          framing: { ...framing },
          expected_revision: observation.revision,
        },
        { silent: true },
      );
      void queryClient.invalidateQueries({ queryKey: OBSERVATIONS_QUERY_KEY });
      toast.show(`Sent the framing to the plan of ${targetName}`, 'success');
    } catch (error) {
      if (error instanceof BackendError && error.code === 'conflict') {
        setRefusal(`The plan of ${targetName} changed in another window. Nothing was sent. Try again.`);
      } else {
        setRefusal(`The plan did not accept the framing: ${(error as Error).message}`);
      }
    } finally {
      setIsWorking(false);
    }
  }, [targetName, backendName, isWorking, ensureObservation, queryClient, toast]);

  const dismissRefusal = useCallback(() => setRefusal(null), []);

  return { isWorking, refusal, isInTonight, planTarget, addToTonight, sendFraming, dismissRefusal };
}
