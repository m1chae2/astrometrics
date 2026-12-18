/**
 * @fileoverview LibraryClaimChip: the status header chip that says another program holds the library, so the
 * app can only read it. It shows nothing while the app may write. Being read-only is a status, not an error.
 */

import React from 'react';
import { StatusChip } from '../common/components/StatusChip';
import { useAstrometrics } from '../common/context/AstrometricsContext';

/**
 * Shows "LIBRARY IN USE" while another program (a script, a stacking run started from a terminal) holds the
 * library claim. The details under the chip name the program and its process id. The app takes the claim
 * itself as soon as that program exits, and the chip goes.
 *
 * @return The chip, or nothing while the app may write the library.
 */
export const LibraryClaimChip: React.FC = () => {
  const { library } = useAstrometrics();
  if (!library?.readOnly) return null;
  const holder = library.holderCommand || 'another program';
  const holderText = library.holderProcessId === null ? holder : `${holder} (process ${library.holderProcessId})`;
  return (
    <span className="header__source-chip">
      <StatusChip
        status="warning"
        label="LIBRARY IN USE"
        shortLabel="LOCK"
        details={(
          <div>
            <div>The library is in use by {holderText}.</div>
            <div>The app can read it but cannot change it until that program exits.</div>
          </div>
        )}
      />
    </span>
  );
};
