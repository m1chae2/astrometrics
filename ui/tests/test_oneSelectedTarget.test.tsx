/**
 * @file test_oneSelectedTarget.test.tsx
 * @description Tests that the Targets list never shows two selected rows. A target picked but not yet
 * selected is cleared as soon as it is selected, or another target is selected, whichever screen does it.
 */
import React, { useEffect } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { SelectableList } from '../common/components/SelectableList';
import { openTargetIn } from '../common/components/SwitchDisplayButton';
import { TargetProvider, useTargetContext, type TargetContextValue } from '../common/context/TargetContext';
import { StatusHeader } from '../statusHeader/StatusHeader';

vi.mock('../common/utils/socketClient', () => ({ socketClient: { on: vi.fn(), off: vi.fn() } }));
vi.mock('../statusHeader/hooks/useStatusData', () => ({
    useStatusData: () => ({
        telemetry: { altitude: '-', azimuth: '-', temperature: '-', humidity: '-', ra: '-', dec: '-' },
        connected: true,
        tracking_status: 'Tracking',
        telescopeConnection: true,
        selectedMode: 'Observatory Manager',
        chooseMode: vi.fn(),
    }),
}));
vi.mock('../statusHeader/hooks/useSettingsModal', () => ({
    useSettingsModal: () => ({ open: false, closing: false, handleOpen: vi.fn(), handleClose: vi.fn() }),
}));
vi.mock('../common/context/AstrometricsContext', () => ({
    useAstrometrics: () => ({ config: {}, telescope: { target_name: 'M 81' } }),
}));
vi.mock('../statusHeader/ObservatorySourceChip', () => ({ ObservatorySourceChip: () => null }));
vi.mock('../statusHeader/SettingsPanel', () => ({ SettingsPanel: () => null }));

const items = ['M 1', 'M 81', 'NGC 2403'].map((id) => ({ id, value: id, label: id }));

/** The labels of the rows drawn as selected, and the values of the checked radios. */
const marked = (container: HTMLElement) => ({
    rows: Array.from(container.querySelectorAll('.selectable-list__item--selected'), (row) => row.textContent),
    radios: Array.from(container.querySelectorAll<HTMLInputElement>('input[type="radio"]:checked'), (radio) => radio.value),
});

/** What `marked` returns when only this target is selected. */
const only = (id: string) => ({ rows: [id], radios: [id] });

/** The newest shared target state, so a test can act as another screen. */
const latest = {} as { context: TargetContextValue };

/** A Targets list wired to the shared target the way Image Processing wires its own. */
const TargetsList: React.FC = () => {
    const context = useTargetContext();
    const { selectedTarget, setSelectedTarget, pendingTarget, setPendingTarget } = context;
    useEffect(() => { latest.context = context; });
    return (
        <SelectableList
            items={items}
            selectedId={selectedTarget}
            pendingId={pendingTarget}
            onSelect={(id) => { setPendingTarget(id); setSelectedTarget(id); }}
        />
    );
};

/** Renders the status header and the list under one provider, starting on NGC 2403. */
const renderList = () => {
    window.localStorage.setItem('selectedTarget', 'NGC 2403');
    return render(<TargetProvider><StatusHeader /><TargetsList /></TargetProvider>);
};

describe('one selected target', () => {
    beforeEach(() => window.localStorage.clear());

    it('marks one row when the list is given a pick that differs from the selected target', () => {
        const view = render(<SelectableList items={items} selectedId="NGC 2403" pendingId="M 1" onSelect={vi.fn()} />);
        expect(marked(view.container)).toEqual(only('M 1'));

        view.rerender(<SelectableList items={items} selectedId="NGC 2403" pendingId="" onSelect={vi.fn()} />);
        expect(marked(view.container)).toEqual(only('NGC 2403'));
    });

    it('drops a waiting pick when another screen selects a different target', () => {
        const { container } = renderList();
        act(() => latest.context.setPendingTarget('M 1'));
        expect(marked(container)).toEqual(only('M 1'));

        // Only the selected target is set, as when Image Processing puts its saved view back.
        act(() => latest.context.setSelectedTarget('M 81'));
        expect(latest.context.pendingTarget).toBe('');
        expect(marked(container)).toEqual(only('M 81'));
    });

    it('marks one row through a click and a later selection that sets no pick', () => {
        const { container } = renderList();
        expect(marked(container)).toEqual(only('NGC 2403'));

        fireEvent.click(screen.getByText('M 1'));
        expect(marked(container)).toEqual(only('M 1'));
        expect(latest.context.pendingTarget).toBe('');

        act(() => latest.context.setSelectedTarget('NGC 2403'));
        expect(marked(container)).toEqual(only('NGC 2403'));
    });

    it('keeps no pick of the target that is already selected', () => {
        const { container } = renderList();
        act(() => latest.context.setPendingTarget('NGC 2403'));
        expect(latest.context.pendingTarget).toBe('');
        expect(marked(container)).toEqual(only('NGC 2403'));
    });

    it('marks one row after the status header target is clicked', () => {
        const { container } = renderList();
        fireEvent.click(screen.getByRole('button', { name: 'Open M 81 in Observation Manager' }));
        expect(latest.context.pendingTarget).toBe('');
        expect(marked(container)).toEqual(only('M 81'));
    });

    it('marks one row after the Complete tab opens a target in Image Processing', async () => {
        const { container } = renderList();
        act(() => latest.context.setPendingTarget('M 81'));
        await act(async () => openTargetIn('Image Processing', 'M 1'));
        expect(latest.context.selectedTarget).toBe('M 1');
        expect(latest.context.pendingTarget).toBe('');
        expect(marked(container)).toEqual(only('M 1'));
    });
});
