/**
 * @file AlignmentGuidingTabs.tsx
 * @description One panel with two tabs, "Alignment" (the alignment attempt
 * table) and "Guiding target" (the bullseye plot of guiding errors). The two
 * used to be separate panels; sharing one panel frees a slot in the middle
 * row. The tabs follow the WAI-ARIA tab pattern.
 * The panel opens on Guiding target while the telescope guides and on Alignment otherwise, until the user picks
 * a tab. A short pause in guiding, such as a dither or a restart, does not change the tab.
 * While the view shows a past night, the Alignment tab lists only that night's attempts
 * (or says there were none), and the Guiding target tab explains that it plots live guiding.
 */

import React, { useEffect, useState } from 'react';
import { useAstrometrics } from '../../common/context/AstrometricsContext';
import { useIsDisplayActive } from '../../common/context/DisplayActiveContext';
import { SectionPanel } from '../../common/components/SectionPanel';
import { TabPanel, Tabs, type TabDefinition } from '../../common/components/Tabs';
import type { AlignmentAttempt, GuidingSample } from '../../common/types/backendTypes';
import { AlignmentStatus } from './AlignmentStatus';
import { GuidingTargetPlot } from './GuidingStatusPanel';
import { EmptyState } from '../../common/components/EmptyState';
import { useObservatoryNight } from '../ObservatoryNightContext';
import { useNightAlignmentAttempts } from '../hooks/useNightAlignmentAttempts';

import { Skeleton } from '../../common/components/Skeleton';
import { isGuidingState } from '../../common/utils/guidingState';
/** The two tabs of the panel. */
const TABS: TabDefinition[] = [
    { id: 'alignment', label: 'Alignment' },
    { id: 'guiding-target', label: 'Guiding target' },
];

/** How long guiding must have stopped before the panel goes back to Alignment, in milliseconds. */
export const GUIDING_PAUSE_HOLD_MS = 180_000;

/**
 * Says whether the telescope guides, staying true through short pauses.
 * @param guidingNow True while the backend reports a guiding error.
 * @return True while guiding, and for a while after it stops.
 */
function useSteadyGuiding(guidingNow: boolean): boolean {
    const [steady, setSteady] = useState(guidingNow);
    useEffect(() => {
        if (guidingNow) {
            setSteady(true);
            return undefined;
        }
        const timer = window.setTimeout(() => setSteady(false), GUIDING_PAUSE_HOLD_MS);
        return () => window.clearTimeout(timer);
    }, [guidingNow]);
    return guidingNow || steady;
}

/** Prefix that keeps the tab element ids unique on the page. */
const ID_PREFIX = 'alignment-guiding';

export interface AlignmentGuidingTabsProps {
    /** The alignment attempts the table lists. */
    alignmentAttempts: AlignmentAttempt[];
    /** The guiding samples the bullseye plots. */
    guidingHistory: GuidingSample[];
}

/**
 * The Alignment Status and Guiding Target panel.
 * @param props See {@link AlignmentGuidingTabsProps}.
 * @return The tabbed panel.
 */
export const AlignmentGuidingTabs: React.FC<AlignmentGuidingTabsProps> = ({ alignmentAttempts, guidingHistory }) => {
    const [pickedTab, setPickedTab] = useState<string | null>(null);
    const { isLive, nightId, nightDate } = useObservatoryNight();
    const { telescope, session } = useAstrometrics();
    const isDisplayActive = useIsDisplayActive();
    const isGuiding = useSteadyGuiding(isGuidingState(telescope?.guiding_state));
    // Opening the panel again forgets the pick.
    useEffect(() => {
        if (!isDisplayActive) setPickedTab(null);
    }, [isDisplayActive]);
    const selectedTab = pickedTab ?? (isLive && isGuiding ? 'guiding-target' : 'alignment');
    const nightAlignment = useNightAlignmentAttempts(nightId);
    let alignmentTab: React.ReactNode;
    if (isLive) {
        alignmentTab = <AlignmentStatus alignmentAttempts={alignmentAttempts} alignedTargets={session?.aligned_targets} />;
    } else if (nightAlignment.isLoading) {
        alignmentTab = <Skeleton variant="rows" columns={4} count={4} label="Loading alignment for this night" />;
    } else if (nightAlignment.isError) {
        alignmentTab = <EmptyState variant="error" message="Could not load the alignment for this night." />;
    } else {
        alignmentTab = (
            <AlignmentStatus
                alignmentAttempts={nightAlignment.attempts}
                emptyMessage={`No alignment was recorded on the night of ${nightDate}.`}
            />
        );
    }
    return (
        <SectionPanel title="Alignment and Guiding" className="observatory-guiding-tabbed">
            <Tabs tabs={TABS} selectedId={selectedTab} onChange={setPickedTab} ariaLabel="Alignment and guiding views" idPrefix={ID_PREFIX} />
            <div className="observatory-guiding-tabbed__body">
                <TabPanel idPrefix={ID_PREFIX} tabId="alignment" selected={selectedTab === 'alignment'}>
                    {alignmentTab}
                </TabPanel>
                <TabPanel idPrefix={ID_PREFIX} tabId="guiding-target" selected={selectedTab === 'guiding-target'}>
                    {isLive
                        ? <GuidingTargetPlot history={guidingHistory} limitArcsec={telescope?.guiding_limit_arcsec} />
                        : <EmptyState message="This plot shows live guiding only. The Guiding Trends panel summarizes this night's guiding." />}
                </TabPanel>
            </div>
        </SectionPanel>
    );
};
