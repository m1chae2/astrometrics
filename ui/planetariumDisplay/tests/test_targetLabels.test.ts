/**
 * @fileoverview Tests of the Planetarium's target name labels: which targets get one, where it
 * goes, and that the overlay draws it with the Astrometry label's look.
 */

import { describe, expect, it, vi } from 'vitest';
import { chooseTargetLabels, badgeWidthForText, LABEL_TEXT_INSET_PX } from '../layers/targetLabels';
import type { LabelCandidate } from '../layers/targetLabels';
import { TargetOverlay } from '../layers/TargetOverlay';
import type { ProjectionContext } from '../layers/overlayTypes';

/**
 * Makes a ring candidate.
 * @param id The id and name.
 * @param x Screen x.
 * @param y Screen y.
 * @param radiusPx The ring radius.
 * @returns The candidate.
 */
function ring(id: string, x: number, y: number, radiusPx = 4): LabelCandidate {
  return { id, name: id, marker: { kind: 'ring', x, y, radiusPx } };
}

describe('chooseTargetLabels', () => {
  /** A lone target gets a badge above its marker, with no line because they nearly touch. */
  it('labels a target above its marker', () => {
    const [label] = chooseTargetLabels([ring('M 27', 200, 200)], 800, 600);
    expect(label.id).toBe('M 27');
    expect(label.badge.top + label.badge.height).toBeLessThanOrEqual(196);
  });

  /** Every shape gets a label; a target with no marker does not. */
  it('labels an ellipse and brackets, and nothing without a marker', () => {
    const labels = chooseTargetLabels([
      { id: 'a', name: 'a', marker: { kind: 'ellipse', x: 300, y: 300, semiMajorPx: 40, semiMinorPx: 20, rotationRad: 0.5 } },
      { id: 'b', name: 'b', marker: { kind: 'brackets', x: 100, y: 100, halfSizePx: 16, armPx: 4 } },
      { id: 'd', name: 'd', marker: { kind: 'none' } },
    ], 800, 600);
    expect(labels.map((label) => label.id)).toEqual(['a', 'b']);
  });

  /** The selected target keeps its name where only one fits, before larger ones and those named already. */
  it('names the selected target first', () => {
    const crowd = [ring('NGC 1', 200, 200, 9), { ...ring('Vega', 201, 200), isSelected: true }];
    const labels = chooseTargetLabels(crowd, 800, 600, new Map([['NGC 1', 'above' as const]]));
    expect(labels[0]).toMatchObject({ id: 'Vega', isSelected: true });
  });

  /** Two targets on top of each other do not get overlapping badges. */
  it('keeps badges apart', () => {
    const labels = chooseTargetLabels([ring('NGC 1', 200, 200), ring('NGC 2', 203, 200)], 800, 600);
    for (let i = 0; i < labels.length; i += 1) {
      for (let j = i + 1; j < labels.length; j += 1) {
        const a = labels[i].badge;
        const b = labels[j].badge;
        const apart = a.left + a.width <= b.left || b.left + b.width <= a.left || a.top + a.height <= b.top || b.top + b.height <= a.top;
        expect(apart).toBe(true);
      }
    }
  });

  /** A dense field is thinned to the viewer's cap, the largest objects first. */
  it('hides labels when too dense', () => {
    const crowd = Array.from({ length: 200 }, (_, index) => ring(`T${index}`, 10 + (index % 20) * 8, 10 + Math.floor(index / 20) * 8, 4 + (index === 150 ? 3 : 0)));
    const labels = chooseTargetLabels(crowd, 200, 100);
    expect(labels.length).toBeLessThan(10);
    expect(labels[0].id).toBe('T150');
  });

  /** A target off the map gets none. */
  it('skips targets off the map', () => {
    expect(chooseTargetLabels([ring('far', 5000, 5000)], 800, 600)).toEqual([]);
  });
});

