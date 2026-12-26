/**
 * @file temperatureHistory.ts
 * @description Keeps the temperatures of the camera and the focuser since the app was opened, for the graph on
 * the Camera panel. A hidden display is paused, so the reading runs here, apart from the panel: it starts the
 * first time the panel is drawn and goes on until the window closes. Nothing is saved.
 */

import { useEffect, useSyncExternalStore } from 'react';
import { useQueryClient, type QueryClient } from '@tanstack/react-query';
import {
    deviceNumber, findCooledCamera, focuserTemperature, indiNamesQuery, indiPropertiesQuery, type IndiDevice,
} from './useIndiDevices';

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

/** A reading this young, in milliseconds, is used as it is rather than read again. */
const FRESH_READING_MS = 5000;

/**
 * Keeps the temperatures of one reading of the devices, shared with the panels that show them.
 * @param client The app's query client.
 */
async function readTemperatures(client: QueryClient): Promise<void> {
    const names = await client.fetchQuery({ ...indiNamesQuery(), staleTime: FRESH_READING_MS });
    const devices: IndiDevice[] = await Promise.all(names.map(async (name) => ({
        name, properties: await client.fetchQuery({ ...indiPropertiesQuery(name), staleTime: FRESH_READING_MS }),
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
    const client = useQueryClient();
    useEffect(() => {
        if (timer !== null) return;
        void readTemperatures(client);
        timer = setInterval(() => { void readTemperatures(client); }, SAMPLE_INTERVAL_MS);
    }, [client]);
    return useSyncExternalStore(
        (listener) => { listeners.add(listener); return () => listeners.delete(listener); },
        () => samples,
    );
}
