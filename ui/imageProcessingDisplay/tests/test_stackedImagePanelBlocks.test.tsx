/**
 * @fileoverview Tests for the Data tab's stack block: an image stack and a spectrum use the same block,
 * which hands the summary the stack's buttons and the exposure of that stack's own header, and shows
 * the plate rows only from the stack's own plate solution.
 */
import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { StackedImagePanel } from '../components/StackedImagePanel';
import type { ListedStack } from '../../common/types/backendTypes';

const headerMock = vi.fn();
vi.mock('../../common/services/targetService', () => ({
    fetchTargetFrameHeader: (...args: unknown[]) => headerMock(...args),
}));
vi.mock('../components/StackSummaryPanel', () => ({
    StackSummaryPanel: ({ kind, exposureS, actions, children }: {
        kind: string; exposureS?: number | null; actions?: React.ReactNode; children?: React.ReactNode;
    }) => (
        <div data-testid={`summary-${kind}`}>
            <span>{actions}</span><dl>{children}</dl><span data-testid="exposure">{exposureS}</span>
        </div>
    ),
}));
vi.mock('../../common/fitsViewer/plateGeometry', () => ({
    headerEntriesToCards: (entries: Array<{ key: string }>) => ({ solved: entries.some(e => e.key === 'CD1_1') }),
    measurePlateGeometry: (cards: { solved: boolean }) => (cards.solved ? { id: 'geometry' } : null),
    formatPlateScale: () => '1.50 "/px',
    formatRotation: () => '12.0 deg',
}));

const FINAL = '/stacks/M31/M31_final.fits';
const SPECTRAL = '/stacks/M31/M31_spectral.fits';

/** Header entries for a stack, with or without a plate solution. */
const entries = (exptime: number, solved: boolean) => [
    { key: 'EXPTIME', value: exptime },
    ...(solved ? [{ key: 'CD1_1', value: 1 }] : []),
];

/** Answers each stack's header request from its own path. */
const answerHeaders = (byPath: Record<string, unknown>) => {
    headerMock.mockImplementation((_target: string, path: string) => Promise.resolve(byPath[path] ?? null));
};

/** One stack of M 31 for the panel. */
const stackOf = (stackedImage: string, isSpectrum: boolean): ListedStack => ({
    configuration_key: 'ZWO@405mm', stacked_image: stackedImage, is_spectrum: isSpectrum, filter: isSpectrum ? 'Star Analyzer 200' : 'Luminance',
});

/** Renders the panel for target M 31, with the stack in use: the spectrum when `useSpectrum`, else the image. */
const renderPanel = (useSpectrum: boolean) => {
    const stacks = [stackOf(FINAL, false), stackOf(SPECTRAL, true)];
    return render(<StackedImagePanel stack={useSpectrum ? stacks[1] : stacks[0]} stacks={stacks}
        targetId="M 31" onView={() => {}} />);
};

describe('StackedImagePanel blocks', () => {
    beforeEach(() => { headerMock.mockReset(); });

    /** The labels of the block's rows, in order. */
    const labels = () => Array.from(document.querySelectorAll('dt')).map((term) => term.textContent);

    it('shows one block for an image stack, with its labels in order and its exposure', async () => {
        answerHeaders({ [FINAL]: entries(3600, true) });
        renderPanel(false);
        await waitFor(() => expect(screen.getByTestId('exposure')).toHaveTextContent('3600'));
        expect(labels()).toEqual(['Plate scale', 'Rotation']);
        expect(screen.queryByText('M31_final.fits')).toBeNull();
        expect(screen.getByRole('button', { name: 'View' })).toBeInTheDocument();
        expect(screen.getByTestId('summary-imaging')).toBeInTheDocument();
        expect(screen.queryByTestId('summary-spectral')).toBeNull();
    });

    it('uses the same block for a spectrum, with no plate rows without a plate solution', async () => {
        answerHeaders({ [SPECTRAL]: entries(1200, false) });
        renderPanel(true);
        await waitFor(() => expect(screen.getByTestId('exposure')).toHaveTextContent('1200'));
        expect(labels()).toEqual([]);
        expect(screen.getByRole('button', { name: 'View' })).toBeInTheDocument();
        expect(screen.queryByTestId('summary-imaging')).toBeNull();
        expect(screen.getByTestId('summary-spectral')).toBeInTheDocument();
    });

    it('opens the header and the viewer from its buttons', async () => {
        answerHeaders({ [FINAL]: entries(60, false) });
        const onView = vi.fn();
        const onShowHeader = vi.fn();
        render(<StackedImagePanel stack={stackOf(FINAL, false)} targetId="M 31" onView={onView}
            onShowHeader={onShowHeader} selectedFile={FINAL} />);
        fireEvent.click(screen.getByRole('button', { name: 'Header Info' }));
        fireEvent.click(screen.getByRole('button', { name: 'Viewing' }));
        expect(onShowHeader).toHaveBeenCalledWith(FINAL);
        expect(onView).toHaveBeenCalledWith(FINAL);
    });

    it('shows plate rows for a solved spectrum stack', async () => {
        answerHeaders({ [SPECTRAL]: entries(300, true) });
        renderPanel(true);
        expect(await screen.findByTestId('stack-plate-scale')).toHaveTextContent('1.50 "/px');
        expect(screen.getByTestId('stack-plate-rotation')).toHaveTextContent('12.0 deg');
    });
});
