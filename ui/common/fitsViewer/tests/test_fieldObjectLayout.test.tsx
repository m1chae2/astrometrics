/**
 * @file test_fieldObjectLayout.test.tsx
 * @description Tests for the galaxy, nebula and galaxy-group overlay: how an object turns and scales with the
 * picture, the small-ring rule, in-view by bounding box, label choice (objects first, largest first, stars
 * after), label placement on the four sides inside the view and off a neighbor's outline, the line from a
 * label to its outline, the label as a plain (non-button) element with its accessible
 * text, the count line and the Astrometry toggle wording.
 */
import React from 'react';
import { describe, expect, it } from 'vitest';
import { render } from '@testing-library/react';
import type { AstrometryOverlayObject, AstrometryOverlayStar } from '../../services/astronomyService';
import {
  chooseLabeledObjects, describeFieldObject, estimateObjectBadgeWidth, fieldObjectKey, findObjectUnderPointer, objectBadgeRect,
  objectBoxInView, objectLeaderLine, objectScreenEllipse, SMALL_OBJECT_RADIUS_PX, turnOverlayObject,
} from '../utils/fieldObjectLayout';
import { chooseLabeledStarIds, estimateBadgeWidth, labelBudgetForView } from '../utils/starOverlayLayout';
import type { StarScreenTransform } from '../utils/starOverlayLayout';
import { FieldObjectLabels } from '../FieldObjectLabels';
import { ASTROMETRY_TOGGLE_TOOLTIP, AstrometryToggle } from '../AstrometryToggle';
import { describeStarCounts } from '../hooks/useStackIdentification';

/** Builds an object with 100 by 40 pixels at pixel (201, 101) of a 400 by 300 picture. */
function makeObject(overrides: Partial<AstrometryOverlayObject> = {}): AstrometryOverlayObject {
  return {
    name: 'NGC 7331', simbadId: 'NGC  7331', kind: 'galaxy', x: 201, y: 101, majorAxisPx: 100, minorAxisPx: 40,
    angleDeg: 0, raDeg: 339.27, decDeg: 34.41, majorAxisArcmin: 10.5, minorAxisArcmin: 4.2, shapeAssumed: false,
    members: [], referenceWidth: 400, referenceHeight: 300, ...overrides,
  };
}

/** A view of 800 by 600 pixels with the picture shown at scale 1, from the corner. */
const VIEW: StarScreenTransform = { scaleX: 1, scaleY: 1, panX: 0, panY: 0, viewWidth: 800, viewHeight: 600 };

describe('turn and scale of an object', () => {
  it('keeps the center, angle and size with no turn', () => {
    expect(turnOverlayObject(makeObject({ angleDeg: 30 }), 400, 300, 0)).toEqual(makeObject({ angleDeg: 30 }));
  });

  it('turns the center and adds 90 degrees to the angle for a quarter turn', () => {
    const turned = turnOverlayObject(makeObject({ angleDeg: 30 }), 400, 300, 90);
    // Base (200, 100) from the corner goes to (300 - 100, 200) = (200, 200), given back 1-based.
    expect([turned.x, turned.y]).toEqual([201, 201]);
    expect(turned.angleDeg).toBe(120);
    expect([turned.referenceWidth, turned.referenceHeight]).toEqual([300, 400]);
    expect([turned.majorAxisPx, turned.minorAxisPx]).toEqual([100, 40]);
  });

  it('turns the center and wraps the angle for a three-quarter turn', () => {
    const turned = turnOverlayObject(makeObject({ angleDeg: 200 }), 400, 300, 270);
    // Base (200, 100) goes to (y, width - x) = (100, 200), given back 1-based.
    expect([turned.x, turned.y]).toEqual([101, 201]);
    expect(turned.angleDeg).toBe(110);
  });

  it('puts the ellipse on screen with the scale of each axis', () => {
    const ellipse = objectScreenEllipse(makeObject(), { ...VIEW, scaleX: 2, scaleY: 2, panX: 10, panY: 20 });
    expect([ellipse.x, ellipse.y]).toEqual([410, 220]);
    expect([ellipse.radiusX, ellipse.radiusY]).toEqual([100, 40]);
    expect(ellipse.rotationRad).toBeCloseTo(0);
    expect(ellipse.box).toEqual({ left: 310, right: 510, top: 180, bottom: 260 });
  });

  it('rotates the ellipse and its bounding box with the angle', () => {
    const ellipse = objectScreenEllipse(makeObject({ angleDeg: 90 }), VIEW);
    expect(ellipse.rotationRad).toBeCloseTo(Math.PI / 2);
    expect(ellipse.box.right - ellipse.box.left).toBeCloseTo(40);
    expect(ellipse.box.bottom - ellipse.box.top).toBeCloseTo(100);
  });
});

