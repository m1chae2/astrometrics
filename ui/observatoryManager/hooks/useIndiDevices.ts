/**
 * @file useIndiDevices.ts
 * @description The telescope's devices with their settings, read once for every panel that shows them,
 * and what those settings say about a device: whether it is connected or has a fault, and its cooling.
 */

import { useQueries, useQuery, type QueryClient } from '@tanstack/react-query';
import type { StatusChipStatus } from '../../common/components/StatusChip';
import { useIsDisplayActive } from '../../common/context/DisplayActiveContext';
import { useWindowVisible } from '../../common/hooks/useWindowVisible';
import { fetchIndiDevices, fetchIndiProperties, setIndiProperty } from '../../common/services/telescope/deviceService';
import { PENDING_ACTION_TIMEOUT_MS } from '../../common/components/Button';
import { emitToast } from '../../common/utils/emitToast';
import type { IndiPropertyData } from '../../common/types/indiTypes';

/** The query key of the devices. The settings of each are under it, so one invalidation reads them all again. */
export const INDI_DEVICES_QUERY_KEY = ['indiDevices'] as const;

/** How often the devices are read while the screen is shown, in milliseconds. */
const DEVICES_POLL_INTERVAL_MS = 5000;

/** One device and its settings, by name. */
export interface IndiDevice {
    name: string;
    properties: Record<string, IndiPropertyData>;
}

/** The query of the devices' names, shared by everything that reads them. */
export const indiNamesQuery = () => ({ queryKey: INDI_DEVICES_QUERY_KEY, queryFn: fetchIndiDevices });

/**
 * The query of one device's settings, shared by everything that reads them.
 * @param name The device.
 * @return Its key and its read.
 */
export const indiPropertiesQuery = (name: string) => ({
    queryKey: [...INDI_DEVICES_QUERY_KEY, 'properties', name],
    queryFn: async () => await fetchIndiProperties(name) as Record<string, IndiPropertyData>,
});

/**
 * Tells whether the screen is shown, so that it is worth reading the devices.
 * @return True while it is.
 */
function useIsShown(): boolean {
    const displayActive = useIsDisplayActive();
    const windowVisible = useWindowVisible();
    return displayActive && windowVisible;
}

/**
 * Reads the devices and keeps them current while the screen is shown.
 * @return The devices, or undefined until the first read, and whether that read is still under way.
 */
export function useIndiDevices(): { data: IndiDevice[] | undefined; isPending: boolean } {
    const isActive = useIsShown();
    const poll = { enabled: isActive, refetchInterval: isActive ? DEVICES_POLL_INTERVAL_MS : false as const };
    const { data: names, isPending: namesPending } = useQuery({ ...indiNamesQuery(), ...poll });
    return useQueries({
        queries: (names ?? []).map((name) => ({ ...indiPropertiesQuery(name), ...poll })),
        combine: (results) => {
            const isPending = namesPending || results.some((result) => result.isPending);
            return {
                data: isPending ? undefined : (names ?? []).map((name, index) => ({
                    name, properties: results[index]!.data!,
                })),
                isPending,
            };
        },
    });
}

/**
 * Reads the settings of one device, more often than the list does: the device picked for a closer look.
 * @param name The device, or "" for none.
 * @param intervalMs How often to read it while the screen is shown.
 * @return Its settings, empty until read.
 */
export function useIndiProperties(name: string, intervalMs: number): Record<string, IndiPropertyData> {
    const isActive = useIsShown() && name !== '';
    const { data } = useQuery({
        ...indiPropertiesQuery(name), enabled: isActive, refetchInterval: isActive ? intervalMs : false,
    });
    return name ? data ?? NO_PROPERTIES : NO_PROPERTIES;
}

/** The settings of a device not read yet. */
const NO_PROPERTIES: Record<string, IndiPropertyData> = {};

/**
 * Says how a device is doing.
 * @param device The device.
 * @return The word and the chip look: a device is disconnected, has a setting in alarm, or is connected.
 */
