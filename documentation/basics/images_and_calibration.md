# Images and calibration

Raw camera frames contain noise and fixed patterns that must be reduced before the stars can be measured. This page explains frames, noise, combining frames, calibration frames and the calibrated stack.

## Frames

A camera frame is one image saved as one file. A light frame is a frame of the sky target itself. The exposure is the length of time the camera collects light for one frame. A long exposure records fainter objects than a short one.

## Noise

Every frame contains noise, which is random variation in the value of each pixel. Noise comes from the arrival of light itself, from heat in the sensor and from the camera electronics. Faint objects are hard to see when the noise is as large as their signal.

## Combining frames

Noise is different in every frame, but the real objects stay in the same place. Averaging many frames keeps the objects and reduces the noise. This is called stacking. Combining four times as many frames reduces the noise by half.

Stacking also removes defects that appear in only one frame, such as a satellite streak or a cosmic ray hit.

## Calibration frames

A light frame also contains fixed patterns that are not part of the sky. Calibration frames record these patterns so that they can be subtracted or divided out.

| Frame | How it is taken | What it corrects |
| --- | --- | --- |
| Bias frame | The shutter is closed and the exposure is as short as possible. | The constant offset that the camera electronics add to every pixel. |
| Dark frame | The shutter is closed, with the same exposure and temperature as the light frames. | Signal made by heat in the sensor, including hot pixels, which are pixels that always read too bright. |
| Flat frame | The camera views an evenly lit surface. | Uneven brightness across the image caused by the optics, dust and differences between pixels. |

Many calibration frames of one kind are averaged into a master frame, which has much less noise than a single frame. The master frames are then applied to every light frame before stacking.

## Calibrated stack

Calibration and stacking produce one clean image, the calibrated stack. The later steps, such as finding the position of the image on the sky and measuring star brightness, start from this image.

## Summary

- A frame is one image, and noise limits how faint an object can be seen.
- Stacking many frames reduces noise and removes defects that appear in only one frame.
- Bias, dark and flat frames correct fixed patterns in the light frames.
- Calibration and stacking produce the calibrated stack, the start of all later steps.

## Related pages

- [Stacking](../pipelines/stacking.md)
- [Sky positions](sky_positions.md)
- [Moving objects](moving_objects.md)
- [Glossary](../Glossary.md)
