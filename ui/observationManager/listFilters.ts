/**
 * @file listFilters.ts
 * @description Narrows and orders the observation lists: by the words typed, by the target's kind,
 * by whether it has a variable or an emission star, and by the chosen order.
 */
import type { ObservableFields } from '../common/utils/observableText';
import type { ObjectVisibility, Observation } from '../common/types/backendTypes';
import { targetKey } from './observationModel';

/** The kinds a list can be narrowed to, in the order their chips stand. */
export const TARGET_KINDS = [
    { id: 'galaxy', label: 'Galaxies' },
    { id: 'nebula', label: 'Nebulae' },
    { id: 'cluster', label: 'Clusters' },
    { id: 'star', label: 'Stars' },
] as const;

export type TargetKind = typeof TARGET_KINDS[number]['id'];

export type ListOrder = 'suggested' | 'name' | 'longest' | 'shortest';

export const LIST_ORDERS: { id: ListOrder; label: string }[] = [
    { id: 'suggested', label: 'Suggested first' },
    { id: 'name', label: 'Name' },
    { id: 'longest', label: 'Longest up tonight' },
    { id: 'shortest', label: 'Least time needed' },
];

/** The orders of the Complete tab. Its default is the order the backend gives: the newest night first. */
export const PAST_LIST_ORDERS: typeof LIST_ORDERS = LIST_ORDERS.map(
    (order) => (order.id === 'suggested' ? { id: order.id, label: 'Newest first' } : order)
);

/** What the user chose. */
export interface ListFilters {
    search: string;
    kind: TargetKind | null;
    isVariableOnly: boolean;
    isEmissionOnly: boolean;
    order: ListOrder;
}

export const NO_FILTERS: ListFilters = {
    search: '', kind: null, isVariableOnly: false, isEmissionOnly: false, order: 'suggested',
};

/** An observation with what the backend says of its target; an older backend says neither. */
export type ListedObservation = Observation & { target_kinds?: string[]; is_variable?: boolean; has_emission_star?: boolean };

/** Where a target is tonight, as the visibility read says. */
export type TargetTimes = (ObjectVisibility & ObservableFields) | undefined;

/** The time still to take, or captured for a past night; endless when there is none to take. */
function neededSeconds(item: Observation): number {
    const seconds = item.remaining?.time_s ?? item.plan?.exposure_s ?? item.captured?.exposure_s;
    return seconds ? seconds : Number.POSITIVE_INFINITY;
}

/** How long the target can be observed tonight; -1 when that is not known. */
function upSeconds(times: TargetTimes): number {
    if (!times?.observable_kind) return -1;
    if (times.observable_kind === 'not_tonight' || !times.observable_from || !times.observable_until) return 0;
    return (Date.parse(times.observable_until) - Date.parse(times.observable_from)) / 1000;
}

/**
 * Gives the observations to list, in order.
 * @param items The tab's observations in today's order.
 * @param filters What the user chose.
 * @param timesOf Looks up where a target is tonight.
 * @param isPast True for the Complete tab, where the default order leaves the nights as they come.
 * @return The ones that match, ordered. Equal ones keep today's order.
 */
export function filterList(
    items: ListedObservation[], filters: ListFilters, timesOf: (targetId: string) => TargetTimes, isPast = false
): ListedObservation[] {
    const words = targetKey(filters.search);
    const matching = items.filter((item) => {
        if (words && ![item.target_id, timesOf(item.target_id)?.name ?? ''].some((name) => targetKey(name).includes(words))) return false;
        if (filters.kind && !item.target_kinds?.includes(filters.kind)) return false;
        if (filters.isVariableOnly && !item.is_variable) return false;
        return !filters.isEmissionOnly || !!item.has_emission_star;
    });
    const compare: Record<ListOrder, (first: ListedObservation, second: ListedObservation) => number> = {
        // The same rule as the Suggested label: the app made it, whatever its status now. A past night
        // keeps its place by date, whoever planned it.
        suggested: (first, second) => (isPast ? 0 : Number(!!second.suggestion) - Number(!!first.suggestion)),
        name: (first, second) => first.target_id.localeCompare(second.target_id, 'en', { numeric: true }),
        longest: (first, second) => upSeconds(timesOf(second.target_id)) - upSeconds(timesOf(first.target_id)),
        shortest: (first, second) => neededSeconds(first) - neededSeconds(second) || 0,
    };
    return [...matching].sort(compare[filters.order]);
}
