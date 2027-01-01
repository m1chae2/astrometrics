/**
 * @fileoverview Service for listing INDI devices and reading and setting their properties.
 * Communicates via JSON-RPC.
 * Aligns with the Google TypeScript Style Guide.
 */

import { callBackend } from '../backendApi';
import { BackendError } from '../backendError';

/**
 * Fetches the list of active INDI device names.
 * @return List of active INDI device names.
 */
export async function fetchIndiDevices(): Promise<string[]> {
    try {
        const data = await callBackend("telescope:indi_devices", {});
        return Array.isArray(data) ? data : [];
    } catch {
        return [];
    }
}

/**
 * Fetches all properties for a specified INDI device.
 * @param deviceName Name of the INDI device.
 * @return Object mapping property names to structured details.
 */
export async function fetchIndiProperties(deviceName: string): Promise<Record<string, unknown>> {
    try {
        const data = await callBackend("telescope:indi_properties", { device: deviceName });
        return (data as Record<string, unknown>) || {};
    } catch {
        return {};
    }
}

/**
 * Updates a specific element of an INDI property on a device.
 * @param deviceName Name of the INDI device.
 * @param propertyName Name of the property.
 * @param value New value to apply.
 * @param element Optional element name.
 * @return Success indicator. True also when the device took the setting and a step after it failed, such as
 *   PHD2 not connecting to the guide camera; `callBackend` has shown that error already.
 */
export async function setIndiProperty(
    deviceName: string,
    propertyName: string,
    value: string,
    element?: string
): Promise<boolean> {
    try {
        return await callBackend("telescope:set_indi_property", {
            device: deviceName,
            name: propertyName,
            value,
            element
        });
    } catch (error) {
        return error instanceof BackendError && error.details['setting_taken'] === true;
    }
}
