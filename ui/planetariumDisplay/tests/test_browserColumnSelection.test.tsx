/**
 * @fileoverview Test that the Planetarium's star list marks only the picked star as selected, even when a
 * stale "pending" id (the target's own star, chosen as the list's default) is still held.
 */

import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { render } from '@testing-library/react';
import { PlanetariumBrowserColumn } from '../components/PlanetariumBrowserColumn';

const noop = (): void => undefined;
const list = (items: Array<{ id: string; value: string; label: string }>) => ({
  items, filterText: '', setFilterText: vi.fn(), isLoading: false, isError: false, retry: vi.fn(),
});

describe('PlanetariumBrowserColumn selection', () => {
  /** Mirach is the target's own star; BD+34 181 is the picked star. Only the picked row is checked. */
  it('marks one star row as selected', () => {
    const stars = list([
      { id: 'Mirach', value: 'Mirach', label: 'Mirach' },
      { id: 'BD+34 181', value: 'BD+34 181', label: 'BD+34 181' },
    ]);
    const ref = { current: null };
    const { container } = render(
      <PlanetariumBrowserColumn
        drill={{
          isDrilledIn: true, levelOnePaneRef: ref, levelTwoPaneRef: ref, backButtonRef: ref,
          setModeDrilledIn: noop, openLevelTwo: noop, isArrowKeyPick: () => false, runAfterSlide: noop,
          handleBackToLevelOne: noop, handleLevelOneKeyDown: noop, handleLevelTwoKeyDown: noop,
        }}
        targetBrowser={list([{ id: 'Mirach', value: 'Mirach', label: 'Mirach' }])}
        targetFilter={{ showOptions: [], showSelectedId: null, handleShowSelect: noop } as never}
        targetItems={[]}
        targetEmptyMessage=""
        filterPanel={undefined}
        canFilterByHorizon={false}
        isLiveTime
        highlightedIds={undefined}
        scopedTarget="Mirach"
        onSelectTarget={noop}
        isStarFilterActive={false}
        filteredStarList={stars}
        starList={stars}
        starListPaging={{ page: 1, setPage: noop, hasMore: false }}
        selectedId="BD+34 181"
        onSelectStar={noop}
      />,
    );
    const levelTwo = container.querySelector('.planetarium-display__drill-pane--level-two') as HTMLElement;
    const checked = Array.from(levelTwo.querySelectorAll<HTMLInputElement>('input[type="radio"]'))
      .filter((input) => input.checked).map((input) => input.value);
    expect(checked).toEqual(['BD+34 181']);
    expect(levelTwo.querySelectorAll('.selectable-list__item--selected, [aria-selected="true"]').length).toBeLessThanOrEqual(1);
  });
});