describe('label stability while panning', () => {
  /** A small cluster of targets, shifted by a pan offset. */
  const field = (dx: number, dy = 0): LabelCandidate[] => [
    ring('A', 200 + dx, 200 + dy, 6), ring('B', 260 + dx, 215 + dy, 5), ring('C', 215 + dx, 232 + dy, 5), ring('D', 400 + dx, 100 + dy, 4),
  ];

  /**
   * Pans in small steps and returns what each frame placed.
   * @returns The labels of every frame.
   */
  function pan(): ReturnType<typeof chooseTargetLabels>[] {
    let previous = new Map<string, import('../../common/fitsViewer/utils/fieldObjectLayout').ObjectLabelSide>();
    const frames = [];
    for (let step = 0; step < 40; step += 1) {
      const labels = chooseTargetLabels(field(step * 0.37, step * 0.21), 800, 600, previous);
      previous = new Map(labels.map((label) => [label.id, label.side]));
      frames.push(labels);
    }
    return frames;
  }

  /** Small pan steps keep every label's side and visibility. */
  it('keeps sides and visibility', () => {
    const frames = pan();
    for (const frame of frames) {
      expect(frame.map((label) => `${label.id}:${label.side}`)).toEqual(frames[0].map((label) => `${label.id}:${label.side}`));
    }
  });

  /** Badges sit on whole pixels. */
  it('rounds badge positions', () => {
    for (const label of pan().flat()) {
      expect(Number.isInteger(label.badge.left)).toBe(true);
      expect(Number.isInteger(label.badge.top)).toBe(true);
    }
  });

  /** A label keeps its old side even when an earlier-tried side becomes free, and moves when its side is blocked. */
  it('moves a label only when its side is blocked', () => {
    const first = chooseTargetLabels([ring('A', 200, 200, 6)], 800, 600);
    expect(first[0].side).toBe('above');
    const kept = chooseTargetLabels([ring('A', 200, 200, 6)], 800, 600, new Map([['A', 'below' as const]]));
    expect(kept[0].side).toBe('below');
    const blocker = ring('Z', 200, 212, 20);
    const moved = chooseTargetLabels([blocker, ring('A', 200, 150, 6)], 800, 600, new Map([['Z', 'above' as const], ['A', 'below' as const]]));
    const label = moved.find((entry) => entry.id === 'A');
    expect(label?.side).not.toBe('below');
  });

  /** Equal-size targets are ranked by id whatever order they arrive in. */
  it('breaks ties by id', () => {
    const items = [ring('N3', 100, 100), ring('N1', 300, 100), ring('N2', 500, 100)];
    const forward = chooseTargetLabels(items, 800, 600).map((label) => label.id);
    const backward = chooseTargetLabels([...items].reverse(), 800, 600).map((label) => label.id);
    expect(forward).toEqual(['N1', 'N2', 'N3']);
    expect(backward).toEqual(forward);
  });

  /** A target that already has a label is not displaced by a larger newcomer under the cap. */
  it('keeps an existing label under the cap', () => {
    const crowd = Array.from({ length: 200 }, (_, index) => ring(`T${index}`, 10 + (index % 20) * 8, 10 + Math.floor(index / 20) * 8));
    const first = chooseTargetLabels(crowd, 200, 100);
    const previous = new Map(first.map((label) => [label.id, label.side]));
    const withBig = [...crowd, ring('BIG', 100, 50, 9)];
    const again = chooseTargetLabels(withBig, 200, 100, previous).map((label) => label.id);
    for (const label of first) expect(again).toContain(label.id);
  });
});

