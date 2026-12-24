import React from 'react';
import { EmptyState } from '../../common/components/EmptyState';
import { StatusChip } from '../../common/components/StatusChip';
import { deviceHealth, type IndiDevice } from '../hooks/useIndiDevices';
import './IndiDevicePanel.css';
import { Button } from '../../common/components/Button';

export interface IndiDevicePanelProps {
    devices: IndiDevice[];
    selectedDevice: string;
    onSelectDevice: (device: string) => void;
    /** Whether the initial device list fetch is still in flight. */
    isLoading?: boolean;
}

/**
 * Lists the INDI devices, one on each line, with how each is doing. Pressing one shows its settings.
 *
 * @param props See {@link IndiDevicePanelProps}.
 * @return The list.
 */
export const IndiDevicePanel: React.FC<IndiDevicePanelProps> = ({
    devices,
    selectedDevice,
    onSelectDevice,
    isLoading = false,
}) => {
    if (devices.length === 0) {
        return (
            <div id="indi-device-list" className="indi-devices">
                <EmptyState
                    variant={isLoading ? 'loading' : 'empty'}
                    message={isLoading ? 'Loading devices' : 'No devices connected.'}
                />
            </div>
        );
    }

    return (
        <ul id="indi-device-list" className="indi-devices">
            {devices.map((device) => {
                const { word, chip } = deviceHealth(device);
                return (
                    <li key={device.name} className="indi-devices__line">
                        <Button
                            id={`btn-indi-device-${device.name.replace(/\s+/g, '-')}`}
                            variant="ghost"
                            className="indi-devices__name"
                            pressed={selectedDevice === device.name}
                            onClick={() => onSelectDevice(device.name)}
                        >
                            <span className="indi-devices__label">{device.name}</span>
                        </Button>
                        <StatusChip status={chip} label={word} />
                    </li>
                );
            })}
        </ul>
    );
};
