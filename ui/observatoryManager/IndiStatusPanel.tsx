import { useQueryClient } from '@tanstack/react-query';
import React, { useState } from 'react';
import { IndiDevicePanel } from './panels/IndiDevicePanel';
import { IndiPropertyInspector } from './panels/IndiPropertyInspector';
import { MountPanel } from './panels/MountPanel';
import { PerformancePanel } from './panels/PerformancePanel';
import type { ObservatoryNightPicker } from './hooks/useObservatoryNightPicker';
import { indiPropertiesQuery, useIndiDevices, useIndiProperties } from './hooks/useIndiDevices';
import { Button } from '../common/components/Button';
import { setIndiProperty } from '../common/services/telescope/deviceService';
import { CommandGate, WhyUnavailableButton } from './CommandGate';
import { SectionPanel } from '../common/components/SectionPanel';
import '../common/styles/manager.css';
import '../common/styles/panels.css';


/** Properties of {@link IndiStatusPanel}. */
export interface IndiStatusPanelProps {
    /** Whether the properties can only be read, because the app may not command the equipment. */
    commandsDisabled: boolean;
    /** The reason, shown by the "Why unavailable?" button. */
    commandsDisabledReason: string;
    /** The night picker, shown in the Performance panel. */
    nightPicker: ObservatoryNightPicker;
}

/** How often the picked device's settings are read, in milliseconds. */
const PICKED_DEVICE_POLL_INTERVAL_MS = 2000;

/**
 * IndiStatusPanel Component
 *
 * The right column: the night's performance with the night picker, then the devices with how each is doing, then
 * where the mount points or, once a device is picked, its settings. In Safe Mode the app sends
 * nothing to the equipment, so the properties can only be read then.
 */
export const IndiStatusPanel: React.FC<IndiStatusPanelProps> = ({ commandsDisabled, commandsDisabledReason, nightPicker }) => {
    const { data: devices = [], isPending: devicesLoading } = useIndiDevices();
    const [selectedDevice, setSelectedDevice] = useState<string>('');
    const properties = useIndiProperties(selectedDevice, PICKED_DEVICE_POLL_INTERVAL_MS);
    const queryClient = useQueryClient();

    const handleApply = async (device: string, prop: string, val: string, element?: string) => {
        await setIndiProperty(device, prop, val, element);
        await queryClient.invalidateQueries({ queryKey: indiPropertiesQuery(device).queryKey });
    };

    return (
        <div className="panel-group indi-management-wrapper">
            <PerformancePanel nightPicker={nightPicker} />

            {/* Device Selection Panel */}
            <SectionPanel title="Devices" className="flex-auto">
                <IndiDevicePanel
                    devices={devices}
                    selectedDevice={selectedDevice}
                    onSelectDevice={(device) => setSelectedDevice(device === selectedDevice ? '' : device)}
                    isLoading={devicesLoading}
                />
            </SectionPanel>

            {/* The settings of the picked device; until one is picked, where the mount points. */}
            {selectedDevice ? (
                <SectionPanel
                    title={selectedDevice}
                    className="flex-fill indi-management-wrapper__settings"
                    headerContent={(
                        <>
                            <WhyUnavailableButton disabled={commandsDisabled} reason={commandsDisabledReason} />
                            <Button variant="ghost" size="small" fit aria-label="Close device" onClick={() => setSelectedDevice('')}>&times;</Button>
                        </>
                    )}
                >
                    <CommandGate disabled={commandsDisabled} reason={commandsDisabledReason}>
                        <IndiPropertyInspector
                            key={selectedDevice}
                            properties={properties}
                            onApply={handleApply}
                            selectedDevice={selectedDevice}
                            disabled={commandsDisabled}
                        />
                    </CommandGate>
                </SectionPanel>
            ) : (
                <MountPanel />
            )}
        </div>
    );
};
