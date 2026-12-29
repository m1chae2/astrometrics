/**
 * @fileoverview Service for phone access: the key that a phone connects with, and how the phone reaches this computer.
 */

import { callBackend } from './backendApi';
import type { PhoneAccess } from '../types/backendTypes';
export type { PhoneAccess } from '../types/backendTypes';


/**
 * Reads the key and the connection details.
 * @return The phone access record.
 */
export async function getPhoneAccess(): Promise<PhoneAccess> {
    return callBackend('phone:get_access', {}, { silent: true });
}

/**
 * Makes a new key. A key made before stops working.
 * @return The record with the new key.
 */
export async function createPhoneKey(): Promise<PhoneAccess> {
    return callBackend('phone:create_key', {});
}

/**
 * Removes the key, so that no phone can connect.
 * @return The record without a key.
 */
export async function removePhoneKey(): Promise<PhoneAccess> {
    return callBackend('phone:remove_key', {});
}