describe('TargetOverlay labels', () => {
  /** An unselected target is drawn with a rounded dark badge, a green edge and its name. */
  it('draws the name in the Astrometry label look', () => {
    const edges: string[] = [];
    const context = {
      save: vi.fn(), restore: vi.fn(), setLineDash: vi.fn(), beginPath: vi.fn(), arc: vi.fn(),
      moveTo: vi.fn(), lineTo: vi.fn(), ellipse: vi.fn(), rect: vi.fn(), fill: vi.fn(), fillText: vi.fn(), measureText: (text: string) => ({ width: text.length * 6 }),
      lineWidth: 1, strokeStyle: '', fillStyle: '', font: '',
      stroke: vi.fn(function (this: { strokeStyle: string }) { edges.push(this.strokeStyle); }),
    };
    const projectionContext = {
      width: 400, height: 300, fov: 4, showMyStars: true, selectedTargetId: '',
      projectCoords: () => ({ x: 200, y: 150, visible: true, alt: 45 }),
      targets: [{ id: 'M 27', commonName: 'Dumbbell Nebula', ra: 10, dec: 20 }],
    } as unknown as ProjectionContext;
    new TargetOverlay().draw(context as unknown as CanvasRenderingContext2D, projectionContext);
    expect(context.fillText).toHaveBeenCalledWith('M 27', expect.any(Number), expect.any(Number));
    expect(edges).toContain('#8ae234');
    expect(context.font).toContain('600');
  });

  /** The selected target has its label like the others. */
  it('labels the selected target too', () => {
    const context = {
      save: vi.fn(), restore: vi.fn(), setLineDash: vi.fn(), beginPath: vi.fn(), arc: vi.fn(),
      moveTo: vi.fn(), lineTo: vi.fn(), ellipse: vi.fn(), rect: vi.fn(), fill: vi.fn(), fillText: vi.fn(), measureText: (text: string) => ({ width: text.length * 6 }),
      stroke: vi.fn(), lineWidth: 1, strokeStyle: '',
    };
    const projectionContext = {
      width: 400, height: 300, fov: 4, showMyStars: true, selectedTargetId: 'M 27',
      projectCoords: () => ({ x: 200, y: 150, visible: true, alt: 45 }),
      targets: [{ id: 'M 27', ra: 10, dec: 20 }],
    } as unknown as ProjectionContext;
    new TargetOverlay().draw(context as unknown as CanvasRenderingContext2D, projectionContext);
    expect(context.fillText).toHaveBeenCalledTimes(1);
  });
});

describe('label width', () => {
  /** The badge is the measured text width plus the same inset on both sides, whatever the name length. */
  it('is the measured text width plus twice the inset', () => {
    const measure = (name: string) => name.length * 6.25;
    for (const name of ['M 27', 'Hercules Globular Cluster']) {
      const [label] = chooseTargetLabels([ring(name, 400, 300)], 800, 600, new Map(), measure);
      expect(label.badge.width).toBe(Math.round(measure(name) + 2 * LABEL_TEXT_INSET_PX));
    }
    expect(badgeWidthForText(100)).toBe(100 + 2 * LABEL_TEXT_INSET_PX);
  });

  /** A click inside a drawn badge finds its target; a click outside finds none. */
  it('lets the overlay find the label under a point', () => {
    const overlay = new TargetOverlay();
    const context = {
      save: vi.fn(), restore: vi.fn(), setLineDash: vi.fn(), beginPath: vi.fn(), moveTo: vi.fn(), lineTo: vi.fn(),
      stroke: vi.fn(), fill: vi.fn(), fillText: vi.fn(), arc: vi.fn(), ellipse: vi.fn(), rect: vi.fn(), roundRect: vi.fn(),
      measureText: (text: string) => ({ width: text.length * 6 }),
    } as unknown as CanvasRenderingContext2D;
    overlay.draw(context, {
      showMyStars: true, width: 800, height: 600, fov: 2, selectedTargetId: '', stackPictures: undefined,
      targets: [{ id: 'M 27', commonName: 'Dumbbell Nebula', ra: 10, dec: 10, majorAxisArcmin: 8 }],
      projectCoords: () => ({ x: 400, y: 300, visible: true }),
    } as unknown as ProjectionContext);
    const [placed] = (overlay as unknown as { placedLabels: Array<{ badge: { left: number; top: number; width: number; height: number } }> }).placedLabels;
    expect(placed).toBeDefined();
    expect(overlay.findLabelAt(placed.badge.left + 2, placed.badge.top + 2)).toBe('M 27');
    expect(overlay.findLabelAt(placed.badge.left + placed.badge.width + 20, placed.badge.top)).toBeNull();
    expect(placed.badge.width).toBe(Math.round('M 27'.length * 6 + 2 * LABEL_TEXT_INSET_PX));
  });
});
