/**
 * @file FieldObjectLabels.tsx
 * @description The name labels of the galaxies, nebulae and galaxy groups on the FITS viewer's overlay. A
 * label is a badge beside the object's outline (`chooseLabeledObjects` picks the side), kept inside the
 * viewer, with a short line to the outline when it does not touch it. It is not a button: it has no
 * reticle, no arrow and no click action, and its tooltip and accessible name give the object's name, kind
 * and size. The outline itself is drawn on the marker canvas by `useStarOverlay`.
 */
import React from 'react';
import type { AstrometryOverlayObject } from '../services/astronomyService';
import { describeFieldObject, fieldObjectKey } from './utils/fieldObjectLayout';
import type { ObjectLabelPlacement } from './utils/fieldObjectLayout';

/** Props for FieldObjectLabels. */
interface Props {
  /** The overlay objects, placed on the picture as it is shown. */
  objects: AstrometryOverlayObject[];
  /** Where each labeled object's badge and line go, by key (`fieldObjectKey`); others get no label. */
  labels: Map<string, ObjectLabelPlacement>;
}

/**
 * Draws the labeled objects' name badges as SVG groups, to sit inside the star label layer's SVG.
 *
 * @param props See `Props`.
 * @returns One group per labeled object.
 */
export const FieldObjectLabels: React.FC<Props> = ({ objects, labels }) => (
  <>
    {objects
      .filter((object) => labels.has(fieldObjectKey(object)))
      .map((object) => {
        const { badge, leader } = labels.get(fieldObjectKey(object)) as ObjectLabelPlacement;
        const description = describeFieldObject(object);
        return (
          <g
            key={fieldObjectKey(object)}
            className="fits-renderer__object-group"
            data-object-key={fieldObjectKey(object)}
            aria-label={description}
          >
            <title>{description}</title>
            {leader && (
              <line
                x1={leader.x1}
                y1={leader.y1}
                x2={leader.x2}
                y2={leader.y2}
                className="fits-renderer__object-leader"
              />
            )}
            <rect
              x={badge.left}
              y={badge.top}
              width={badge.width}
              height={badge.height}
              rx={5}
              ry={5}
              className="fits-renderer__badge-bg fits-renderer__badge-bg--object"
            />
            <text
              x={badge.left + 8}
              y={badge.top + badge.height / 2}
              dominantBaseline="central"
              className="fits-renderer__badge-name"
            >
              {object.name}
            </text>
          </g>
        );
      })}
  </>
);
