/**
 * @module FramingPanel
 * @fileoverview The Planetarium's framing panel. It replaces the old Mosaic
 * Planner.
 *
 * It asks the library (`mosaic:preview`) for the panel centers and rotation of
 * a grid around the chosen target, lists them as numbers with their units, and
 * hands the panel corners the library returns to the sky map to outline. The
 * words that say what the rotation means also come from the library. The UI
 * does no framing math. "Send framing to observation" writes the framing into the
 * target's planned observation.
 */

import React, { useEffect, useId, useMemo, useState, useRef } from 'react';
import type { FramingPanelCorners } from '../layers/FramingOverlay';
import { useMosaicPreview } from '../hooks/useMosaicPreview';
import { useDisplayEnabled } from '../../common/hooks/useDisplayEnabled';
import { useTargetObservation } from '../hooks/useTargetObservation';
import { Button } from '../../common/components/Button';
import { NumberInput } from '../../common/components/NumberInput';
import { InfoButton } from '../../common/components/InfoButton';

import { Skeleton } from '../../common/components/Skeleton';
import '../../common/styles/tables.css';
/** Props of the framing panel. */
interface FramingPanelProps {
  /** The chosen target's name, or null when none is chosen. */
  targetName: string | null;
  /** The target's id in the library, when it is there. The backend finds targets by id, not by common name. */
  libraryId?: string;
  /** The chosen target's center in degrees, or null when none is chosen. */
  center: { ra: number; dec: number } | null;
  /** Called with the corners to outline on the sky map (empty when the panel is closed). */
  onFramingPanelsChange: (panels: FramingPanelCorners[]) => void;
  /** Whether the panel is open. It is opened by the Framing button on the selected object's info card. */
  isOpen: boolean;
  /** Called when the panel's Close button is pressed. */
  onClose: () => void;
}

/**
 * Turns the text of a number box into a number, or the fallback when it is empty.
 *
 * @param text The text typed by the user.
 * @param fallback The value to use when the text is not a number.
 * @returns The number.
 */
function parseNumber(text: string, fallback: number): number {
  const value = Number.parseFloat(text);
  return Number.isFinite(value) ? value : fallback;
}

/**
 * The framing panel: grid inputs, panel numbers, and Send framing to observation.
 *
 * Nothing is shown while it is closed.
 *
 * @param props The target, its center, whether it is open, and the callbacks for the corners to draw and for closing.
 * @returns The panel.
 */
