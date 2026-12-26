/**
 * @module useTargetObservation
 * @fileoverview Gives the Planetarium its planning actions: "Add Observation" and "Send framing to the
 * plan". Neither says for which night. Both work on the open observation of the chosen target. When the target
 * has none, the backend plans it (`plan:create_observation`), and it also adds a missing catalog target
 * to the library. A refusal stays as visible text until the user dismisses it.
 */

import { useCallback, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { callBackend } from '../../common/services/backendApi';
import { BackendError } from '../../common/services/backendError';
import { useToast } from '../../common/hooks/useToast';
import { OBSERVATIONS_QUERY_KEY } from '../../common/queries/observationQueryKeys';
import type { Framing, Observation } from '../../common/types/backendTypes';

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
  /** Whether to read the target's open observation, to tell if it is planned already. */
  watchesList?: boolean;
}

/** The states of an observation that is still in the Observations list or being taken. */
const OPEN_STATES: Observation['status'][] = ['planned', 'suggested', 'running'];

/**
 * Reads the open observations of a target.
 *
 * @param target The target's name or library id.
 * @returns Its planned, suggested and running observations.
 */
function readOpen(target: string) {
  return callBackend('plan:list_observations', { target, status: OPEN_STATES }, { silent: true });
}

/**
 * Provides the planning actions for one target.
 *
 * @param targetName The chosen target's name, or null when none is chosen.
 * @param isLibraryTarget Whether the target is already in the library (only changes the toast words).
 * @param options The library id, and whether to watch for an open observation.
 * @returns The two actions, whether an observation of the target is planned, the working flag, and the refusal text with
 *   its dismiss function.
 */
export function useTargetObservation(
  targetName: string | null,
  isLibraryTarget: boolean,
  { libraryId, watchesList = false }: TargetObservationOptions = {},
) {
  const queryClient = useQueryClient();
  const toast = useToast();
  const [isWorking, setIsWorking] = useState(false);
  const [refusal, setRefusal] = useState<string | null>(null);
  // Set at once, so a second click cannot start before the screen shows the button as busy.
  const isAddingRef = useRef(false);
  const backendName = libraryId ?? targetName;
  const { data: open } = useQuery({
    // Under the observations key, so every change to an observation reads it again.
    queryKey: [...OBSERVATIONS_QUERY_KEY, 'open-of', backendName],
    queryFn: () => readOpen(backendName as string),
    enabled: watchesList && backendName !== null,
  });
  // A suggestion is the app's idea, not the user's plan.
  const isPlanned = (open ?? []).some((observation) => observation.status !== 'suggested');

  /** Finds the target's open observation, or plans it. Throws what the backend refuses with. */
  const ensureObservation = useCallback(async (target: string): Promise<EnsuredObservation> => {
    // Read again just before writing: another window may have added it.
    const waiting = await readOpen(target);
    const existing = waiting.find((candidate) => candidate.status === 'planned') ?? waiting[0];
    if (existing) return { observation: existing, wasCreated: false };
    const created = await callBackend('plan:create_observation', { target }, { silent: true });
    void queryClient.invalidateQueries({ queryKey: OBSERVATIONS_QUERY_KEY });
    return { observation: created, wasCreated: true };
  }, [queryClient]);

  /** Plans the target. A suggested observation becomes the planned one; a planned one is left alone. */
  const addObservation = useCallback(async (): Promise<void> => {
    if (targetName === null || backendName === null || isWorking || isAddingRef.current) return;
    isAddingRef.current = true;
    setIsWorking(true);
    setRefusal(null);
    try {
      const { observation, wasCreated } = await ensureObservation(backendName);
      if (observation.status === 'suggested') {
        await callBackend(
          'plan:edit_observation',
          { observation_id: observation.id, status: 'planned', expected_revision: observation.revision },
          { silent: true },
        );
        void queryClient.invalidateQueries({ queryKey: OBSERVATIONS_QUERY_KEY });
        toast.show(`Added ${targetName}`, 'success');
      } else if (!wasCreated) {
        void queryClient.invalidateQueries({ queryKey: OBSERVATIONS_QUERY_KEY });
      } else if (isLibraryTarget) {
        toast.show(`Added ${targetName}`, 'success');
      } else {
        toast.show(`${targetName} is now a library target and is added`, 'success');
      }
    } catch (error) {
      setRefusal(`Could not add ${targetName}: ${(error as Error).message}`);
    } finally {
      isAddingRef.current = false;
      setIsWorking(false);
    }
  }, [targetName, backendName, isWorking, isLibraryTarget, ensureObservation, queryClient, toast]);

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

  return { isWorking, refusal, isPlanned, addObservation, sendFraming, dismissRefusal };
}
