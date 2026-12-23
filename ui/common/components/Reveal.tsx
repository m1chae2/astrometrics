/**
 * @fileoverview Reveal: extends its content downward when it opens and folds it back up when it
 * closes. The Planetarium's framing panel and the suggestion cards use it, so they move the same way.
 */

import React, { useEffect, useState } from 'react';
import { prefersReducedMotion } from '../utils/reducedMotion';
import './reveal.css';

/**
 * How long the content takes to extend or fold, in milliseconds. Matches `--motion-duration-panel`
 * in theme.css, which times the transition itself. A close also ends after this long (plus a
 * little) if the browser sends no transition end.
 */
export const REVEAL_MS = 240;

/**
 * Where the content is in its open and close movement.
 * - "closed": not on screen.
 * - "opening": on screen, folded, about to extend (one frame).
 * - "open": extended.
 * - "closing": folding back up; it leaves the screen when the fold ends.
 */
type RevealPhase = 'closed' | 'opening' | 'open' | 'closing';

/**
 * Runs the open and close movement.
 *
 * Opening puts the content on screen folded, then extends it on the next frame, so the transition
 * has a start. Closing keeps it on screen while it folds and takes it away when the fold ends (or
 * after `REVEAL_MS` if no transition end comes). Opening again while it folds simply extends it
 * again. With reduced motion asked for, both are instant.
 *
 * @param isOpen Whether the content should be open.
 * @return The phase and the handler for the wrapper's transition end.
 */
function useRevealPhase(isOpen: boolean): { phase: RevealPhase; onTransitionEnd: (event: React.TransitionEvent) => void } {
    const [phase, setPhase] = useState<RevealPhase>(isOpen ? 'open' : 'closed');

    useEffect(() => {
        const reduced = prefersReducedMotion();
        if (isOpen) {
            setPhase((current) => {
                if (current === 'open') return current;
                // From closed, start folded so the extend has somewhere to start; while closing, reverse.
                return current === 'closed' && !reduced ? 'opening' : 'open';
            });
            return undefined;
        }
        if (reduced) {
            setPhase('closed');
            return undefined;
        }
        setPhase((current) => (current === 'closed' ? current : 'closing'));
        const fallback = setTimeout(() => {
            setPhase((current) => (current === 'closing' ? 'closed' : current));
        }, REVEAL_MS + 60);
        return () => clearTimeout(fallback);
    }, [isOpen]);

    // One frame after it appears folded, extend it.
    useEffect(() => {
        if (phase !== 'opening') return undefined;
        const frame = requestAnimationFrame(() => {
            setPhase((current) => (current === 'opening' ? 'open' : current));
        });
        return () => cancelAnimationFrame(frame);
    }, [phase]);

    const onTransitionEnd = (event: React.TransitionEvent) => {
        if (event.target !== event.currentTarget || event.propertyName !== 'grid-template-rows') return;
        setPhase((current) => (current === 'closing' ? 'closed' : current));
    };

    return { phase, onTransitionEnd };
}

export interface RevealProps {
    /** Whether the content is open. */
    isOpen: boolean;
    /** The id of the wrapper, for the `aria-controls` of the button that opens it. */
    id?: string;
    /** The test id of the wrapper. */
    testId?: string;
    children: React.ReactNode;
}

/**
 * Shows its children while open, with the movement in between.
 * @param props See {@link RevealProps}.
 * @return The wrapper, or nothing while closed.
 */
export const Reveal: React.FC<RevealProps> = ({ isOpen, id, testId, children }) => {
    const { phase, onTransitionEnd } = useRevealPhase(isOpen);
    if (phase === 'closed') return null;
    return (
        <div
            id={id}
            className={`reveal reveal--${phase}`}
            data-testid={testId}
            data-phase={phase}
            onTransitionEnd={onTransitionEnd}
        >
            <div className="reveal__inner">{children}</div>
        </div>
    );
};
