/**
 * @fileoverview StarSourcesStatus: a status chip that says the library stars could not be updated.
 */

import React from 'react';
import { StatusChip } from '../../common/components/StatusChip';

export interface StarSourcesStatusProps {
  /** Why the last request for library stars failed, or null when it did not. */
  error: string | null;
}

/**
 * Shows that the stars on the map are from an earlier view because the last request failed.
 * The map keeps the last good stars, and the next change of view asks again.
 *
 * @param {StarSourcesStatusProps} props The failure, if any.
 * @returns {React.ReactElement | null} The chip, or nothing when the request worked.
 */
export const StarSourcesStatus: React.FC<StarSourcesStatusProps> = ({ error }) => {
  if (!error) return null;
  return (
    <div className="planetarium-sources-status">
      <StatusChip
        status="warning"
        label="Stars not updated"
        title={`The library stars could not be read (${error}). The last stars stay on the map. Moving or zooming the sky asks again.`}
      />
    </div>
  );
};
