/**
 * @file CoolingControl.tsx
 * @description The Cooling section of the Camera panel: the sensor's temperature, how hard the cooler works,
 * the cooler's switch and the temperature to hold. With no cooled camera the readings show a dash and the
 * controls are off. The camera's own driver sets how fast it cools.
 */

import React, { useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { Button } from '../../common/components/Button';
import { NumberInput } from '../../common/components/NumberInput';
import { StatusChip, type StatusChipStatus } from '../../common/components/StatusChip';
import { setIndiProperty } from '../../common/services/telescope/deviceService';
import { emitToast } from '../../common/utils/emitToast';
import { deviceNumber, findCooledCamera, INDI_DEVICES_QUERY_KEY, useIndiDevices } from '../hooks/useIndiDevices';

/** The coldest and warmest temperature that can be set, in degrees Celsius. */
const COLDEST_C = -30;
const WARMEST_C = 30;

export interface CoolingControlProps {
    /** True when the app may not command the equipment. The readings stay. */
    disabled?: boolean;
}

/**
 * Shows the cooling of the main camera.
 * @param props See {@link CoolingControlProps}.
 * @return The section body.
 */
export const CoolingControl: React.FC<CoolingControlProps> = ({ disabled = false }) => {
    const queryClient = useQueryClient();
    const { data: devices = [] } = useIndiDevices();
    const [target, setTarget] = useState('');
    const [busy, setBusy] = useState(false);

    const camera = findCooledCamera(devices);
    const temperature = deviceNumber(camera, 'CCD_TEMPERATURE', 'CCD_TEMPERATURE_VALUE');
    const power = deviceNumber(camera, 'CCD_COOLER_POWER');
    const isOn = camera?.properties['CCD_COOLER']?.elements?.['COOLER_ON'] === 'On';
    const temperatureState = camera?.properties['CCD_TEMPERATURE']?.['state'];

    let status: { word: string; chip: StatusChipStatus } | null = null;
    if (camera) {
        if (temperatureState === 'Alert') status = { word: 'Fault', chip: 'warning' };
        // A camera can turn its cooler off to get warmer, so "on its way" comes before "off".
        else if (temperatureState === 'Busy') status = { word: 'Changing', chip: 'info' };
        else status = isOn ? { word: 'Steady', chip: 'ok' } : { word: 'Off', chip: 'neutral' };
    }

    const isOff = disabled || busy || !camera;
    const targetC = Number(target);
    const isTargetValid = target.trim() !== '' && targetC >= COLDEST_C && targetC <= WARMEST_C;
    const canSet = !isOff && isTargetValid;

    /**
     * Sends settings to the camera, one after the other, and reads the devices again.
     * @param settings Each setting's name, the value in it and what to set.
     */
    const send = async (...settings: [property: string, element: string, value: string][]): Promise<void> => {
        if (!camera) return;
        setBusy(true);
        for (const [property, element, value] of settings) {
            if (!await setIndiProperty(camera.name, property, value, element)) {
                emitToast('The camera did not take the setting', 'error');
                break;
            }
        }
        await queryClient.invalidateQueries({ queryKey: INDI_DEVICES_QUERY_KEY });
        setBusy(false);
    };
    const temperatureSetting: [string, string, string] = ['CCD_TEMPERATURE', 'CCD_TEMPERATURE_VALUE', String(targetC)];

    /** Turns the cooler on. Some cameras forget their temperature while it is off, so a chosen one is sent again. */
    const turnOn = () => send(['CCD_COOLER', 'COOLER_ON', 'On'], ...(isTargetValid ? [temperatureSetting] : []));

    return (
        <div className="camera-control">
            <div className="camera-control__row">
                <span id="label-camera-temperature">Temperature</span>
                <span className="camera-control__reading">
                    {status && <StatusChip status={status.chip} label={status.word} />}
                    <output aria-labelledby="label-camera-temperature">{temperature === null ? '—' : `${temperature.toFixed(1)} °C`}</output>
                </span>
            </div>
            <div className="camera-control__row">
                <span id="label-cooler-power">Cooler power</span>
                <output aria-labelledby="label-cooler-power">{power === null ? '—' : `${power.toFixed(0)}%`}</output>
            </div>
            <form
                className="camera-control__row"
                onSubmit={(event) => {
                    event.preventDefault();
                    if (canSet) void send(temperatureSetting);
                }}
            >
                <label htmlFor="input-camera-target">Set to (°C)</label>
                <span className="camera-control__reading">
                    <NumberInput
                        id="input-camera-target"
                        width="short"
                        size="small"
                        min={COLDEST_C}
                        max={WARMEST_C}
                        value={target}
                        onChange={(event) => setTarget(event.target.value)}
                        disabled={isOff}
                    />
                    <Button type="submit" size="small" fit disabled={!canSet}>Set</Button>
                </span>
            </form>
            <div className="camera-control__buttons">
                <Button size="small" pressed={Boolean(camera) && isOn} variant={isOn ? undefined : 'secondary'} disabled={isOff} onClick={() => { if (!isOn) void turnOn(); }}>
                    Cooler On
                </Button>
                <Button size="small" pressed={Boolean(camera) && !isOn} variant={isOn ? 'secondary' : undefined} disabled={isOff} onClick={() => { if (isOn) void send(['CCD_COOLER', 'COOLER_OFF', 'On']); }}>
                    Cooler Off
                </Button>
            </div>
        </div>
    );
};
