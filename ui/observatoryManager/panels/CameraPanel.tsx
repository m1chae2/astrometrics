/**
 * @file CameraPanel.tsx
 * @description The Camera panel: the camera's cooling beside the focuser and filter, and under them a graph of
 * both temperatures since the app was opened. The graph is left out when no temperature was read lately.
 */

import React, { useMemo } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { Button } from '../../common/components/Button';
import { SectionPanel } from '../../common/components/SectionPanel';
import { TimeSeriesPlot } from '../../common/components/plotting/TimeSeriesPlot';
import { callBackend } from '../../common/services/backendApi';
import { readThemeToken } from '../../common/utils/themeToken';
import { CommandGate, WhyUnavailableButton } from '../CommandGate';
import { useTemperatureHistory } from '../hooks/temperatureHistory';
import { findCooledCamera, INDI_DEVICES_QUERY_KEY, useIndiDevices } from '../hooks/useIndiDevices';
import { CoolingControl } from './CoolingControl';
import { FilterControl } from './FilterControl';
import { FocuserControl } from './FocuserControl';
import type { CapabilityGate } from './TelescopeControlPanel';

/** The lines of the graph: the name, the theme color and the reading each shows. */
const TEMPERATURE_LINES = [
    { name: 'Camera', token: '--accent-sky', key: 'cameraC' },
    { name: 'Focuser', token: '--plot-orange', key: 'focuserC' },
] as const;

/** After this many seconds with no temperature, the graph is no longer current: six readings were missed. */
const STALE_AFTER_SECONDS = 180;

export interface CameraPanelProps {
    /** Whether the cooler may be set, and why not. */
    cooling: CapabilityGate;
    /** Whether the focuser may be moved, and why not. */
    focuser: CapabilityGate;
    /** Whether Refocus may be pressed, which a running session leaves on. `focuser` when left out. */
    refocus?: CapabilityGate;
    /** Whether the filter may be changed, and why not. */
    filter: CapabilityGate;
}

/**
 * Shows the cooling, the focus, the filter and the temperature graph.
 * @param props See {@link CameraPanelProps}.
 * @return The panel.
 */
export const CameraPanel: React.FC<CameraPanelProps> = ({ cooling, focuser, refocus = focuser, filter }) => {
    const history = useTemperatureHistory();
    const lines = useMemo(() => TEMPERATURE_LINES
        .filter(({ key }) => history.some((sample) => sample[key] !== null))
        .map(({ name, token, key }) => ({
            name,
            color: readThemeToken(token, 'currentColor'),
            // A gap in the readings is a gap in the line.
            values: history.map((sample) => sample[key]) as number[],
            timestamps: history.map((sample) => sample.time),
        })), [history]);

    const newestTime = history[history.length - 1]?.time ?? 0;
    const isCurrent = history.some((sample) => sample.time > newestTime - STALE_AFTER_SECONDS
        && (sample.cameraC !== null || sample.focuserC !== null));

    const queryClient = useQueryClient();
    const { data: devices = [] } = useIndiDevices();
    const isCoolerOn = findCooledCamera(devices)?.properties['CCD_COOLER']?.elements?.['COOLER_ON'] === 'On';

    /** Starts the slow warm-up, then reads the camera again, so that its temperature shows as changing. */
    const warmUp = () => callBackend('telescope:warm_camera', {})
        .finally(() => queryClient.invalidateQueries({ queryKey: INDI_DEVICES_QUERY_KEY }));

    // The header explains the first part that is off.
    const blocked = [cooling, focuser, filter].find((gate) => gate.disabled);

    return (
        <SectionPanel
            title="Camera"
            className="camera-panel"
            headerContent={(
                <div className="camera-panel__header">
                    <Button size="small" fit variant="secondary" disabled={cooling.disabled || !isCoolerOn} onClick={warmUp}>Warm Up</Button>
                    <WhyUnavailableButton disabled={blocked !== undefined} reason={(blocked ?? cooling).reason} />
                </div>
            )}
        >
            <div className="camera-panel__controls">
                <section className="camera-panel__section" aria-labelledby="camera-cooling-heading">
                    <h4 id="camera-cooling-heading" className="limits-tab__heading">Cooling</h4>
                    <CommandGate disabled={cooling.disabled} reason={cooling.reason}>
                        <CoolingControl disabled={cooling.disabled} />
                    </CommandGate>
                </section>
                <section className="camera-panel__section" aria-labelledby="camera-focus-heading">
                    <h4 id="camera-focus-heading" className="limits-tab__heading">Focus</h4>
                    <CommandGate disabled={focuser.disabled} reason={focuser.reason}>
                        <FocuserControl disabled={focuser.disabled} refocusDisabled={refocus.disabled} />
                    </CommandGate>
                    <CommandGate disabled={filter.disabled} reason={filter.reason}>
                        <FilterControl disabled={filter.disabled} />
                    </CommandGate>
                </section>
            </div>
            {isCurrent && lines.length > 0 && (
                <figure className="camera-panel__graph" aria-label="Temperature since the app was opened">
                    <figcaption>
                        <span>Temperature (°C)</span>
                        {lines.map(({ name }) => <span key={name} className={`camera-panel__line camera-panel__line--${name.toLowerCase()}`}>{name}</span>)}
                    </figcaption>
                    <div className="camera-panel__plot"><TimeSeriesPlot data={lines} localTime /></div>
                </figure>
            )}
        </SectionPanel>
    );
};
