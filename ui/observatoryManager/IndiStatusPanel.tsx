import React, { useState, useEffect } from 'react';
import { useIsDisplayActive } from '../common/context/DisplayActiveContext';
import { useWindowVisible } from '../common/hooks/useWindowVisible';
import { IndiDevicePanel } from './panels/IndiDevicePanel';
import { IndiPropertyInspector } from './panels/IndiPropertyInspector';
import { MountPanel } from './panels/MountPanel';
import { PerformancePanel } from './panels/PerformancePanel';
import type { ObservatoryNightPicker } from './hooks/useObservatoryNightPicker';
import { useIndiDevices } from './hooks/useIndiDevices';
import { Button } from '../common/components/Button';
import { fetchIndiProperties, setIndiProperty } from '../common/services/telescope/deviceService';
import { CommandGate, WhyUnavailableButton } from './CommandGate';
import { SectionPanel } from '../common/components/SectionPanel';
import '../common/styles/manager.css';
import '../common/styles/panels.css';

import { IndiPropertyData } from '../common/types/indiTypes';

/** Properties of {@link IndiStatusPanel}. */
export interface IndiStatusPanelProps {
    /** Whether the properties can only be read, because the app may not command the equipment. */
    commandsDisabled: boolean;
    /** The reason, shown by the "Why unavailable?" button. */
    commandsDisabledReason: string;
    /** The night picker, shown in the Performance panel. */
    nightPicker: ObservatoryNightPicker;
}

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
    const [properties, setProperties] = useState<Record<string, IndiPropertyData>>({});

    const displayActive = useIsDisplayActive();
    const windowVisible = useWindowVisible();
    const isActive = displayActive && windowVisible;

    useEffect(() => {
        if (!selectedDevice) {
            setProperties({});
            return;
        }
        if (!isActive) return;
        let mounted = true;
        const loadProps = async () => {
            const props = await fetchIndiProperties(selectedDevice);
            if (mounted) {
                setProperties(props as Record<string, IndiPropertyData>);
            }
        };
        loadProps();
        const interval = setInterval(loadProps, 2000);
        return () => { mounted = false; clearInterval(interval); };
    }, [selectedDevice, isActive]);

    const handleApply = async (device: string, prop: string, val: string, element?: string) => {
        await setIndiProperty(device, prop, val, element);
        const props = await fetchIndiProperties(device);
        setProperties(props as Record<string, IndiPropertyData>);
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
