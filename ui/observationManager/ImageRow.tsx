/**
 * @file ImageRow.tsx
 * @description Last Image with Image Quality beside it. The picture keeps the size it would have alone:
 * where the panel would take some of it away, or the row is too low for its rows, the panel goes below.
 */
import React, { useEffect, useRef, useState } from 'react';
import { LastImageViewer } from './LastImageViewer';
import { ImageQualityPanel } from './ImageQualityPanel';
import './ImageQualityPanel.css';

/** The panel's width, the gap before it, and the Last Image panel's own space at both sides of the picture. */
const PANEL_PX = 340;
const GAP_PX = 8;
const PICTURE_MARGIN_PX = 24;
/** The panel's height with its head and four rows. */
const PANEL_HEIGHT_PX = 200;

/**
 * Shows both panels.
 * @param props ``actions`` are the buttons for the head of Last Image.
 * @return The row.
 */
export const ImageRow: React.FC<{ actions?: React.ReactNode }> = ({ actions }) => {
    const row = useRef<HTMLDivElement>(null);
    const [isStacked, setIsStacked] = useState(false);
    const [picture, setPicture] = useState<string | null>(null);
    useEffect(() => {
        const element = row.current;
        if (!element || typeof ResizeObserver === 'undefined') return undefined;
        const box = element.querySelector<HTMLElement>('.last-image-viewer__container');
        /** The picture is as high as its box; it stays so only while the box is that wide too. */
        const measure = () => {
            if (!box) return;
            const takesFromPicture = element.clientWidth - PANEL_PX - GAP_PX - PICTURE_MARGIN_PX < box.clientHeight;
            setIsStacked(takesFromPicture || element.clientHeight < PANEL_HEIGHT_PX);
        };
        const observer = new ResizeObserver(measure);
        observer.observe(element);
        if (box) observer.observe(box);
        return () => observer.disconnect();
    }, []);
    return (
        <div ref={row} className={isStacked ? 'image-row image-row--stacked' : 'image-row'}>
            <div className="target-planner__last-image">
                <LastImageViewer actions={actions} onPicture={setPicture} />
            </div>
            <ImageQualityPanel picture={picture} />
        </div>
    );
};
