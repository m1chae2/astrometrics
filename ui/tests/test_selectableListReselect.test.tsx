/**
 * @fileoverview Tests that picking a row in the shared selectable list always
 * reports the pick, including when that row is already the highlighted one.
 * The Planetarium relies on this: its star list highlights the first star
 * before anything was chosen, and clicking it must still select and slew.
 * It also tests that the list scrolls to a target that was selected elsewhere, such as on the map.
 */

import { afterEach, describe, it, expect, vi, beforeAll } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';

import { SelectableList } from '../common/components/SelectableList';

const items = [
  { id: 'a', value: 'a', label: 'Alpha' },
  { id: 'b', value: 'b', label: 'Beta' },
];

describe('SelectableList picks', () => {
  it('reports a pick on a row that is not yet selected', () => {
    const onSelect = vi.fn();
    render(<SelectableList items={items} selectedId="a" pendingId="a" onSelect={onSelect} />);

    fireEvent.click(screen.getByText('Beta'));

    expect(onSelect).toHaveBeenCalledTimes(1);
    expect(onSelect).toHaveBeenCalledWith('b');
  });

  it('reports a pick on the row that is already highlighted', () => {
    const onSelect = vi.fn();
    render(<SelectableList items={items} selectedId="a" pendingId="a" onSelect={onSelect} />);

    fireEvent.click(screen.getByText('Alpha'));

    expect(onSelect).toHaveBeenCalledTimes(1);
    expect(onSelect).toHaveBeenCalledWith('a');
  });

  it('reports a pick to its own list when another list with the same class name is mounted', () => {
    // A hidden display stays mounted beside the visible one, and both use the same class name.
    // Clicking a row's label must reach the row's own radio, not the same-numbered row of the
    // other list.
    const onSelectHidden = vi.fn();
    const onSelectVisible = vi.fn();
    render(
      <>
        <SelectableList className="shared-list" items={items} onSelect={onSelectHidden} />
        <SelectableList className="shared-list" items={items} onSelect={onSelectVisible} />
      </>,
    );

    fireEvent.click(screen.getAllByText('Beta')[1]);

    expect(onSelectVisible).toHaveBeenCalledWith('b');
    expect(onSelectHidden).not.toHaveBeenCalled();
  });

  it('gives each list its own radio ids and group name', () => {
    const { container } = render(
      <>
        <SelectableList className="shared-list" items={items} onSelect={vi.fn()} />
        <SelectableList className="shared-list" items={items} onSelect={vi.fn()} />
      </>,
    );
    const inputs = Array.from(container.querySelectorAll('input[type="radio"]'));
    expect(new Set(inputs.map((input) => input.id)).size).toBe(inputs.length);
    expect(new Set(inputs.map((input) => (input as HTMLInputElement).name)).size).toBe(2);
  });
});

describe('SelectableList scrolling to the selection', () => {
  afterEach(() => vi.restoreAllMocks());

  const many = Array.from({ length: 100 }, (_, index) => ({ id: `${index}`, value: `T${index}`, label: `Target ${index}` }));
  /** The element that scrolls. */
  const list = (container: HTMLElement) => container.querySelector('.manager__list') as HTMLElement;

  it('brings a row selected elsewhere into view, once', () => {
    vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(320);
    const { container, rerender } = render(<SelectableList items={many} selectedId="T0" onSelect={vi.fn()} />);
    expect(list(container).scrollTop).toBe(0);

    rerender(<SelectableList items={many} selectedId="T50" onSelect={vi.fn()} />);
    // The row is 32px tall and starts at 1600px: it ends up in the middle of the 320px list.
    expect(list(container).scrollTop).toBe(1456);

    // The user scrolls away, and new data for the same selection leaves the list alone.
    list(container).scrollTop = 0;
    rerender(<SelectableList items={[...many]} selectedId="T50" onSelect={vi.fn()} />);
    expect(list(container).scrollTop).toBe(0);
  });

  it('does not move for a row that is in view already', () => {
    vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(320);
    const { container, rerender } = render(<SelectableList items={many} onSelect={vi.fn()} />);
    rerender(<SelectableList items={many} selectedId="T4" onSelect={vi.fn()} />);
    expect(list(container).scrollTop).toBe(0);
  });
});
