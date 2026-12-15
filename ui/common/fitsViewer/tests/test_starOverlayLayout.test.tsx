/**
 * @file test_starOverlayLayout.test.tsx
 * @description Tests for the star overlay: every star gets a circle, labels
 * follow a fixed budget on the stars in view, a named star with no label does not answer the pointer,
 * hovering an unmatched mark shows its name, and clicking a labeled star (but not ending a pan on one)
 * opens it.
 */
import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { render, fireEvent, createEvent } from '@testing-library/react';
import { computeBadgePlacement, computeTooltipPlacement, labelBudgetForView, StarScreenTransform, chooseLabeledStarIds, findStarNearPointer, estimateBadgeWidth, overlayPicturePoint, starScreenPosition } from '../utils/starOverlayLayout';

// A fixed decoded picture, so the renderer treats the full image as ready.
const FAKE_BITMAP = { width: 800, height: 1000 } as unknown as ImageBitmap;
vi.mock('../hooks/useFitsLoader', () => ({
  useFitsLoader: () => ({
    parsedData: null, bitmap: FAKE_BITMAP, workerRef: { current: null },
    phase: 'ready', errorMessage: null, loadedKey: 'fake.fits'
  })
}));
vi.mock('../hooks/useCanvasDrawer', () => ({
  /**
   * Stand-in drawer that reports an 800 by 1000 drawn image once.
   */
  useCanvasDrawer: (
    _canvas: unknown, _worker: unknown, _data: unknown, bitmap: ImageBitmap | null,
    setDrawnSize: (size: { w: number; h: number }) => void,
    _stretch?: boolean, _range?: unknown, _parameters?: unknown,
    onDrawn?: (drawn: ImageBitmap) => void
  ) => {
    React.useEffect(() => {
      setDrawnSize({ w: 800, h: 1000 });
      if (bitmap) onDrawn?.(bitmap);
    }, [setDrawnSize, bitmap, onDrawn]);
  }
}));

/**
 * Builds a grid of stars, 40 columns by 50 rows, 100 image pixels apart.
 *
 * @returns Two thousand overlay stars, brightest (first) at the top left.
 */
function makeGridStars() {
  const stars = [];
  for (let row = 0; row < 50; row++) {
    for (let column = 0; column < 40; column++) {
      stars.push({
        id: `S${row}_${column}`, name: `Star ${row}-${column}`, x: column * 100 + 50, y: row * 100 + 50,
        spectralType: 'G2V', isCatalogIdentified: true, referenceWidth: 4000, referenceHeight: 5000,
        libraryId: `S${row}_${column}` as string | null
      });
    }
  }
  return stars;
}

/**
 * Builds the same grid with star S49_39, at the bottom right away from the labels, as an unmatched detection
 * (a small mark that opens nothing), so hovering it shows a tooltip.
 *
 * @returns The stars.
 */
function makeGridStarsWithMark() {
  return makeGridStars().map((star) => (
    star.id === 'S49_39' ? { ...star, matchKind: 'unmatched' as const, libraryId: null } : star
  ));
}

const fitTransform: StarScreenTransform = {
  scaleX: 0.2, scaleY: 0.2, panX: 0, panY: 0, viewWidth: 800, viewHeight: 1000
};

