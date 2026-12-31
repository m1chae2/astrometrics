/**
 * @file TargetDetails.tsx
 * @description The body of the Image Viewer's Information panel: lists of labels and values for the
 * target, its equipment and the frames by filter.
 */
import React from 'react';
import { DetailList, DetailRow } from '../../../common/components/DetailList';
import { TextInput } from '../../../common/components/TextInput';
import { formatExposureSeconds } from '../../../common/utils/totalTime';

export interface FrameFilterGroup {
  filterName: string;
  exposures: { duration: number; count: number }[];
  /** How many frames there are, when their exposure times are not known. */
  frameCount?: number;
}

export interface TargetDetailsProps {
  catalogId?: string;
  commonName?: string;
  /** What the object is, in plain words. Nothing is shown when it is not known. */
  kind?: string | null;
  camera?: string;
  telescope?: string;
  expTime?: string;
  filterGroups?: FrameFilterGroup[];
  ra?: string;
  dec?: string;
  onCatalogIdChange?: (value: string) => void;
  onCommonNameChange?: (value: string) => void;
}

/** Pulls the numbers out of a sexagesimal string such as "10h 6m 41s", "10:6:41" or "10 6 41". */
function sexagesimalParts(str: string): string[] {
  return str.match(/-?\d+(?:\.\d+)?/g) ?? [];
}

/**
 * Formats a right ascension (RA) as hours, minutes and seconds ("10h 6m 41s").
 *
 * RA is measured in hours, so it never gets degree symbols. A value that
 * already uses "h" is returned unchanged. A lone number has no known unit
 * (hours or degrees), so it is also returned unchanged.
 */
export function formatRaString(val: string | number | null | undefined): string {
  if (val == null || val === '') return '—';
  const str = String(val).trim();
  if (!str) return '—';

  if (/h/i.test(str)) return str;

  const parts = sexagesimalParts(str);
  if (parts.length >= 3) {
    return `${parts[0]}h ${parts[1]}m ${Math.round(parseFloat(parts[2]))}s`;
  }
  if (parts.length === 2) {
    return `${parts[0]}h ${parts[1]}m 0s`;
  }
  return str;
}

/**
 * Formats a declination as degrees, arcminutes and arcseconds ("-5° 3′ 2″")
 * if it is not already written that way.
 */
export function formatDecString(val: string | number | null | undefined): string {
  if (val == null || val === '') return '—';
  const str = String(val).trim();
  if (!str) return '—';

  // If already contains symbols
  if (str.includes('°')) {
    return str;
  }

  const matches = sexagesimalParts(str);
  if (matches.length === 0) return str;

  if (matches.length >= 3) {
    const d = matches[0];
    const m = matches[1];
    const s = Math.round(parseFloat(matches[2]));
    return `${d}° ${m}′ ${s}″`;
  } else if (matches.length === 2) {
    return `${matches[0]}° ${matches[1]}′ 0″`;
  } else if (matches.length === 1) {
    const num = parseFloat(matches[0]);
    if (!isNaN(num)) {
      const d = Math.floor(Math.abs(num));
      const mFull = (Math.abs(num) - d) * 60;
      const m = Math.floor(mFull);
      const s = Math.round((mFull - m) * 60);
      const sign = num < 0 ? '-' : '';
      return `${sign}${d}° ${m}′ ${s}″`;
    }
  }
  return str;
}

/**
 * Writes one filter's frames in one line: each exposure with its count, or the count alone when the
 * exposure times are not known. A line breaks only between two exposures.
 *
 * @param group The frames of one filter.
 * @returns Text such as "33 × 300 s, 14 × 60 s".
 */
const framesText = (group: FrameFilterGroup): string => {
  if (group.frameCount !== undefined) return `${group.frameCount} ${group.frameCount === 1 ? 'frame' : 'frames'}`;
  return group.exposures
    .map((exposure) => `${exposure.count} × ${formatExposureSeconds(exposure.duration)}`.replace(/ /g, '\u00a0'))
    .join(', ');
};

/**
 * Presentation component for a target's details: the target itself, its equipment and its frames.
 */
export const TargetDetails: React.FC<TargetDetailsProps> = ({
  catalogId = '',
  commonName = '',
  kind,
  camera,
  telescope,
  expTime,
  filterGroups = [],
  ra = '',
  dec = '',
  onCatalogIdChange,
  onCommonNameChange,
}) => (
  <div className="target-details">
    <section className="target-details__section">
      <DetailList aligned>
        <DetailRow label={<label htmlFor="catalog-id">Catalog ID</label>}>
          {onCatalogIdChange ? (
            <TextInput id="catalog-id" value={catalogId} onChange={(e) => onCatalogIdChange(e.target.value)} />
          ) : catalogId}
        </DetailRow>
        <DetailRow label={<label htmlFor="common-name">Common Name</label>}>
          {onCommonNameChange ? (
            <TextInput id="common-name" value={commonName} onChange={(e) => onCommonNameChange(e.target.value)} />
          ) : commonName}
        </DetailRow>
        {kind && <DetailRow label="Kind">{kind}</DetailRow>}
        <DetailRow label="Coordinates">
          {ra || dec ? `${formatRaString(ra)} • ${formatDecString(dec)}` : null}
        </DetailRow>
        <DetailRow label="Exposure">{expTime || '0 s'}</DetailRow>
      </DetailList>
    </section>

    <section className="target-details__section">
      <h3 className="target-details__heading">Equipment</h3>
      <DetailList aligned>
        <DetailRow label="Camera">{camera}</DetailRow>
        <DetailRow label="Telescope">{telescope}</DetailRow>
      </DetailList>
    </section>

    <section className="target-details__section">
      <h3 className="target-details__heading">Frames</h3>
      {filterGroups.length > 0 ? (
        <DetailList aligned items={filterGroups.map((group) => ({ label: group.filterName, value: framesText(group) }))} />
      ) : (
        <div className="target-details__none">—</div>
      )}
    </section>
  </div>
);
