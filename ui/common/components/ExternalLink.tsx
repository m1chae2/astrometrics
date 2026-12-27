/**
 * @fileoverview ExternalLink: a link to a web page outside the app. The desktop app opens it in the
 * computer's own browser, so the app itself stays where it is.
 */

import React from 'react';
import './externalLink.css';

export interface ExternalLinkProps {
  /** The full web address. */
  href: string;
  /** The words of the link. They should say where it leads. */
  children: React.ReactNode;
  /** True for a small, muted link, such as a credit of a data source. */
  quiet?: boolean;
}

/**
 * A link that leaves the app.
 * @param props See {@link ExternalLinkProps}.
 * @return The link element.
 */
export const ExternalLink: React.FC<ExternalLinkProps> = ({ href, children, quiet = false }) => (
  <a className={`external-link${quiet ? ' external-link--quiet' : ''}`} href={href} target="_blank" rel="noopener noreferrer">{children}</a>
);