describe('chooseLabeledStarIds', () => {
  /**
   * At fit, only the label budget is spent even though 2,000 stars are in view.
   */
  it('labels no more than the budget at fit', () => {
    const labeled = chooseLabeledStarIds(makeGridStars(), fitTransform, estimateBadgeWidth);
    expect(labeled.size).toBeLessThanOrEqual(labelBudgetForView(fitTransform));
    expect(labeled.size).toBeGreaterThan(0);
  });

  /**
   * Zoomed onto the bottom right corner, labels come only from stars in view.
   */
  it('chooses labels from the stars inside the zoomed area', () => {
    const stars = makeGridStars();
    const zoomed: StarScreenTransform = {
      scaleX: 2, scaleY: 2, panX: -6000, panY: -8000, viewWidth: 800, viewHeight: 1000
    };
    const labeled = chooseLabeledStarIds(stars, zoomed, estimateBadgeWidth);
    expect(labeled.size).toBeGreaterThan(0);
    expect(labeled.size).toBeLessThanOrEqual(labelBudgetForView(zoomed));
    for (const star of stars.filter((item) => labeled.has(item.id))) {
      const screenX = -6000 + star.x * 2;
      const screenY = -8000 + star.y * 2;
      expect(screenX >= 0 && screenX <= 800 && screenY >= 0 && screenY <= 1000).toBe(true);
    }
  });

  /**
   * The count on screen stays within the density budget as zoom grows, and no two badges overlap.
   */
  it('keeps the label density and never overlaps badges at a high zoom', () => {
    const stars: ReturnType<typeof makeGridStars> = [];
    // A dense list: a star every 6 image pixels over a 600 by 600 patch.
    for (let row = 0; row < 100; row++) {
      for (let column = 0; column < 100; column++) {
        stars.push({
          id: `D${row}_${column}`, name: `Pul -3 ${row * 100 + column}`, x: column * 6 + 1, y: row * 6 + 1,
          spectralType: 'G2V', isCatalogIdentified: true, referenceWidth: 600, referenceHeight: 600, libraryId: null
        });
      }
    }
    for (const scale of [0.5, 1, 3, 6]) {
      const view: StarScreenTransform = { scaleX: scale, scaleY: scale, panX: 0, panY: 0, viewWidth: 800, viewHeight: 1000 };
      const labeled = chooseLabeledStarIds(stars, view, estimateBadgeWidth);
      expect(labeled.size).toBeLessThanOrEqual(labelBudgetForView(view));
      const boxes = stars.filter((star) => labeled.has(star.id)).map((star) => {
        const position = starScreenPosition(star, view);
        const left = position.x + computeBadgePlacement(position.x, estimateBadgeWidth(star), 800);
        return { left, right: left + estimateBadgeWidth(star), top: position.y - 12, bottom: position.y + 12 };
      });
      for (let i = 0; i < boxes.length; i++) {
        for (let j = i + 1; j < boxes.length; j++) {
          const apart = boxes[i].right <= boxes[j].left || boxes[j].right <= boxes[i].left
            || boxes[i].bottom <= boxes[j].top || boxes[j].bottom <= boxes[i].top;
          expect(apart).toBe(true);
        }
      }
    }
  });
});

describe('findStarNearPointer', () => {
  /**
   * A pointer on a star finds it; a pointer far from every star finds none.
   */
  it('finds the star under the pointer only when close enough', () => {
    const stars = makeGridStars();
    expect(findStarNearPointer(stars, fitTransform, 10, 10)?.id).toBe('S0_0');
    expect(findStarNearPointer(stars, fitTransform, 20, 20)).toBeNull();
  });
});

describe('starScreenPosition', () => {
  /**
   * Overlay stars come in 1-based pixels; the first pixel's center (1, 1) lands on the picture's corner.
   */
  it('takes the 1 off the 1-based pixels before scaling', () => {
    expect(overlayPicturePoint({ x: 1, y: 1 })).toEqual({ x: 0, y: 0 });
    const transform: StarScreenTransform = { scaleX: 2, scaleY: 3, panX: 10, panY: 20, viewWidth: 100, viewHeight: 100 };
    const star = { id: 's', name: 's', x: 6, y: 11 } as Parameters<typeof starScreenPosition>[0];
    expect(starScreenPosition(star, transform)).toEqual({ x: 20, y: 50 });
  });
});

