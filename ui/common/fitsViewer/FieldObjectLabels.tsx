/**
 * @file FieldObjectLabels.tsx
 * @description The name labels of the galaxies, nebulae and galaxy groups on the FITS viewer's overlay. A
 * label is a badge just above the object's outline, kept inside the viewer. It is not a button: it has no
 * reticle, no arrow and no click action, and its tooltip and accessible name give the object's name, kind
 * and size. The outline itself is drawn on the marker canvas by `useStarOverlay`.
 */
import React from 'react';
import type { AstrometryOverlayObject } from '../services/astronomyService';
import {
  describeFieldObject, estimateObjectBadgeWidth, fieldObjectKey, objectBadgeRect, objectScreenEllipse,
} from './utils/fieldObjectLayout';
import type { StarScreenTransform } from './utils/starOverlayLayout';

/** Props for FieldObjectLabels. */
interface Props {
  /** The overlay objects, placed on the picture as it is shown. */
  objects: AstrometryOverlayObject[];
  /** The keys (`fieldObjectKey`) of the objects that get a label. */
  labeledKeys: Set<string>;
  /** The image-to-screen mapping, with the viewer's size. */
  transform: StarScreenTransform;
}

/**
 * Draws the labeled objects' name badges as SVG groups, to sit inside the star label layer's SVG.
 *
 * @param props See `Props`.
 * @returns One group per labeled object.
 */
export const FieldObjectLabels: React.FC<Props> = ({ objects, labeledKeys, transform }) => (
  <>
    {objects
      .filter((object) => labeledKeys.has(fieldObjectKey(object)))
      .map((object) => {
        const badge = objectBadgeRect(objectScreenEllipse(object, transform).box, estimateObjectBadgeWidth(object), transform);
        const description = describeFieldObject(object);
        return (
          <g
            key={fieldObjectKey(object)}
            className="fits-renderer__object-group"
            data-object-key={fieldObjectKey(object)}
            aria-label={description}
          >
            <title>{description}</title>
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
