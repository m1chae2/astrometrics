import React, { useState, useEffect } from 'react';
import { useIsDisplayActive } from '../common/context/DisplayActiveContext';
import { useWindowVisible } from '../common/hooks/useWindowVisible';
import { IndiDevicePanel } from './panels/IndiDevicePanel';
import { IndiPropertyInspector } from './panels/IndiPropertyInspector';
import { fetchIndiDevices, fetchIndiProperties, setIndiProperty } from '../common/services/telescope/deviceService';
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
}

/**
 * IndiStatusPanel Component
 *
 * Manages the INDI device selection and property inspection interface.
 * Consists of a device list and a dynamic property inspector. In Safe Mode the app sends
 * nothing to the equipment, so the properties can only be read then.
 */
export const IndiStatusPanel: React.FC<IndiStatusPanelProps> = ({ commandsDisabled, commandsDisabledReason }) => {
    const [devices, setDevices] = useState<string[]>([]);
    const [devicesLoading, setDevicesLoading] = useState(true);
    const [selectedDevice, setSelectedDevice] = useState<string>('');
    const [properties, setProperties] = useState<Record<string, IndiPropertyData>>({});

    const displayActive = useIsDisplayActive();
    const windowVisible = useWindowVisible();
    const isActive = displayActive && windowVisible;

    useEffect(() => {
        if (!isActive) return;
        let mounted = true;
        const loadDevices = async () => {
            const devs = await fetchIndiDevices();
            if (mounted) {
                setDevices(devs);
                setDevicesLoading(false);
            }
        };
        loadDevices();
        const interval = setInterval(loadDevices, 5000);
        return () => { mounted = false; clearInterval(interval); };
    }, [isActive]);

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
            {/* Device Selection Panel */}
            <SectionPanel title="Devices" className="flex-auto">
                <IndiDevicePanel
                    devices={devices}
                    selectedDevice={selectedDevice}
                    onSelectDevice={setSelectedDevice}
                    isLoading={devicesLoading}
                />
            </SectionPanel>

            {/* Property Inspector Panel */}
            <SectionPanel
                title="Device Properties"
                className="flex-fill"
                headerContent={<WhyUnavailableButton disabled={commandsDisabled} reason={commandsDisabledReason} />}
            >
                {selectedDevice ? (
                    <CommandGate disabled={commandsDisabled} reason={commandsDisabledReason}>
                        <IndiPropertyInspector
                            properties={properties}
                            onApply={handleApply}
                            selectedDevice={selectedDevice}
                            disabled={commandsDisabled}
                        />
                    </CommandGate>
                ) : (
                    <div className="indi-status__no-selection">
                        Select a device to view properties
                    </div>
                )}
            </SectionPanel>
        </div>
    );
};