describe('small ring rule', () => {
  it('draws a ring when the semi-major axis is within 4 screen pixels', () => {
    const small = objectScreenEllipse(makeObject({ majorAxisPx: 8, minorAxisPx: 4 }), VIEW);
    expect(small.ring).toBe(true);
    expect(small.radiusX).toBe(SMALL_OBJECT_RADIUS_PX);
    expect(small.box.right - small.box.left).toBe(2 * SMALL_OBJECT_RADIUS_PX);
    expect(objectScreenEllipse(makeObject({ majorAxisPx: 9, minorAxisPx: 4 }), VIEW).ring).toBe(false);
  });
});

describe('objects in view and their labels', () => {
  it('counts an object as in view when its bounding box meets the viewport, not only its center', () => {
    // Center 20 pixels left of the view, half-width 50: the right part is in view.
    const partly = objectScreenEllipse(makeObject({ x: -19 }), VIEW);
    expect(partly.x).toBeLessThan(0);
    expect(objectBoxInView(partly.box, VIEW)).toBe(true);
    expect(objectBoxInView(objectScreenEllipse(makeObject({ x: -200 }), VIEW).box, VIEW)).toBe(false);
  });

  it('puts the label above the ellipse and keeps it inside the view on both axes', () => {
    const box = objectScreenEllipse(makeObject(), VIEW).box;
    const above = objectBadgeRect(box, 80, VIEW);
    expect(above.top + above.height).toBeLessThanOrEqual(box.top);
    const corner = objectBadgeRect({ left: -30, right: 20, top: -10, bottom: 30 }, 80, VIEW);
    expect([corner.left, corner.top]).toEqual([0, 0]);
    const farCorner = objectBadgeRect({ left: 780, right: 830, top: 590, bottom: 640 }, 80, VIEW);
    expect(farCorner.left + farCorner.width).toBeLessThanOrEqual(VIEW.viewWidth);
    expect(farCorner.top + farCorner.height).toBeLessThanOrEqual(VIEW.viewHeight);
  });

  it('labels the largest object first when the budget allows one', () => {
    const small = makeObject({ name: 'IC 1', simbadId: 'IC 1', majorAxisPx: 50, x: 601 });
    const large = makeObject({ name: 'M 31', simbadId: 'M 31', majorAxisPx: 300 });
    const choice = chooseLabeledObjects([small, large], VIEW, 1);
    expect([...choice.ids]).toEqual(['M 31']);
    expect(choice.boxes).toHaveLength(1);
  });

  it('tests only the badge for overlap, not the ellipse', () => {
    // The second ellipse lies inside the first one, but its badge is far away: both are labeled.
    const outer = makeObject({ name: 'Group', simbadId: 'G', kind: 'group', majorAxisPx: 400, minorAxisPx: 300 });
    const inner = makeObject({ name: 'NGC 1', simbadId: 'N1', majorAxisPx: 60, minorAxisPx: 30, y: 201 });
    expect(chooseLabeledObjects([outer, inner], VIEW).ids.size).toBe(2);
  });

  it('puts the label below, right or left when the side above is taken, and skips it only when all are', () => {
    const twins = [100, 90, 80, 70, 60].map((size) => makeObject({ name: `NGC ${size}`, simbadId: `N${size}`, majorAxisPx: size }));
    const choice = chooseLabeledObjects(twins, VIEW);
    expect([...choice.ids]).toEqual(['N100', 'N90', 'N80', 'N70']);
    const box = objectScreenEllipse(makeObject(), VIEW).box;
    expect(choice.placements.get('N100')?.badge).toEqual(objectBadgeRect(box, estimateObjectBadgeWidth(twins[0]), VIEW, 'above'));
    expect(choice.placements.get('N90')?.badge.top).toBeGreaterThanOrEqual(box.bottom);
  });

  it('places a label right and left level with the outline center', () => {
    const box = { left: 100, right: 200, top: 100, bottom: 140 };
    const right = objectBadgeRect(box, 80, VIEW, 'right');
    const left = objectBadgeRect(box, 80, VIEW, 'left');
    expect(right.left).toBeGreaterThanOrEqual(box.right);
    expect(left.left + left.width).toBeLessThanOrEqual(box.left);
    expect(right.top + right.height / 2).toBeCloseTo(120);
  });

  it("keeps a label off a neighbor's outline but not off the group that holds it", () => {
    // A neighbor's outline lies just above the small galaxy, where its label would go first.
    const neighbor = makeObject({ name: 'NGC 7318B', simbadId: 'N18B', majorAxisPx: 120, minorAxisPx: 40, y: 61 });
    const galaxy = makeObject({ name: 'NGC 7320', simbadId: 'N20', majorAxisPx: 60, minorAxisPx: 30, y: 121 });
    const group = makeObject({ name: 'Quintet', simbadId: 'G', kind: 'group', majorAxisPx: 400, minorAxisPx: 400 });
    const choice = chooseLabeledObjects([group, neighbor, galaxy], VIEW);
    const neighborBox = objectScreenEllipse(neighbor, VIEW).box;
    const badge = choice.placements.get('N20')?.badge as { left: number; top: number; width: number; height: number };
    const meets = badge.left < neighborBox.right && badge.left + badge.width > neighborBox.left
      && badge.top < neighborBox.bottom && badge.top + badge.height > neighborBox.top;
    expect(meets).toBe(false);
    expect(choice.ids.size).toBe(3);
  });

  it('draws a line from the outline to a label that does not touch it', () => {
    const ellipse = objectScreenEllipse(makeObject(), VIEW);
    // A badge well above the ellipse's top: the line starts on the outline at the top.
    const line = objectLeaderLine(ellipse, { left: 160, top: 20, width: 80, height: 22 });
    expect(line?.x1).toBeCloseTo(200);
    expect(line?.y1).toBeCloseTo(ellipse.y - ellipse.radiusY);
    expect([line?.x2, line?.y2]).toEqual([200, 42]);
    // A badge that touches the outline gets no line.
    expect(objectLeaderLine(ellipse, { left: 160, top: 57, width: 80, height: 22 })).toBeNull();
  });

  it('gives the stars what is left of the budget and keeps them off the object badges', () => {
    const object = makeObject();
    const choice = chooseLabeledObjects([object], VIEW);
    const stars = [
      { id: 'a', name: 'Vega', x: 201, y: 40, referenceWidth: 400, referenceHeight: 300 },
      { id: 'b', name: 'Altair', x: 701, y: 501, referenceWidth: 400, referenceHeight: 300 },
      { id: 'c', name: 'Deneb', x: 601, y: 301, referenceWidth: 400, referenceHeight: 300 },
    ] as AstrometryOverlayStar[];
    const budget = labelBudgetForView(VIEW) - choice.ids.size;
    const ids = chooseLabeledStarIds(stars, VIEW, estimateBadgeWidth, budget, () => false, choice.boxes);
    expect(ids.has('a')).toBe(false); // sits on the object's badge
    expect(ids.has('b') && ids.has('c')).toBe(true);
    // With no budget left only the selected star is labeled.
    const none = chooseLabeledStarIds(stars, VIEW, estimateBadgeWidth, 0, (star) => star.id === 'c');
    expect([...none]).toEqual(['c']);
  });

  it('finds the smallest object holding the pointer', () => {
    const big = makeObject({ name: 'Big', simbadId: 'B', majorAxisPx: 300, minorAxisPx: 300 });
    const small = makeObject({ name: 'Small', simbadId: 'S', majorAxisPx: 60, minorAxisPx: 30 });
    expect(findObjectUnderPointer([big, small], VIEW, 200, 100)?.name).toBe('Small');
    expect(findObjectUnderPointer([big, small], VIEW, 20, 20)).toBeNull();
    expect(findObjectUnderPointer([big, small], VIEW, 340, 100)?.name).toBe('Big');
  });
});

