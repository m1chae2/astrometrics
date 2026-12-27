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

    it('draws nothing while the telescope is not connected', () => {
        expect(draw(90, false).stroke).not.toHaveBeenCalled();
    });
});
