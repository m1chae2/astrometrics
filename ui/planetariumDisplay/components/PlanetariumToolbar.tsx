/**
 * @module PlanetariumToolbar
 * @fileoverview Sky controls of the Planetarium, shown at the right end of the star filter bar above the sky.
 *
 * Renders a row of labelled checkboxes for toggling sky map overlays, and a live FOV readout.
 * The session picker is the shared SessionPicker. The row is the shared compact
 * Toolbar, so it has the same text size, gaps and dividers as the other
 * displays' toolbars (such as the FITS Viewer bar).
 */

import React from 'react';
import { Popover, PopoverMenu, PopoverHeading, PopoverRow, PopoverRowValue } from '../../common/components/Popover';
import { SessionPicker, type SessionPickerOption } from '../../common/components/SessionPicker';
import { Button } from '../../common/components/Button';
import { Checkbox } from '../../common/components/Checkbox';
import { Slider } from '../../common/components/Slider';
import { ALL_NIGHTS_ID } from '../hooks/useAlignmentSessionData';
import { Toolbar, ToolbarDivider, ToolbarGroup, ToolbarLabel, ToolbarValue } from '../../common/components/Toolbar';

/**
 * Props for PlanetariumToolbar.
 *
 * Each overlay has a paired boolean state and setter. The naming convention is
 * `show<Layer>` / `onToggle<Layer>`.
 */
interface Props {
  /** Show star catalog overlay. */
  showStars: boolean;
  onToggleStars: (value: boolean) => void;
  /** Show sensor FOV outline. */
  showFOV: boolean;
  onToggleFOV: (value: boolean) => void;
  /** Show local horizon and ground shading. */
  showEnvironment: boolean;
  onToggleEnvironment: (value: boolean) => void;
  /** Show the site's keep-out zones. */
  showKeepOutZones?: boolean;
  /** Given only while there is a skyline or zones to draw; without it the menu has no such box. */
  onToggleKeepOutZones?: (value: boolean) => void;
  /** Show RA/Dec coordinate grid. */
  showGrid: boolean;
  onToggleGrid: (value: boolean) => void;
  /** Show the user's library stars (and target markers). */
  showMyStars: boolean;
  onToggleMyStars: (value: boolean) => void;
  /** Show bundled constellation stick-figure lines. */
  showConstellations: boolean;
  onToggleConstellations: (value: boolean) => void;
  /** Show telescope pointing crosshair. */
  showTelescope: boolean;
  onToggleTelescope: (value: boolean) => void;
  /** Moves the view to the telescope. Given only while the telescope is connected. */
  onFindTelescope?: () => void;
  /** Show mount tracking mechanical risk heatmap overlay. */
  showTrackingRisk?: boolean;
  onToggleTrackingRisk?: (value: boolean) => void;
  /** The past nights with alignments or guiding. */
  availableSessions?: import('../../common/types/backendTypes').NightPerformance[];
  /** Currently selected historical session identifier. */
  selectedSessionId?: string | null;
  /** Callback when user selects a different session. */
  onSelectSession?: (sessionId: string | null) => void;
  /** Show each target's stack picture on the sky (the Images layer). */
  showImages?: boolean;
  onToggleImages?: (value: boolean) => void;
  /** Opacity of the stack pictures, from 0 to 1. */
  imagesOpacity?: number;
  onImagesOpacityChange?: (value: number) => void;
  /** Current field of view in degrees, displayed as a readout. */
  currentFOV: number;
}

/**
 * Toolbar for toggling Planetarium overlay layers and setting the sky's time.
 *
 * It has no box of its own: the star filter bar above the sky holds it, right-aligned. Groups passive celestial layers into a dropdown popover while keeping active
 * rig overlays and diagnostics immediately accessible.
 *
 * @func PlanetariumToolbar
 * @param {Props} props - Component props.
 * @returns {React.ReactElement} The rendered toolbar.
 */
