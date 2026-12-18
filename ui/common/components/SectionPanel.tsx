import React from 'react';
import '../styles/panels.css';
import { Button } from './Button';
import { Skeleton, UpdatingBar, SkeletonProps } from './Skeleton';

export interface SectionPanelProps {
    title?: string;
    children: React.ReactNode;
    className?: string;
    headerContent?: React.ReactNode;
    /** Optional small control shown before the title, at the left end of the title row, such as a Back button. */
    headerStart?: React.ReactNode;
    /** Optional quiet content right after the title, such as a key to a picture's colors. It gives way first when the row is narrow. */
    titleEnd?: React.ReactNode;
    id?: string;
    style?: React.CSSProperties;
    fullHeight?: boolean;
    /** True while the panel has no data yet: `skeleton` shows instead of the children. */
    loading?: boolean;
    /** True while data already shown is refreshed: the children stay and a thin bar shows at the panel's top edge. */
    refreshing?: boolean;
    /** The placeholder to show while `loading`. Required when `loading` can be true. */
    skeleton?: SkeletonProps;
    /** When set, the title becomes a button that calls this to fold the panel away. */
    onTitleClick?: () => void;
    /** Hover text for the title button. */
    titleButtonLabel?: string;
    /**
     * Folds the panel away. `down` leaves only the title row; `right` leaves a thin rail with the
     * title running down it. Clicking the title (`onTitleClick`) opens the panel again.
     */
    collapsed?: 'down' | 'right';
    /** A short muted note beside the title while the panel is folded (down or right), such as a count or a selection. */
    collapsedNote?: string;
    /** Accessible name of the title button while the panel is folded, when it should say more than the shown title. */
    collapsedAriaLabel?: string;
    /** Accessible name of the panel, for a panel shown without a title. */
    ariaLabel?: string;
}

/**
 * SectionPanel component.
 *
 * A generic container for UI sections. Provides a consistent style
 * with a title/header bar and a content area.
 */
export const SectionPanel: React.FC<SectionPanelProps> = ({
    title,
    children,
    className = '',
    headerContent,
    headerStart,
    titleEnd,
    id,
    style,
    fullHeight = false,
    loading = false,
    refreshing = false,
    skeleton,
    onTitleClick,
    titleButtonLabel,
    collapsed,
    collapsedNote,
    collapsedAriaLabel,
    ariaLabel
}) => {
    const fullHeightClass = fullHeight ? 'panel--full-height' : '';
    if (collapsed) {
        return (
            <div id={id} className={`panel panel--collapsed panel--collapsed-${collapsed} ${className}`} style={style}>
                <div className="panel__header">
                    <Button variant="ghost" size="small" onClick={onTitleClick} title={titleButtonLabel} aria-label={collapsedAriaLabel} aria-expanded={false}>
                        {title}
                    </Button>
                    {collapsedNote && <span className="panel__collapsed-note">{collapsedNote}</span>}
                </div>
            </div>
        );
    }
    const titleNode = onTitleClick ? (
        <Button variant="ghost" size="small" onClick={onTitleClick} title={titleButtonLabel} aria-expanded={true}>
            {title}
        </Button>
    ) : (
        <span className="panel__title-text">{title}</span>
    );
    return (
        <div id={id} className={`panel ${fullHeightClass} ${className}`} style={style} role={ariaLabel ? 'region' : undefined} aria-label={ariaLabel}>
            {(title || headerContent) && (
                <div className="panel__header">
                    {headerStart || titleEnd ? (
                        <span className="panel__header-start">
                            {headerStart}
                            {titleNode}
                            {titleEnd && <span className="panel__title-end">{titleEnd}</span>}
                        </span>
                    ) : titleNode}
                    {headerContent}
                </div>
            )}
            {refreshing && !loading && <UpdatingBar label={title ? `Updating ${title}` : 'Updating'} />}
            <div className="panel__content">
                {loading && skeleton ? <Skeleton {...skeleton} /> : children}
            </div>
        </div>
    );
};