describe('object label element', () => {
  it('is not a button and says the name, kind and size', () => {
    const group = makeObject({
      name: "Stephan's Quintet", simbadId: 'NAME Stephan', kind: 'group', members: ['NGC 7317', 'NGC 7318A'],
    });
    const { container } = render(
      <svg><FieldObjectLabels objects={[group]} labels={chooseLabeledObjects([group], VIEW).placements} /></svg>
    );
    const label = container.querySelector('[data-object-key]') as Element;
    expect(label.getAttribute('role')).toBeNull();
    expect(label.getAttribute('tabindex')).toBeNull();
    expect(container.textContent).not.toContain('→');
    expect(label.getAttribute('aria-label')).toBe(
      "Stephan's Quintet, Galaxy group, 10.5′ × 4.2′, members: NGC 7317, NGC 7318A"
    );
    expect(label.querySelector('title')?.textContent).toBe(label.getAttribute('aria-label'));
    expect(label.querySelector('.fits-renderer__badge-bg--object')).not.toBeNull();
  });

  it('names galaxies and nebulae in plain words', () => {
    expect(describeFieldObject(makeObject())).toBe('NGC 7331, Galaxy, 10.5′ × 4.2′');
    expect(describeFieldObject(makeObject({ name: 'M 42', kind: 'nebula' }))).toBe('M 42, Nebula, 10.5′ × 4.2′');
  });

  it('draws only the labeled objects', () => {
    const { container } = render(
      <svg><FieldObjectLabels objects={[makeObject()]} labels={new Map()} /></svg>
    );
    expect(container.querySelector('[data-object-key]')).toBeNull();
  });
});

describe('Astrometry toggle and count line', () => {
  it('says star and galaxy names', () => {
    expect(ASTROMETRY_TOGGLE_TOOLTIP).toBe(
      'Show star and galaxy names. The key beside the title says what each color means: '
      + 'identified stars, stars with photometry or a spectrum, and galaxies and nebulae.'
    );
    const { getByRole, rerender } = render(<AstrometryToggle enabled={false} onChange={() => undefined} />);
    expect(getByRole('button').getAttribute('title')).toBe(ASTROMETRY_TOGGLE_TOOLTIP);
    rerender(<AstrometryToggle enabled onChange={() => undefined} />);
    expect(getByRole('button').getAttribute('title')).toBe('Hide star and galaxy names');
  });

  it('adds the galaxies and nebulae to the count line only when there are some', () => {
    expect(describeStarCounts(312, 48)).toBe('312 named stars, 48 with photometry');
    expect(describeStarCounts(312, 48, 0)).toBe('312 named stars, 48 with photometry');
    expect(describeStarCounts(312, 48, 3)).toBe('312 named stars, 48 with photometry, 3 galaxies and nebulae');
    expect(describeStarCounts(312, 48, 1)).toBe('312 named stars, 48 with photometry, 1 galaxy or nebula');
  });
});
