/**
 * @fileoverview Service for phone access: the key that a phone connects with, and how the phone reaches this computer.
 */

import { callBackend } from './backendApi';

/** What the backend reports about phone access. */
export interface PhoneAccess {
    /** The phone key as XXXX-XXXX-XXXX, or null when there is none. */
    key: string | null;
    /** This computer's name on the local network. */
    hostName: string;
    /** This computer's address on the local network, or null when it has none. */
    address: string | null;
    /** The port the phone connects to. */
    port: number;
    /** The SHA-256 of the certificate the phone trusts, or null before there is one. */
    fingerprint: string | null;
    /** True while a phone can connect. */
    isOpen: boolean;
    /** Why a phone cannot connect, as a sentence, or null. */
    problem: string | null;
}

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
