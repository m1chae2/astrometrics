/**
 * @fileoverview Tests for the Data tab's stack block: the stack in use shows its own total exposure
 * (and plate rows only from its own plate solution), as a Final Stack for an image or a Spectral
 * Stack for a spectrum, followed by the Integration Goal.
 */
import React from 'react';
import { render, screen, waitFor, within } from '@testing-library/react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { StackedImagePanel } from '../components/StackedImagePanel';
import type { ListedStack } from '../../common/types/backendTypes';

const headerMock = vi.fn();
vi.mock('../../common/services/targetService', () => ({
    fetchTargetFrameHeader: (...args: unknown[]) => headerMock(...args),
}));
vi.mock('../components/BrightObjectRow', () => ({ BrightObjectRow: () => <div data-testid="bright-object" /> }));
vi.mock('../components/DepthGoalRow', () => ({ DepthGoalRow: () => <div data-testid="depth-goal" /> }));
vi.mock('../components/StackSummaryPanel', () => ({
    StackSummaryPanel: ({ kind }: { kind: string }) => <div data-testid={`summary-${kind}`} />,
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
    configurationKey: 'ZWO@405mm', stackedImage, isSpectrum, filter: isSpectrum ? 'Star Analyzer 200' : 'Luminance',
});

/** Renders the panel for target M 31, with the stack in use: the spectrum when `useSpectrum`, else the image. */
const renderPanel = (useSpectrum: boolean) => {
    const stacks = [stackOf(FINAL, false), stackOf(SPECTRAL, true)];
    return render(<StackedImagePanel stack={useSpectrum ? stacks[1] : stacks[0]} stacks={stacks}
        targetId="M 31" onView={() => {}} />);
};

describe('StackedImagePanel blocks', () => {
    beforeEach(() => { headerMock.mockReset(); });

    it('shows the image block, with its summary, for an image stack', async () => {
        answerHeaders({ [FINAL]: entries(3600, true) });
        renderPanel(false);
        expect(await screen.findByTestId('final-exposure')).toHaveTextContent('1.0h');
        expect(await screen.findByTestId('final-plate-scale')).toBeInTheDocument();
        expect(screen.queryByTestId('spectral-exposure')).toBeNull();
        expect(screen.queryByText('Spectral Stack:')).toBeNull();
        expect(screen.getByTestId('summary-imaging')).toBeInTheDocument();
        expect(screen.queryByTestId('summary-spectral')).toBeNull();
    });

    it('shows no image values for a spectrum stack', async () => {
        answerHeaders({ [SPECTRAL]: entries(1200, false) });
        renderPanel(true);
        expect(await screen.findByTestId('spectral-exposure')).toHaveTextContent('20m');
        expect(screen.queryByTestId('final-exposure')).toBeNull();
        expect(screen.queryByTestId('final-plate-scale')).toBeNull();
        expect(screen.queryByTestId('summary-imaging')).toBeNull();
        expect(screen.getByTestId('summary-spectral')).toBeInTheDocument();
    });

    it('keeps each value under its own stack and ends with the depth goal', async () => {
        answerHeaders({ [FINAL]: entries(7200, true), [SPECTRAL]: entries(600, false) });
        const { container } = renderPanel(false);
        await waitFor(() => expect(screen.getByTestId('final-exposure')).toHaveTextContent('2.0h'));
        expect(screen.getByTestId('final-plate-scale')).toBeInTheDocument();
        expect(screen.getByTestId('final-plate-rotation')).toBeInTheDocument();
        expect(screen.queryByTestId('spectral-exposure')).toBeNull();
        const order = Array.from(container.querySelectorAll('[data-testid], .stacked-image-panel__row'))
            .map(node => node.getAttribute('data-testid') ?? within(node as HTMLElement).getByText(/Stack:/).textContent);
        expect(order.indexOf('final-exposure')).toBeLessThan(order.indexOf('summary-imaging'));
        expect(order.indexOf('summary-imaging')).toBeLessThan(order.indexOf('depth-goal'));
    });

    it('shows plate rows for a solved spectrum stack and omits lines for a missing header', async () => {
        answerHeaders({ [SPECTRAL]: entries(300, true) });
        renderPanel(true);
        expect(await screen.findByTestId('spectral-plate-scale')).toBeInTheDocument();
        expect(screen.queryByTestId('final-exposure')).toBeNull();
        expect(screen.queryByTestId('final-plate-scale')).toBeNull();
    });
});
