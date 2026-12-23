/**
 * @module useTargetObservation
 * @fileoverview Gives the Planetarium its two planning actions: "Plan this target" and "Send framing to
 * the plan". Both work on the waiting observation of the chosen target. When the target has none, the
 * backend plans it (`plan:create_observation`), and it also adds a missing catalog target to the
 * library. A refusal stays as visible text until the user dismisses it.
 */

import { useCallback, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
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

/**
 * Provides the planning actions for one target.
 *
 * @param targetName The chosen target's name, or null when none is chosen.
 * @param isLibraryTarget Whether the target is already in the library (only changes the toast words).
 * @returns The two actions, the working flag, and the refusal text with its dismiss function.
 */
export function useTargetObservation(targetName: string | null, isLibraryTarget: boolean) {
  const queryClient = useQueryClient();
  const toast = useToast();
  const [isWorking, setIsWorking] = useState(false);
  const [refusal, setRefusal] = useState<string | null>(null);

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
    if (targetName === null || isWorking) return;
    setIsWorking(true);
    setRefusal(null);
    try {
      const { observation, wasCreated } = await ensureObservation(targetName);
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
  }, [targetName, isWorking, isLibraryTarget, ensureObservation, toast]);

  /** Writes the framing to the target's plan, planning the target first when needed. */
  const sendFraming = useCallback(async (framing: Framing): Promise<void> => {
    if (targetName === null || isWorking) return;
    setIsWorking(true);
    setRefusal(null);
    try {
      const { observation } = await ensureObservation(targetName);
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
  }, [targetName, isWorking, ensureObservation, queryClient, toast]);

  const dismissRefusal = useCallback(() => setRefusal(null), []);

  return { isWorking, refusal, planTarget, sendFraming, dismissRefusal };
}
