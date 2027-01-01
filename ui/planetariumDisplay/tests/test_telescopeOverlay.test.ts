/**
 * @file test_telescopeOverlay.test.ts
 * @description Tests of the telescope marker: a reticle of fixed size when zoomed out, the
 * camera's field outline when zoomed in, and nothing without a connected telescope.
 */
import { describe, expect, it, vi } from 'vitest';
import { TelescopeOverlay } from '../layers/TelescopeOverlay';
import type { ProjectionContext } from '../layers/overlayTypes';

/** Draws the marker at a field of view and returns the calls made on the canvas. */
function draw(fov: number, connected = true) {
    const context = {
        save: vi.fn(), restore: vi.fn(), beginPath: vi.fn(), closePath: vi.fn(), stroke: vi.fn(),
        arc: vi.fn(), moveTo: vi.fn(), lineTo: vi.fn(),
    };
    new TelescopeOverlay().draw(context as unknown as CanvasRenderingContext2D, {
        width: 1000, height: 800, fov, showTelescope: true, telescopeConnected: connected,
        telescopeRa: 350, telescopeDec: 61, sensorFovWidthDeg: 2, sensorFovHeightDeg: 2,
        projectCoords: () => ({ x: 500, y: 400, visible: true, alt: 45 }),
    } as unknown as ProjectionContext);
    return context;
}

describe('TelescopeOverlay', () => {
    it('draws a reticle when the camera field would be too small to see', () => {
        expect(draw(90).arc).toHaveBeenCalledTimes(2);
    });

    it('outlines the camera field when zoomed in', () => {
        const context = draw(5);
        expect(context.arc).not.toHaveBeenCalled();
        expect(context.closePath).toHaveBeenCalledTimes(1);
    });

    it.each([0, 61, 89.5, 90, -90])('outlines a square field at declination %d, also at a pole', (dec) => {
        const corners: number[][] = [];
        const context = {
            save: vi.fn(), restore: vi.fn(), beginPath: vi.fn(), closePath: vi.fn(), stroke: vi.fn(),
            moveTo: (x: number, y: number) => corners.push([x, y]), lineTo: (x: number, y: number) => corners.push([x, y]),
        };
        // The sky as seen on a plane that touches it at the pointing position.
        const radians = Math.PI / 180;
        const projectCoords = (ra: number, d: number) => {
            const [a, b, b0] = [(ra - 30) * radians, d * radians, dec * radians];
            const depth = Math.sin(b0) * Math.sin(b) + Math.cos(b0) * Math.cos(b) * Math.cos(a);
            return {
                x: (Math.cos(b) * Math.sin(a)) / depth, visible: true, alt: 45,
                y: (Math.cos(b0) * Math.sin(b) - Math.sin(b0) * Math.cos(b) * Math.cos(a)) / depth,
            };
        };
        new TelescopeOverlay().draw(context as unknown as CanvasRenderingContext2D, {
            width: 1000, height: 800, fov: 5, showTelescope: true, telescopeConnected: true,
            telescopeRa: 30, telescopeDec: dec, sensorFovWidthDeg: 2, sensorFovHeightDeg: 2, projectCoords,
        } as unknown as ProjectionContext);

        const sides = corners.map(([x, y], index) => {
            const [nextX, nextY] = corners[(index + 1) % 4];
            return Math.hypot(nextX - x, nextY - y) / radians;
        });
        sides.forEach((side) => expect(side).toBeCloseTo(2, 6));
        const [[ax, ay], , [cx, cy]] = corners;
        expect(Math.hypot(cx - ax, cy - ay) / radians).toBeCloseTo(2 * Math.SQRT2, 6);
    });

    it('draws nothing while the telescope is not connected', () => {
        expect(draw(90, false).stroke).not.toHaveBeenCalled();
    });
});