export function deviceHealth(device: IndiDevice): { word: string; chip: StatusChipStatus } {
    if (device.properties['CONNECTION']?.elements?.['CONNECT'] !== 'On') return { word: 'Disconnected', chip: 'neutral' };
    const hasFault = Object.values(device.properties).some((property) => property['state'] === 'Alert');
    return hasFault ? { word: 'Fault', chip: 'warning' } : { word: 'Connected', chip: 'ok' };
}

/**
 * Reads a number from a device's settings.
 * @param device The device.
 * @param property The setting's name.
 * @param element The value's name in it. The first value when left out.
 * @return The number, or null when the device does not report it.
 */
export function deviceNumber(device: IndiDevice | undefined, property: string, element?: string): number | null {
    const elements = device?.properties[property]?.elements;
    if (!elements) return null;
    const value = element === undefined ? Object.values(elements)[0] : elements[element];
    return typeof value === 'number' ? value : null;
}

/**
 * Finds the camera that can be cooled. With more than one, it is the one with the most pixels, which is how
 * the main camera is told from the guide camera.
 * @param devices The devices.
 * @return The camera, or undefined when none has a cooler.
 */
export function findCooledCamera(devices: IndiDevice[]): IndiDevice | undefined {
    const pixels = (device: IndiDevice) =>
        (deviceNumber(device, 'CCD_INFO', 'CCD_MAX_X') ?? 0) * (deviceNumber(device, 'CCD_INFO', 'CCD_MAX_Y') ?? 0);
    return devices
        .filter((device) => device.properties['CCD_COOLER'] && device.properties['CCD_TEMPERATURE'])
        .sort((first, second) => pixels(second) - pixels(first))[0];
}

/**
 * Reads the temperature of the focuser.
 * @param devices The devices.
 * @return The temperature in degrees Celsius, or null when no focuser has a sensor.
 */
export function focuserTemperature(devices: IndiDevice[]): number | null {
    return devices.map((device) => deviceNumber(device, 'FOCUS_TEMPERATURE', 'TEMPERATURE')).find((value) => value !== null) ?? null;
}

/** How often a device is read while a setting sent to it has not arrived, in milliseconds. */
const APPLY_POLL_INTERVAL_MS = 1000;

/** One setting to send: its name, the value's name in it, and what to set. */
export type IndiSetting = [property: string, element: string | undefined, value: string];

/**
 * Tells whether a device has a setting: the value reads as sent, or the device says it is working on it,
 * as a camera that is still cooling does.
 * @param properties The device's settings as just read.
 * @param setting What was sent.
 * @return True if it arrived.
 */
export function hasArrived(properties: Record<string, IndiPropertyData>, [property, element, value]: IndiSetting): boolean {
    const read = properties[property];
    const elements = read?.elements;
    if (!elements) return false;
    const found = element === undefined ? Object.values(elements)[0] : elements[element];
    const isNumber = value.trim() !== '' && Number.isFinite(Number(value)) && Number.isFinite(Number(found));
    if (isNumber) return Math.abs(Number(found) - Number(value)) < 0.01 || read['state'] === 'Busy';
    return String(found) === value;
}

/**
 * Sends settings to a device, then reads that device about each second until they have arrived or the
 * time a button waits is over.
 * @param client The app's query client.
 * @param device The device.
 * @param settings The settings, sent in order.
 * @param refusal What to say when the device does not take one.
 * @return False when one was not taken.
 */
export async function applyIndiSettings(
    client: QueryClient, device: string, settings: IndiSetting[], refusal: string
): Promise<boolean> {
    let isTaken = true;
    for (const [property, element, value] of settings) {
        if (!await setIndiProperty(device, property, value, element)) {
            emitToast(refusal, 'error');
            isTaken = false;
            break;
        }
    }
    const query = indiPropertiesQuery(device);
    const until = Date.now() + PENDING_ACTION_TIMEOUT_MS;
    let properties = await client.fetchQuery({ ...query, staleTime: 0 });
    while (isTaken && Date.now() < until && !settings.every((setting) => hasArrived(properties, setting))) {
        await new Promise((resolve) => setTimeout(resolve, APPLY_POLL_INTERVAL_MS));
        properties = await client.fetchQuery({ ...query, staleTime: 0 });
    }
    return isTaken;
}