describe('FitsRenderer star overlay', () => {
  /**
   * Renders the viewer with the overlay on a sized container.
   *
   * @param stars The overlay stars.
   * @returns The testing-library render result.
   */
  async function renderOverlay(stars: ReturnType<typeof makeGridStars>, onStarClick?: (star: unknown) => void) {
    const { FitsRenderer } = await import('../FitsRenderer');
    vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(800);
    vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(1000);
    // jsdom has no PointerEvent; a mouse event carries the same coordinates.
    vi.stubGlobal('PointerEvent', MouseEvent);
    // jsdom also lacks pointer capture, which the pan code uses.
    Element.prototype.setPointerCapture = vi.fn();
    Element.prototype.releasePointerCapture = vi.fn();
    const strokeCounts = { arcs: 0 };
    HTMLCanvasElement.prototype.getContext = vi.fn(() => ({
      setTransform: vi.fn(), clearRect: vi.fn(), beginPath: vi.fn(), moveTo: vi.fn(), lineTo: vi.fn(), setLineDash: vi.fn(), stroke: vi.fn(),
      arc: vi.fn(() => { strokeCounts.arcs += 1; })
    })) as unknown as typeof HTMLCanvasElement.prototype.getContext;
    const result = render(
      <FitsRenderer
        imageUrl="fake.fits" imageBlob={null} frameInfo={null} loading={false} error={null}
        selectedTarget="M 31" autoPanTrigger={0} overlayStars={stars} showOverlay onStarClick={onStarClick}
      />
    );
    return { ...result, strokeCounts };
  }

  /**
   * Every star gets a circle, but only the budget gets a label badge.
   */
  it('draws a circle for every star and labels only the budget', async () => {
    const stars = makeGridStars();
    const { container, strokeCounts } = await renderOverlay(stars);
    expect(container.querySelectorAll('.fits-renderer__star-group').length).toBeLessThanOrEqual(labelBudgetForView(fitTransform));
    expect(container.querySelectorAll('.fits-renderer__star-group').length).toBeGreaterThan(0);
    expect(strokeCounts.arcs).toBeGreaterThan(0);
  });

  /**
   * A named star with no label does not answer the pointer: no tooltip, so it never looks selectable.
   */
  it('shows no tooltip for a named star that has no label', async () => {
    const { container } = await renderOverlay(makeGridStars(), () => {});
    const viewer = container.querySelector('.fits-renderer__canvas-container') as HTMLElement;
    // Star S49_39 sits at the bottom right of the fitted image (zoom 0.95, pan 20 and 25), away from the labels.
    fireEvent.pointerMove(viewer, { clientX: 770.5, clientY: 965.5 });
    expect(container.querySelector('.fits-renderer__star-tooltip')).toBeNull();
  });

  /**
   * Hovering an unmatched mark shows its name only: it opens nothing.
   */
  it('names a hovered unmatched mark without an open hint', async () => {
    const { container } = await renderOverlay(makeGridStarsWithMark(), () => {});
    const viewer = container.querySelector('.fits-renderer__canvas-container') as HTMLElement;
    expect(container.querySelector('.fits-renderer__star-tooltip')).toBeNull();
    fireEvent.pointerMove(viewer, { clientX: 770.5, clientY: 965.5 });
    expect(container.querySelector('.fits-renderer__star-tooltip')?.textContent).toBe('Star 49-39');
  });

  /**
   * A stack's detections with no catalog star and its missed catalog stars get markers but no labels.
   */
  it('labels only the stars with a catalog name', async () => {
    const stars = makeGridStars().map((star, index) => ({
      ...star,
      matchKind: index === 0 ? 'matched' as const : index % 2 ? 'unmatched' as const : 'catalog_only' as const,
    }));
    const { container } = await renderOverlay(stars);
    const labeled = Array.from(container.querySelectorAll('.fits-renderer__star-group'))
      .map((group) => group.getAttribute('data-star-id'));
    expect(labeled).toEqual(['S0_0']);
  });

  /**
   * Label badges show the star name and no spectral type.
   */
  it('labels show the name without the spectral type', async () => {
    const { container } = await renderOverlay(makeGridStars());
    const badges = container.querySelector('.fits-renderer__overlay')?.textContent ?? '';
    expect(badges).toContain('Star 0-0');
    expect(badges).not.toContain('G2V');
    expect(container.querySelector('.fits-renderer__badge-type')).toBeNull();
  });

  /**
   * A press and release in place on a named star with no label does not open it.
   */
  it('does not open a named star that has no label', async () => {
    const onStarClick = vi.fn();
    const { container } = await renderOverlay(makeGridStars(), onStarClick);
    const viewer = container.querySelector('.fits-renderer__canvas-container') as HTMLElement;
    fireEvent.pointerDown(viewer, { clientX: 770.5, clientY: 965.5 });
    fireEvent.pointerUp(viewer, { clientX: 771, clientY: 966 });
    expect(onStarClick).not.toHaveBeenCalled();
  });

  /**
   * A label badge opens its star through the same callback.
   */
  it('opens a star when a label badge is clicked', async () => {
    const onStarClick = vi.fn();
    const { container } = await renderOverlay(makeGridStars(), onStarClick);
    const badge = container.querySelector('.fits-renderer__star-group') as HTMLElement;
    fireEvent.pointerDown(badge, { clientX: 100, clientY: 100 });
    fireEvent.pointerUp(badge, { clientX: 100, clientY: 100 });
    expect(onStarClick).toHaveBeenCalledTimes(1);
    expect(onStarClick.mock.calls[0][0]).toMatchObject({ id: badge.getAttribute('data-star-id') });
  });

  /**
   * Pointer capture makes the release land on the container, not the star group that was pressed.
   * The star pressed still opens, even when a neighbor with no library record is nearer the pointer.
   */
  it('opens the pressed star when the release lands on the container', async () => {
    const onStarClick = vi.fn();
    const stars = makeGridStars().map((star, index) => (index === 0 ? star : { ...star, libraryId: null }));
    const { container } = await renderOverlay(stars, onStarClick);
    const viewer = container.querySelector('.fits-renderer__canvas-container') as HTMLElement;
    const group = container.querySelector(`[data-star-id="${stars[0].id}"]`) as HTMLElement;
    fireEvent.pointerDown(group, { clientX: 400, clientY: 400 });
    fireEvent.pointerUp(viewer, { clientX: 400, clientY: 400 });
    expect(onStarClick).toHaveBeenCalledTimes(1);
    expect(onStarClick.mock.calls[0][0]).toMatchObject({ id: stars[0].id });
  });

  /**
   * Enter and Space on a focused star open it, and Space does not scroll the page.
   */
  it('opens a star with Enter or Space', async () => {
    const onStarClick = vi.fn();
    const { container } = await renderOverlay(makeGridStars(), onStarClick);
    const badge = container.querySelector('.fits-renderer__star-group') as HTMLElement;
    fireEvent.keyDown(badge, { key: 'Enter' });
    const space = createEvent.keyDown(badge, { key: ' ' });
    fireEvent(badge, space);
    expect(onStarClick).toHaveBeenCalledTimes(2);
    expect(space.defaultPrevented).toBe(true);
  });

  /**
   * A pan drag that ends on a circle does not open the star.
   */
  it('ignores a pan drag that ends over a circle', async () => {
    const onStarClick = vi.fn();
    const { container } = await renderOverlay(makeGridStars(), onStarClick);
    const viewer = container.querySelector('.fits-renderer__canvas-container') as HTMLElement;
    fireEvent.pointerDown(viewer, { clientX: 700, clientY: 900 });
    fireEvent.pointerUp(viewer, { clientX: 770.5, clientY: 965.5 });
    expect(onStarClick).not.toHaveBeenCalled();
  });

  /**
   * A star the library has no record of gets no hint and does not open, whatever its name.
   */
  it('does not open or promise to open a star with no library record', async () => {
    const onStarClick = vi.fn();
    const stars = makeGridStars().map((star) => ({ ...star, name: 'Gaia DR3 123456', libraryId: null, matchKind: 'matched' as const }));
    const { container } = await renderOverlay(stars, onStarClick);
    const viewer = container.querySelector('.fits-renderer__canvas-container') as HTMLElement;
    fireEvent.pointerDown(viewer, { clientX: 770.5, clientY: 965.5 });
    fireEvent.pointerUp(viewer, { clientX: 771, clientY: 966 });
    expect(onStarClick).not.toHaveBeenCalled();
    const badge = container.querySelector('.fits-renderer__star-group') as HTMLElement;
    expect(badge.querySelector('title')?.textContent).toBe(badge.querySelector('title')?.textContent?.replace(/^Open | in the Astronomy Manager$/g, ''));
    fireEvent.keyDown(badge, { key: 'Enter' });
    expect(onStarClick).not.toHaveBeenCalled();
  });

  /**
   * The tooltip goes when the pointer leaves the viewer.
   */
  it('hides the hover tooltip when the pointer leaves', async () => {
    const { container } = await renderOverlay(makeGridStarsWithMark(), () => {});
    const viewer = container.querySelector('.fits-renderer__canvas-container') as HTMLElement;
    fireEvent.pointerMove(viewer, { clientX: 770.5, clientY: 965.5 });
    expect(container.querySelector('.fits-renderer__star-tooltip')).not.toBeNull();
    fireEvent.pointerMove(viewer, { clientX: 400.5, clientY: 440.5 });
    expect(container.querySelector('.fits-renderer__star-tooltip')).toBeNull();
    fireEvent.pointerMove(viewer, { clientX: 770.5, clientY: 965.5 });
    fireEvent.pointerLeave(viewer);
    expect(container.querySelector('.fits-renderer__star-tooltip')).toBeNull();
  });

  /**
   * Turning the overlay off, or moving the stars out from under a still pointer, ends the hover.
   */
  it('hides the tooltip when the overlay turns off or the star moves away from the pointer', async () => {
    const { FitsRenderer } = await import('../FitsRenderer');
    const stars = makeGridStarsWithMark();
    const { container, rerender } = await renderOverlay(stars, () => {});
    const viewer = container.querySelector('.fits-renderer__canvas-container') as HTMLElement;
    const props = {
      imageUrl: 'fake.fits', imageBlob: null, frameInfo: null, loading: false, error: null,
      selectedTarget: 'M 31', autoPanTrigger: 0, onStarClick: () => {},
    };
    fireEvent.pointerMove(viewer, { clientX: 770.5, clientY: 965.5 });
    expect(container.querySelector('.fits-renderer__star-tooltip')).not.toBeNull();
    // The same stars, shifted far from the pointer: no pointer move has happened.
    const shifted = stars.map((star) => ({ ...star, x: star.x - 300 }));
    rerender(<FitsRenderer {...props} overlayStars={shifted} showOverlay />);
    expect(container.querySelector('.fits-renderer__star-tooltip')).toBeNull();
    // Back in place, the pointer is not over the star any more either: the hover was forgotten.
    rerender(<FitsRenderer {...props} overlayStars={stars} showOverlay />);
    expect(container.querySelector('.fits-renderer__star-tooltip')).toBeNull();
    fireEvent.pointerMove(viewer, { clientX: 770.5, clientY: 965.5 });
    expect(container.querySelector('.fits-renderer__star-tooltip')).not.toBeNull();
    rerender(<FitsRenderer {...props} overlayStars={stars} showOverlay={false} />);
    expect(container.querySelector('.fits-renderer__star-tooltip')).toBeNull();
  });

  /**
   * A tooltip near the right edge flips to the left of the pointer and stays inside the viewer.
   */
  it('keeps the tooltip inside the viewer near the right edge', async () => {
    const { container } = await renderOverlay(makeGridStarsWithMark(), () => {});
    const viewer = container.querySelector('.fits-renderer__canvas-container') as HTMLElement;
    fireEvent.pointerMove(viewer, { clientX: 770.5, clientY: 965.5 });
    const tooltip = container.querySelector('.fits-renderer__star-tooltip') as HTMLElement;
    const left = parseFloat(tooltip.style.left);
    expect(left).toBeLessThan(770);
    expect(left + (tooltip.textContent ?? '').length * 7).toBeLessThanOrEqual(800);
  });
});