export const PlanetariumToolbar: React.FC<Props> = ({
  showStars,
  onToggleStars,
  showFOV,
  onToggleFOV,
  showEnvironment,
  onToggleEnvironment,
  showKeepOutZones = false,
  onToggleKeepOutZones,
  showGrid,
  onToggleGrid,
  showMyStars,
  onToggleMyStars,
  showConstellations,
  onToggleConstellations,
  showTelescope,
  onToggleTelescope,
  onFindTelescope,
  showTrackingRisk = false,
  onToggleTrackingRisk,
  availableSessions = [],
  selectedSessionId = null,
  onSelectSession,
  currentFOV,
  showImages = false,
  onToggleImages,
  imagesOpacity = 0.8,
  onImagesOpacityChange,
}) => {
  /**
   * Builds the display label for a past night, e.g. "2026-09-24 (8 targets, 1 sync)".
   * The targets are those tracked that night, and a sync is one plate solve.
   */
  const getSessionLabel = (night: NonNullable<Props['availableSessions']>[number]): string => {
    const alignments = night.alignments ?? [];
    const syncCount = alignments.reduce((sum, alignment) => sum + (alignment.attempts?.length ?? 0), 0);
    const targetCount = alignments.filter((alignment) => alignment.frame_count > (alignment.attempts?.length ?? 0)).length;
    const polarError = night.polar_alignment_error_arcmin;
    const counts: string[] = [];
    if (targetCount) {
      counts.push(`${targetCount} target${targetCount === 1 ? '' : 's'}`);
    }
    counts.push(`${syncCount} sync${syncCount === 1 ? '' : 's'}`);
    return `${night.night} (${counts.join(', ')}${polarError == null ? '' : ` • PA: ${polarError.toFixed(1)}'`})`;
  };

  // The shared picker offers the newest alignment of each target first, but only when there are nights.
  // Listed under two small headings, like the Layers menu: the whole-history choices, then each night.
  const sessionOptions: SessionPickerOption[] = [
    ...(availableSessions.length > 0 ? [{ id: ALL_NIGHTS_ID, label: 'All Nights (Newest of Each Target)', group: 'Selection' }] : []),
    ...availableSessions.map((night) => ({ id: night.night, label: getSessionLabel(night), group: 'Nights' })),
  ];

  const passiveLayers = [
    { label: 'Catalog Stars', checked: showStars, onChange: onToggleStars },
    { label: 'Constellations', checked: showConstellations, onChange: onToggleConstellations },
    { label: 'Coordinate Grid', checked: showGrid, onChange: onToggleGrid },
    { label: 'Measured Stars', checked: showMyStars, onChange: onToggleMyStars },
    { label: 'Ground Horizon', checked: showEnvironment, onChange: onToggleEnvironment },
    ...(onToggleKeepOutZones ? [{ label: 'Keep-out Zones', checked: showKeepOutZones, onChange: onToggleKeepOutZones }] : []),
    ...(onToggleTrackingRisk ? [{ label: 'Tracking Risk Heatmap', checked: showTrackingRisk, onChange: onToggleTrackingRisk }] : []),
  ];

  // The rig overlays: where the telescope points, the camera's field of view and the stack pictures.
  const rigOverlays = [
    { label: 'Telescope', checked: showTelescope, onChange: onToggleTelescope },
    { label: 'FOV Outline', checked: showFOV, onChange: onToggleFOV },
    ...(onToggleImages ? [{ label: 'Images', checked: showImages, onChange: onToggleImages }] : []),
  ];

  return (
    <Toolbar className="planetarium-toolbar" ariaLabel="Sky map">
      {/* Group 1: Passive Sky Layers Popover */}
      <Popover
                trigger={({ isOpen, toggle }) => (
          <Button
            variant="secondary"
            size="small"
            active={isOpen}
            onClick={toggle}
            aria-expanded={isOpen}
          >
            <span>Layers</span>
            <span className="planetarium-toolbar__chevron">{isOpen ? '▲' : '▼'}</span>
          </Button>
        )}
      >
        {() => (
          <PopoverMenu tall>
            <PopoverHeading>
              Sky Background
            </PopoverHeading>
            {passiveLayers.map(({ label, checked, onChange }) => (
              <Checkbox
                key={label}
                size="menu"
                label={label}
                checked={checked}
                onChange={(e) => onChange(e.target.checked)}
              />
            ))}
            <PopoverHeading>
              Observatory
            </PopoverHeading>
            {rigOverlays.map(({ label, checked, onChange }) => (
              <Checkbox
                key={label}
                size="menu"
                label={label}
                checked={checked}
                onChange={(e) => onChange(e.target.checked)}
              />
            ))}
            {onImagesOpacityChange && (
              <>
                <PopoverHeading>
                  Stack Images
                </PopoverHeading>
                <PopoverRow>
                  <span>Opacity</span>
                  <Slider
                    min="5"
                    max="100"
                    step="5"
                    value={Math.round(imagesOpacity * 100)}
                    disabled={!showImages}
                    aria-label="Image opacity"
                    onChange={(event) => onImagesOpacityChange(Number(event.target.value) / 100)}
                  />
                  <PopoverRowValue>{Math.round(imagesOpacity * 100)}%</PopoverRowValue>
                </PopoverRow>
              </>
            )}
          </PopoverMenu>
        )}
      </Popover>

      {onFindTelescope && (
        <Button size="small" onClick={onFindTelescope}>Find telescope</Button>
      )}

      {/* Night menu — alignment is always active, so this is always shown. */}
      <ToolbarDivider />
      <ToolbarGroup>
        <ToolbarLabel>Night</ToolbarLabel>
        <SessionPicker
          label="Night"
          size="compact"
          liveLabel="No Night Selected"
          liveGroup="Selection"
          options={sessionOptions}
          selectedId={selectedSessionId}
          onSelect={(sessionId) => onSelectSession?.(sessionId)}
        />
      </ToolbarGroup>

      <ToolbarDivider />

      {/* The planning time readout and the Date & Time button are left out for now: the planning workflow is not defined yet. */}
      <ToolbarGroup>
        <ToolbarLabel>FOV</ToolbarLabel>
        <ToolbarValue ariaLabel={`Field of view ${currentFOV.toFixed(1)} degrees`}>
          {currentFOV.toFixed(1)}&deg;
        </ToolbarValue>
      </ToolbarGroup>
    </Toolbar>
  );
};
