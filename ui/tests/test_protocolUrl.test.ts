/**
 * @fileoverview Tests for reading astrometrics:// links in `electron/protocol_url.js`.
 */

import { describe, it, expect } from 'vitest';
import { parseProtocolUrl } from '../../electron/protocol_url.js';

describe('parseProtocolUrl', () => {
  /** A target link with a view opens that view with the target, in one message. */
  it('sends the view and target together', () => {
    expect(parseProtocolUrl('astrometrics://target/M57?mode=Planetarium')).toEqual({ mode: 'Planetarium', target: 'M57' });
  });

  /** A target link with no view keeps the Image Processing default. */
  it('defaults to Image Processing', () => {
    expect(parseProtocolUrl('astrometrics://target/M31')).toEqual({ mode: 'Image Processing', target: 'M31' });
  });

  /** Encoded names are decoded. */
  it('decodes the target name', () => {
    expect(parseProtocolUrl('astrometrics://target/NGC%207000')).toEqual({ mode: 'Image Processing', target: 'NGC 7000' });
  });

  /** A mode link stays a plain view name. */
  it('keeps mode links as a view name', () => {
    expect(parseProtocolUrl('astrometrics://mode/Planetarium')).toBe('Planetarium');
  });

  /** Other links ask for nothing. */
  it('ignores unknown links', () => {
    expect(parseProtocolUrl('astrometrics://other/x')).toBeNull();
  });
});
