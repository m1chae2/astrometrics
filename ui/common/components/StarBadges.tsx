/**
 * @fileoverview StarBadges: the chips that say what type of star it is (catalog type, type matched from the
 * star's own spectrum), whether a catalog lists it as variable, and which repeating brightness pattern was found. The Astronomy Manager's star card and
 * the FITS viewer's star inspector both show them, so the two screens read the same.
 */

import React from 'react';
import { Badge } from './Badge';
import type { BadgeTone } from './Badge';
import { describePatternBadges, describeStarTypeBadges, describeVariableBadges } from '../utils/starDisplayFormat';
import type { StarBadge } from '../utils/starDisplayFormat';
import type { Spectrum } from '../types/backendTypes';

/** The badge color for each kind of star chip. */
const TONE_FOR_KIND: Record<StarBadge['tone'], BadgeTone> = {
    catalog: 'info',
    measured: 'ok',
    caution: 'warning',
    neutral: 'neutral',
    pattern: 'warning',
};

export interface StarBadgesProps {
    /** The star's record from `astronomy:get`, or null when it is not known. */
    star: Pick<Spectrum, 'spectral_type' | 'spectroscopy' | 'photometry' | 'vsx_variability_type' | 'gaia_variable_flag'>
        | null | undefined;
    /** Leaves out the "Type: unknown" chip, where a missing type needs no words. */
    hideUnknownType?: boolean;
}

/**
 * Shows the type chips and the pattern chips of one star.
 *
 * @param props See {@link StarBadgesProps}.
 * @return The chips, or nothing when no star is given.
 */
export const StarBadges: React.FC<StarBadgesProps> = ({ star, hideUnknownType = false }) => {
    if (!star) return null;
    const chips = [
        ...describeStarTypeBadges(star.spectral_type, star.spectroscopy)
            .filter((chip) => !(hideUnknownType && chip.tone === 'neutral')),
        ...describeVariableBadges(star),
        ...describePatternBadges(star.photometry),
    ];
    return (
        <>
            {chips.map((chip) => (
                <Badge key={chip.text} tone={TONE_FOR_KIND[chip.tone]}>{chip.text}</Badge>
            ))}
        </>
    );
};
