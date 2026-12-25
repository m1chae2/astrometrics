/**
 * @file temperatureHistory.ts
 * @description Keeps the temperatures of the camera and the focuser since the app was opened, for the graph on
 * the Camera panel. A hidden display is paused, so the reading runs here, apart from the panel: it starts the
 * first time the panel is drawn and goes on until the window closes. Nothing is saved.
 */

import { useEffect, useSyncExternalStore } from 'react';
import { fetchIndiDevices, fetchIndiProperties } from '../../common/services/telescope/deviceService';
import type { IndiPropertyData } from '../../common/types/indiTypes';
import { deviceNumber, findCooledCamera, focuserTemperature, type IndiDevice } from './useIndiDevices';

/** The time between two readings, in milliseconds. */
const SAMPLE_INTERVAL_MS = 30_000;

/** The most readings kept: a whole day. */
const MAXIMUM_SAMPLES = 2880;

/** One reading. A temperature that a device does not report is null. */
export interface TemperatureSample {
    /** Seconds since 1970. */
    time: number;
    cameraC: number | null;
    focuserC: number | null;
}

let samples: TemperatureSample[] = [];
let timer: ReturnType<typeof setInterval> | null = null;
const listeners = new Set<() => void>();

/**
 * Adds one reading. A reading with no temperature makes a gap, so the lines end there. Before the first
 * temperature there is no line to end, so it is left out.
 * @param sample The reading.
 */
export function addTemperatureSample(sample: TemperatureSample): void {
    if (samples.length === 0 && sample.cameraC === null && sample.focuserC === null) return;
    samples = [...samples, sample].slice(-MAXIMUM_SAMPLES);
    listeners.forEach((listener) => listener());
}

/** Reads the devices once and keeps their temperatures. */
async function readTemperatures(): Promise<void> {
    const names = await fetchIndiDevices();
    const devices: IndiDevice[] = await Promise.all(names.map(async (name) => ({
        name, properties: await fetchIndiProperties(name) as Record<string, IndiPropertyData>,
    })));
    // A disconnected device may still list its last temperature.
    const connected = devices.filter((device) => device.properties['CONNECTION']?.elements?.['CONNECT'] !== 'Off');
    addTemperatureSample({
        time: Date.now() / 1000,
        cameraC: deviceNumber(findCooledCamera(connected), 'CCD_TEMPERATURE', 'CCD_TEMPERATURE_VALUE'),
        focuserC: focuserTemperature(connected),
    });
}

/**
 * Gives the temperatures since the app was opened, and keeps the caller current.
 * @return The readings, oldest first.
 */
export function useTemperatureHistory(): TemperatureSample[] {
    useEffect(() => {
        if (timer !== null) return;
        void readTemperatures();
        timer = setInterval(() => { void readTemperatures(); }, SAMPLE_INTERVAL_MS);
    }, []);
    return useSyncExternalStore(
        (listener) => { listeners.add(listener); return () => listeners.delete(listener); },
        () => samples,
    );
}
