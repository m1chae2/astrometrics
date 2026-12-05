/**
 * @file PanelErrorBoundary.tsx
 * @description Catches a crash inside one display (one app mode) so the rest of
 * the app keeps working. It shows a short message; reloading the app (Ctrl+R)
 * builds the display again.
 */
import React, { Component, ErrorInfo, ReactNode } from 'react';
import { EmptyState } from './EmptyState';

interface Props {
    /** Name of the display, used in the log. */
    panelName?: string;
    children?: ReactNode;
}

interface State {
    error: Error | null;
}

/**
 * Error boundary for a single display.
 */
export class PanelErrorBoundary extends Component<Props, State> {
    public override state: State = { error: null };

    /**
     * Remembers the error so the fallback is shown.
     *
     * @param error The error thrown while drawing the display.
     * @returns The new state.
     */
    public static getDerivedStateFromError(error: Error): Partial<State> {
        return { error };
    }

    /**
     * Logs the error and where it happened.
     *
     * @param error The error thrown.
     * @param errorInfo React's component stack.
     */
    public override componentDidCatch(error: Error, errorInfo: ErrorInfo) {
        console.error(`Display "${this.props.panelName ?? 'unknown'}" hit a problem:`, error, errorInfo);
    }

    public override render() {
        if (this.state.error) {
            return (
                <EmptyState variant="error" message="This display stopped working. The rest of the app still works. Press Ctrl+R to reload." />
            );
        }
        return this.props.children;
    }
}