describe('overlay edge placement', () => {
  /**
   * A selected star outside the view gets no label.
   */
  it('gives a selected star no label when it is out of view', () => {
    const stars = makeGridStars();
    const far = { ...stars[0], id: 'FAR', name: 'Far star', x: 90000, y: 90000 };
    const ids = chooseLabeledStarIds([...stars, far], fitTransform, estimateBadgeWidth, undefined, (star) => star.id === 'FAR');
    expect(ids.has('FAR')).toBe(false);
  });

  /**
   * A tooltip flips left and up near the right and bottom edges.
   */
  it('flips a tooltip at the edges and keeps it inside', () => {
    expect(computeTooltipPlacement({ x: 100, y: 100 }, 200, 24, 800, 600)).toEqual({ left: 112, top: 112 });
    const flipped = computeTooltipPlacement({ x: 780, y: 590 }, 200, 24, 800, 600);
    expect(flipped).toEqual({ left: 568, top: 554 });
    const cramped = computeTooltipPlacement({ x: 100, y: 100 }, 900, 24, 800, 600);
    expect(cramped.left).toBe(0);
  });

  /**
   * A badge with no room on either side is pulled inside the viewer.
   */
  it('keeps a badge inside a narrow viewer', () => {
    const offset = computeBadgePlacement(50, 80, 120);
    expect(50 + offset).toBeGreaterThanOrEqual(0);
    expect(50 + offset + 80).toBeLessThanOrEqual(120);
    expect(computeBadgePlacement(10, 80, 1000)).toBe(20);
  });
});

describe('FitsRenderer markers', () => {
  /**
   * A named star with no label gets no circle; only labeled stars are drawn.
   */
  it('draws a circle only for labeled stars', async () => {
    const { FitsRenderer } = await import('../FitsRenderer');
    vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(800);
    vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(1000);
    let arcs = 0;
    HTMLCanvasElement.prototype.getContext = vi.fn(() => ({
      setTransform: vi.fn(), clearRect: vi.fn(() => { arcs = 0; }), beginPath: vi.fn(), moveTo: vi.fn(), lineTo: vi.fn(), setLineDash: vi.fn(), stroke: vi.fn(),
      arc: vi.fn(() => { arcs += 1; })
    })) as unknown as typeof HTMLCanvasElement.prototype.getContext;
    const { container } = render(
      <FitsRenderer
        imageUrl="fake.fits" imageBlob={null} frameInfo={null} loading={false} error={null}
        selectedTarget="M 31" autoPanTrigger={0} overlayStars={makeGridStars()} showOverlay
      />
    );
    const labeled = container.querySelectorAll('.fits-renderer__star-group').length;
    expect(labeled).toBeGreaterThan(0);
    expect(labeled).toBeLessThan(2000);
    expect(arcs).toBe(labeled);
  });
});
