# Image Viewer

![Image Viewer](../user_guides/assets/image_viewer.png)

The Image Viewer shows the finished image of a target and holds its catalog details. This page describes the layout of the Image Viewer, its controls and its related settings.

## Layout

The view has three columns. The left column is the [target list](window.md#target-list). The center column shows the image. The right column holds the Information panel above the Target Controls panel.

Clicking the Filter Targets title hides the left column. Clicking the Information title hides the whole right column. Clicking the remaining thin strip restores a column.

## Controls

| Control | Action |
| --- | --- |
| Image Viewer panel, center | Shows the processed image of the selected target. Drag to move the image. Scroll the mouse wheel to zoom |
| Picture | Appears when the target has more than one picture. Each choice names the camera, the focal length and Color or Black and white |
| Astrometry | Labels the identified stars and the galaxies and nebulae seen in the target's stack, and marks the stars that have photometry or a spectrum. Galaxies, nebulae and galaxy groups get a light-green outline with a name. The target itself is drawn with its true shape when the catalogs give one, even when the search did not find it. A key after the viewer's title gives each color and how many are on the picture. It is off when the target has no stack. A No plate solution chip appears when the stack has not been plate solved |
| + and - | Zoom in and zoom out |
| Fit | Fits the whole image in the panel |
| 1:1 | Shows the image at actual size |
| Image Processing button | Opens the same target in the [Image Processing](image_processing.md) view |
| Information panel, right | Shows Catalog ID, Common Name, the kind of object, Coordinates, and then the Exposure Time, camera, telescope and frames of the stack behind the image on screen: the frame count for each filter and exposure length in that stack. An older stack that did not record its exposure lengths shows its frame count alone. A target with no stack shows all of its pictures. Catalog ID and Common Name can be edited. The kind is a plain name such as Globular cluster. It is left out when it is not known. Learn more opens the section of the free textbook *Astronomy 2e* that explains the kind, in the web browser |
| Target Controls: Send to Phone | Sends the target's JPEG image to a paired phone. It requires GSConnect, the KDE Connect add-on for the Linux desktop, with the phone paired and connected |
| Target Controls: Save Target | Saves edits to the Catalog ID and Common Name |
| Target Controls: Delete Target | Deletes the target with its stacks, pictures and star results. The dialog lists them first. The frame files stay, and Reindex Library in Settings brings the target back without its results |

## Related settings

- [Displays check boxes](settings.md#general-tab)

## Summary

- The view has a target list, an image panel, and the Information and Target Controls panels.
- The image panel moves, zooms and fits the processed image and can label its stars.
- The Information panel shows and edits the catalog details, and Target Controls saves, sends or deletes the target.

## Sections

- [Window and views](window.md)
- [Image Processing](image_processing.md)
- [Stacking images tutorial](../../tutorials/stacking_images.md)
