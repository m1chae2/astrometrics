/**
 * @file useIndiDevices.ts
 * @description The telescope's devices with their settings, read once for every panel that shows them,
 * and what those settings say about a device: whether it is connected or has a fault, and its cooling.
 */

import { useQueries, useQuery } from '@tanstack/react-query';
import type { StatusChipStatus } from '../../common/components/StatusChip';
import { useIsDisplayActive } from '../../common/context/DisplayActiveContext';
import { useWindowVisible } from '../../common/hooks/useWindowVisible';
import { fetchIndiDevices, fetchIndiProperties } from '../../common/services/telescope/deviceService';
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