export const FramingPanel: React.FC<FramingPanelProps> = ({ targetName, libraryId, center, onFramingPanelsChange, isOpen, onClose }) => {
  const idPrefix = useId();
  const closeButtonRef = useRef<HTMLButtonElement>(null);
  // Focus moves to the Close button when the panel opens, so a keyboard user lands in it.
  useEffect(() => {
    if (isOpen) closeButtonRef.current?.focus();
  }, [isOpen]);
  const [rows, setRows] = useState(2);
  const [cols, setCols] = useState(2);
  const [overlap, setOverlap] = useState(20);
  const [rotationDeg, setRotationDeg] = useState(0);

  const preview = useMosaicPreview(center, { rows, cols, overlap }, rotationDeg, isOpen);
  const observationEnabled = useDisplayEnabled('Observation Manager');
  const { isWorking, refusal, sendFraming, dismissRefusal } = useTargetObservation(targetName, true, { libraryId });

  const panels = useMemo(() => preview.data ?? [], [preview.data]);
  const hasPanels = isOpen && center !== null && panels.length > 0;

  // The words that say what the rotation means, as the library gives them.
  const rotationConvention = panels.find((panel) => panel.rotation_convention)?.rotation_convention ?? null;
  // A panel's rotation is shown only when one differs from the Rotation box; otherwise the column repeats it.
  const showRotationColumn = panels.some((panel) => Math.abs((panel.rotation_deg ?? 0) - rotationDeg) > 0.05);

  // The corners the library returned, renamed to the names the sky map draws.
  const outlines = useMemo<FramingPanelCorners[]>(
    () => panels.map((panel) => ({
      name: panel.panel_id,
      corners: (panel.corners ?? []).map((corner) => ({ ra_deg: corner.ra_deg, dec_deg: corner.dec_deg })),
    })),
    [panels],
  );

  // The sky map outlines the returned corners while there are panels to show.
  useEffect(() => {
    onFramingPanelsChange(hasPanels ? outlines : []);
  }, [hasPanels, outlines, onFramingPanelsChange]);

  const sendBlockedReason = !center || !targetName
    ? 'Choose a target first.'
    : !hasPanels
      ? 'There are no panels to send yet.'
      : null;
  const reasonId = `${idPrefix}-send-reason`;
  const refusalId = `${idPrefix}-send-refusal`;

  /** Writes the framing into the target's plan. */
  const handleSend = (): void => {
    if (sendBlockedReason !== null || center === null) return;
    void sendFraming({
      center_ra_deg: center.ra,
      center_dec_deg: center.dec,
      rotation_deg: rotationDeg,
      panels,
    });
  };

  // Closed, it keeps its grid and draws nothing.
  if (!isOpen) return null;

  return (
    <section className="framing-panel" aria-label="Framing" data-testid="framing-panel">
      <header className="framing-panel__header">
        <h3 className="framing-panel__title">Framing{targetName ? `: ${libraryId ?? targetName}` : ''}</h3>
        <Button variant="secondary" size="small" ref={closeButtonRef} onClick={onClose}>
          Close
        </Button>
      </header>

      <div className="framing-panel__inputs">
        <label>
          Rows
          <NumberInput min={1} max={10} value={rows}
            onChange={(event) => setRows(Math.max(1, Math.round(parseNumber(event.target.value, 1))))} />
        </label>
        <label>
          Columns
          <NumberInput min={1} max={10} value={cols}
            onChange={(event) => setCols(Math.max(1, Math.round(parseNumber(event.target.value, 1))))} />
        </label>
        <label>
          Overlap (%)
          <NumberInput min={0} max={80} value={overlap}
            onChange={(event) => setOverlap(parseNumber(event.target.value, 0))} />
        </label>
        <div className="framing-panel__field">
          <span className="framing-panel__field-label">
            <label htmlFor={`${idPrefix}-rotation`}>Rotation (degrees)</label>
            {/* What the angle means, in the library's words, behind the shared ⓘ button. */}
            {rotationConvention !== null && (
              <InfoButton text={rotationConvention} label="About the rotation" />
            )}
          </span>
          <NumberInput id={`${idPrefix}-rotation`} min={-360} max={360} value={rotationDeg}
            onChange={(event) => setRotationDeg(parseNumber(event.target.value, 0))} />
        </div>
      </div>

      {center === null && <p className="framing-panel__state">Choose a target</p>}
      {center !== null && preview.isLoading && (
        <Skeleton variant="keyValue" count={3} label="Loading the framing" />
      )}
      {center !== null && preview.isError && (
        <div className="framing-panel__state" role="alert">
          Could not load the framing
          <Button variant="secondary" size="small" onClick={() => preview.refetch()}>Try again</Button>
        </div>
      )}
      {center !== null && preview.isSuccess && panels.length === 0 && (
        <p className="framing-panel__state">The library returned no panels. Change the grid size or overlap.</p>
      )}

      {center !== null && panels.length > 0 && (
        <div className="framing-panel__table-scroll">
          <table className="data-table data-table--plain" aria-label="Panel centers">
            <thead>
              <tr>
                <th scope="col">Panel</th>
                <th scope="col" className="data-table__number">RA</th>
                <th scope="col" className="data-table__number">Dec</th>
                {showRotationColumn && <th scope="col" className="data-table__number">Rotation</th>}
              </tr>
            </thead>
            <tbody>
              {panels.map((panel) => (
                <tr key={panel.panel_id}>
                  <td>{panel.panel_id}</td>
                  <td className="data-table__number">{panel.ra_deg.toFixed(4)}°</td>
                  <td className="data-table__number">{panel.dec_deg.toFixed(4)}°</td>
                  {showRotationColumn && <td className="data-table__number">{(panel.rotation_deg ?? 0).toFixed(1)}°</td>}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <div className="framing-panel__send">
        {observationEnabled && (
          <Button
            onClick={handleSend}
            disabled={sendBlockedReason !== null || isWorking}
            aria-disabled={sendBlockedReason !== null || isWorking}
            aria-describedby={sendBlockedReason !== null ? reasonId : undefined}
          >
            Send framing to observation
          </Button>
        )}
        {observationEnabled && sendBlockedReason !== null && <p id={reasonId} className="framing-panel__reason">{sendBlockedReason}</p>}
        {isWorking && <p aria-busy="true">Sending…</p>}
        {refusal !== null && (
          <div role="alert" id={refusalId} className="framing-panel__rejection">
            {refusal}
            <Button variant="secondary" size="small" onClick={dismissRefusal}>Dismiss</Button>
          </div>
        )}
      </div>
    </section>
  );
};
