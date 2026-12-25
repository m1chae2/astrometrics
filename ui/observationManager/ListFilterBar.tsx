/**
 * @file ListFilterBar.tsx
 * @description The controls above the observation lists: a search box, "Tonight" and the order on one
 * line, and under them the chips for a kind of target and for variable stars.
 */
import React from 'react';
import { Badge } from '../common/components/Badge';
import { Checkbox } from '../common/components/Checkbox';
import { PopoverSelect } from '../common/components/PopoverSelect';
import { TextInput } from '../common/components/TextInput';
import { ToolbarDivider } from '../common/components/Toolbar';
import { LIST_ORDERS, ListFilters, ListOrder, TARGET_KINDS, TargetKind } from './listFilters';

interface Props {
    filters: ListFilters;
    onChange: (filters: ListFilters) => void;
    /** Whether "Tonight" makes sense for the tab shown. */
    showsTonight: boolean;
    /** The kinds some target has; a kind with none gets no chip. */
    kinds: TargetKind[];
    /** Whether some target is variable. */
    hasVariable: boolean;
}

/**
 * Shows the controls.
 * @param props See {@link Props}.
 * @return The two lines.
 */
export const ListFilterBar: React.FC<Props> = ({ filters, onChange, showsTonight, kinds, hasVariable }) => (
    <div className="list-filters">
        <div className="list-filters__line">
            <TextInput
                type="search"
                size="small"
                className="list-filters__search"
                aria-label="Search targets"
                placeholder="Search"
                value={filters.search}
                onChange={(event) => onChange({ ...filters, search: event.target.value })}
            />
            <span className="list-filters__end">
                {showsTonight && (
                    <Checkbox
                        size="compact"
                        label="Tonight"
                        checked={filters.isTonightOnly}
                        onChange={(event) => onChange({ ...filters, isTonightOnly: event.target.checked })}
                    />
                )}
                <PopoverSelect
                    size="compact"
                    label="Sort"
                    options={LIST_ORDERS}
                    selectedId={filters.order}
                    onSelect={(id) => onChange({ ...filters, order: (id ?? 'suggested') as ListOrder })}
                />
            </span>
        </div>
        {(kinds.length > 0 || hasVariable) && (
            <div className="list-filters__chips" role="group" aria-label="Kind of target">
                {TARGET_KINDS.filter((kind) => kinds.includes(kind.id)).map((kind) => (
                    <Badge
                        key={kind.id}
                        appearance="plain"
                        pressed={filters.kind === kind.id}
                        onClick={() => onChange({ ...filters, kind: filters.kind === kind.id ? null : kind.id })}
                    >
                        {kind.label}
                    </Badge>
                ))}
                {kinds.length > 0 && hasVariable && <ToolbarDivider />}
                {hasVariable && (
                    <Badge
                        appearance="plain"
                        pressed={filters.isVariableOnly}
                        onClick={() => onChange({ ...filters, isVariableOnly: !filters.isVariableOnly })}
                    >
                        Variable
                    </Badge>
                )}
            </div>
        )}
    </div>
);
