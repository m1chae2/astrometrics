/**
 * @file LastImageViewer.tsx
 * @description Provides a live preview of the last image captured by the camera tonight. With no picture
 * from tonight it shows nothing; the backend says which that is, and when the night ends.
 */
import React, { useState, useEffect, useCallback, useRef } from 'react';
import { SectionPanel } from '../common/components/SectionPanel';
import { FitsRenderer } from '../common/fitsViewer/FitsRenderer';
import { DisplayModeSelect } from '../common/fitsViewer/DisplayModeSelect';
import { DEFAULT_DISPLAY_MODE } from '../common/fitsViewer/displayMode';
import type { DisplayMode } from '../common/fitsViewer/displayMode';
import { fetchLastImage, fetchFitsFileByPath } from '../common/services/imaging/imageService';
import { UI_EVENTS } from '../common/types/backendTypes';
import { lastImageFacts, lastImageLine, type LastImageFacts } from './lastImageFacts';
import { socketClient } from '../common/utils/socketClient';
import './observationManager.css';

import { Skeleton } from '../common/components/Skeleton';
/**
 * Shows the last picture.
 * @param props ``actions`` are buttons for the panel's head, left of the stretch select; ``onPicture``
 * is told the file of the picture shown, or null when none is.
 * @return The panel.
 */
export const LastImageViewer: React.FC<{
    actions?: React.ReactNode;
    onPicture?: (path: string | null) => void;
}> = ({ actions = null, onPicture }) => {
    const [imageData, setImageData] = useState<string | null>(null);
    const [displayMode, setDisplayMode] = useState<DisplayMode>(DEFAULT_DISPLAY_MODE);
    // The FITS file itself, read in Linear mode so the viewer holds its pixel values.
    const [fitsFile, setFitsFile] = useState<Blob | null>(null);
    const [loading, setLoading] = useState(false);
    /** The facts of the picture shown, or null before there is one. */
    const [facts, setFacts] = useState<LastImageFacts | null>(null);
    /** When the night of the picture shown ends, in milliseconds since 1970, or null. */
    const tonightUntil = useRef<number | null>(null);
    const [now, setNow] = useState(() => Date.now());
    /** Counts the reads, so a slow one does not replace a newer picture. */
    const newestRead = useRef(0);
    /** The picture on screen and the display mode it was loaded for, or null before there is one. */
    const shown = useRef<{ image: string; mode: DisplayMode } | null>(null);

    /** Takes the picture and its facts off the screen. */
    const clear = useCallback(() => {
        shown.current = null;
        tonightUntil.current = null;
        setImageData(null);
        setFitsFile(null);
        setFacts(null);
        onPicture?.(null);
    }, [onPicture]);

    const loadLastImage = useCallback(async () => {
        const read = ++newestRead.current;
        // A picture on screen is left alone while we look for a newer one.
        if (shown.current?.mode !== displayMode) setLoading(true);
        try {
            const data = await fetchLastImage(true);
            if (data === null && read === newestRead.current) clear();
            if (data?.path && read === newestRead.current) {
                // Told even for the same picture: a download moves the file, and the quality is asked by path.
                onPicture?.(data.path);
                setFacts(lastImageFacts(data.headers ?? [], data.id));
                tonightUntil.current = data.tonight_until ? Date.parse(data.tonight_until) : null;
                // The pixels say whether this is the same picture. The path does not, because of the move.
                if (shown.current?.mode === displayMode && shown.current.image === data.image_data) return;
                shown.current = { image: data.image_data, mode: displayMode };
                setImageData(data.image_data);
                setFitsFile(displayMode === 'linear' ? await fetchFitsFileByPath(data.path) : null);
            }
        } catch (error) {
            shown.current = null; // The next read tries again.
            console.error("Failed to fetch last image:", error);
        } finally {
            setLoading(false);
        }
    }, [displayMode, onPicture, clear]);

    // Initial load
    useEffect(() => {
        loadLastImage();

        // The backend says when a new picture has been copied, and again when the copying has ended.
        const handleCapture = (action: string) => {
            if (action === UI_EVENTS['library:picture_arrived'] || action === UI_EVENTS['library:frames_updated']) {
                loadLastImage();
            }
        };

        socketClient.on('action', handleCapture);
        return () => {
            socketClient.off('action', handleCapture);
        };
    }, [loadLastImage]);

    // The age of the picture counts up, and the picture goes when its night is over.
    useEffect(() => {
        const timer = window.setInterval(() => {
            setNow(Date.now());
            if (tonightUntil.current !== null && Date.now() >= tonightUntil.current) clear();
        }, 1000);
        return () => window.clearInterval(timer);
    }, [clear]);
    const line = facts ? lastImageLine(facts, now) : '';

    return (
        <SectionPanel
            title="Last Image"
            className="last-image-viewer"
            headerContent={
                <span className="last-image-viewer__head">
                    {actions}
                    <DisplayModeSelect mode={displayMode} onChange={setDisplayMode} showLabel={false} />
                </span>
            }
        >
            <div className="last-image-viewer__container">
                {loading && !imageData && (
                    <Skeleton variant="block" label="Loading the last image" />
                )}
                {imageData && (
                    <div className="last-image-viewer__frame">
                        <FitsRenderer
                            imageUrl={displayMode === 'linear' && fitsFile ? null : imageData}
                            imageBlob={displayMode === 'linear' ? fitsFile : null}
                            frameInfo={null}
                            loading={loading}
                            error={null}
                            selectedTarget={null}
                            autoPanTrigger={0}
                            stretch={displayMode === 'auto-stretch'}
                        />
                    </div>
                )}
            </div>
            {line && <div className="last-image-viewer__footer">{line}</div>}
        </SectionPanel>
    );
};
