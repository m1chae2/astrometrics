/**
 * @module useSettingsChanges
 * @fileoverview Counts the moments at which what the Planetarium read from the settings may be
 * out of date, so a hook can read it again.
 */

import { useEffect, useState } from 'react';
import { UI_EVENTS } from '../../common/types/backendTypes';
import { socketClient } from '../../common/utils/socketClient';

/**
 * Goes up when a setting is saved (here or through the backend, such as the site, the keep-out
 * zones or the equipment in use) and when the backend is reached again.
 *
 * @func useSettingsChanges
 * @returns {number} The count; list it in an effect's dependencies to read again.
 */
export const useSettingsChanges = (): number => {
  const [changes, setChanges] = useState(0);

  useEffect(() => {
    const note = () => setChanges((count) => count + 1);
    const onAction = (action: string, payload?: { domain?: string }) => {
      if (action === UI_EVENTS['library:changed'] && payload?.domain === 'settings') note();
    };
    socketClient.on('action', onAction);
    socketClient.on('connected', note);
    window.addEventListener('astrometrics:configChange', note);
    return () => {
      socketClient.off('action', onAction);
      socketClient.off('connected', note);
      window.removeEventListener('astrometrics:configChange', note);
    };
  }, []);

  return changes;
};
