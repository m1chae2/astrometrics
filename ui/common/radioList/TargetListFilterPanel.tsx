import React, { useState } from 'react';
import { SelectableList, SelectableItem } from '../components/SelectableList';
import type { TargetCameraSummary } from '../services/backendApi';
import {
    CAMERA_ALL,
    SORT_ALPHABETICAL,
    SORT_NEWEST,
    SortChoice,
} from '../hooks/targetListFiltering';
import { Tabs } from '../components/Tabs';
import '../styles/targetListFilterPanel.css';

export interface TargetListFilterPanelProps {
    /** Catalog choices, such as "All Targets" and "Messier Catalog". */
    catalogOptions: string[];
    selectedCatalog: string;
    onCatalogChange: (catalog: string) => void;
    /** Configured cameras with how many targets each imaged. */
    cameras: TargetCameraSummary[];
    selectedCamera: string;
    onCameraChange: (camera: string) => void;
    sort: SortChoice;
    onSortChange: (sort: SortChoice) => void;
    /**
     * How many targets each catalog choice lists (by choice name), shown at the right of its row.
     * Leave it out to show no counts.
     */
    catalogCounts?: Record<string, number>;
    /**
     * How many targets each camera choice lists (by choice name, with "All Cameras"), shown at the
     * right of its row. Left out, a camera row shows the number of targets that camera imaged.
     */
    cameraCounts?: Record<string, number>;
}

type FilterTab = 'catalog' | 'camera';

/**
 * Two-tab filter for the target list: pick a catalog ("By catalog"), then
 * optionally a camera ("By camera"). Both choices apply together. A toggle
 * sorts the list by name or by the most recently imaged.
 *
 * @param {TargetListFilterPanelProps} props - Options, selections and change handlers.
 * @return {React.ReactElement} The filter panel body.
 */
export const TargetListFilterPanel: React.FC<TargetListFilterPanelProps> = ({
    catalogOptions,
    selectedCatalog,
    onCatalogChange,
    cameras,
    selectedCamera,
    onCameraChange,
    sort,
    onSortChange,
    catalogCounts,
    cameraCounts,
}) => {
    const [activeTab, setActiveTab] = useState<FilterTab>('catalog');

    const catalogItems: SelectableItem[] = catalogOptions.map((option) => ({
        id: option,
        value: option,
        label: option,
        count: catalogCounts?.[option],
    }));
    const cameraItems: SelectableItem[] = [
        { id: CAMERA_ALL, value: CAMERA_ALL, label: CAMERA_ALL, count: cameraCounts?.[CAMERA_ALL] },
        ...cameras.map((camera) => ({
            id: camera.name,
            value: camera.name,
            label: camera.name,
            // The number of targets is at the right, so the row stays as short as a catalog row. A camera with
            // no images shows 0, which says the same as the old "No images yet" note.
            count: cameraCounts?.[camera.name] ?? camera.target_count,
        })),
    ];

    return (
        <div className="target-list-filter-panel">
            <div className="astronomy-display__mode-toggle">
                <Tabs
                    idPrefix="target-list-filter"
                    ariaLabel="Filter targets"
                    selectedId={activeTab}
                    onChange={(tabId) => setActiveTab(tabId as typeof activeTab)}
                    tabs={[
                        { id: 'catalog', label: 'By catalog' },
                        { id: 'camera', label: 'By camera' },
                    ]}
                />
            </div>

            <SelectableList
                className="target-list-filter-panel__options"
                items={activeTab === 'catalog' ? catalogItems : cameraItems}
                selectedId={activeTab === 'catalog' ? selectedCatalog : selectedCamera}
                pendingId={activeTab === 'catalog' ? selectedCatalog : selectedCamera}
                onSelect={activeTab === 'catalog' ? onCatalogChange : onCameraChange}
            />

            <div className="target-list-filter-panel__summary">
                <div className="astronomy-display__mode-toggle">
                    <Tabs
                        idPrefix="target-list-sort"
                        ariaLabel="Sort order"
                        size="compact"
                        selectedId={sort}
                        onChange={(tabId) => onSortChange(tabId as SortChoice)}
                        tabs={[SORT_ALPHABETICAL, SORT_NEWEST].map((choice) => ({ id: choice, label: choice }))}
                    />
                </div>
            </div>
        </div>
    );
};
