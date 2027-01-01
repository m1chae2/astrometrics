/**
 * @file ListFilterBar.tsx
 * @description The controls above the observation lists: one line with a search box, the chips for a kind of target, variable stars and
 * emission stars, and the order.
 */
import React from 'react';
import { Badge } from '../common/components/Badge';
import { PopoverSelect } from '../common/components/PopoverSelect';
import { TextInput } from '../common/components/TextInput';
import { ToolbarDivider } from '../common/components/Toolbar';
import { LIST_ORDERS, ListFilters, ListOrder, PAST_LIST_ORDERS, TARGET_KINDS, TargetKind } from './listFilters';

interface Props {
    filters: ListFilters;
    onChange: (filters: ListFilters) => void;
    /** The chips to draw: those of the fields the backend sends. */
    shown: { kinds: boolean; variable: boolean; emission: boolean };
    /** Chips that no target of either tab matches; drawn greyed, so the line never changes. */
    empty: ReadonlySet<TargetKind | 'variable' | 'emission'>;
    /** True on the Complete tab, whose default order is by date. */
    isPast?: boolean;
}

/**
 * Shows the controls.
 * @param props See {@link Props}.
 * @return The line.
 */
export const ListFilterBar: React.FC<Props> = ({ filters, onChange, shown, empty, isPast = false }) => {
    /** One chip; greyed when nothing matches it, unless it is on and must be turned off again. */
    const chip = (id: TargetKind | 'variable' | 'emission', label: string, isOn: boolean, toggle: () => void) => (
        <Badge
            key={id}
            appearance="plain"
            pressed={isOn}
            disabled={!isOn && empty.has(id)}
            onClick={toggle}
        >
            {label}
        </Badge>
    );
    return (
        <div className="list-filters">
            <TextInput
                type="search"
                size="small"
                className="list-filters__search"
                aria-label="Search targets"
                placeholder="Search"
                value={filters.search}
                onChange={(event) => onChange({ ...filters, search: event.target.value })}
            />
            {(shown.kinds || shown.variable || shown.emission) && (
                <div className="list-filters__chips" role="group" aria-label="Kind of target">
                    {shown.kinds && TARGET_KINDS.map((kind) => chip(
                        kind.id, kind.label, filters.kind === kind.id,
                        () => onChange({ ...filters, kind: filters.kind === kind.id ? null : kind.id })
                    ))}
                    {shown.kinds && (shown.variable || shown.emission) && <ToolbarDivider />}
                    {shown.variable && chip(
                        'variable', 'Variable stars', filters.isVariableOnly,
                        () => onChange({ ...filters, isVariableOnly: !filters.isVariableOnly })
                    )}
                    {shown.emission && chip(
                        'emission', 'Emission stars', filters.isEmissionOnly,
                        () => onChange({ ...filters, isEmissionOnly: !filters.isEmissionOnly })
                    )}
                </div>
            )}
            <span className="list-filters__order">
                <PopoverSelect
                    size="compact"
                    label="Sort"
                    options={isPast ? PAST_LIST_ORDERS : LIST_ORDERS}
                    selectedId={filters.order}
                    onSelect={(id) => onChange({ ...filters, order: (id ?? 'suggested') as ListOrder })}
                />
            </span>
        </div>
    );
};
