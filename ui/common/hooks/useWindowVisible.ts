/**
 * @file useWindowVisible.ts
 * @description Tells a component whether the app window can be seen. A minimized window, or one
 * on another virtual desktop, counts as hidden. Pollers read this to stop asking the backend
 * while nobody can see the answer, and to ask again as soon as the window comes back.
 */

import { useEffect, useState } from 'react';

/**
 * Reports whether the browser says the page is visible.
 *
 * @return `true` while the window is visible, `false` while it is hidden.
 */
export const useWindowVisible = (): boolean => {
  const [visible, setVisible] = useState<boolean>(() => document.visibilityState !== 'hidden');

  useEffect(() => {
    const onChange = () => setVisible(document.visibilityState !== 'hidden');
    document.addEventListener('visibilitychange', onChange);
    return () => document.removeEventListener('visibilitychange', onChange);
  }, []);

  return visible;
};
