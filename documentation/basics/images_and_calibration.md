# Images and calibration

Raw camera frames contain noise and fixed patterns that must be reduced before the stars can be measured. This page explains frames, noise, combining frames, calibration frames and the calibrated stack.

## Frames

A camera frame is one image saved as one file. A light frame is a frame of the sky target itself. The exposure is the length of time the camera collects light for one frame. A long exposure records fainter objects than a short one.

Learn more: [*Astronomy 2e*, 6.3 Visible-Light Detectors and Instruments](https://openstax.org/books/astronomy-2e/pages/6-3-visible-light-detectors-and-instruments).

## Noise

Every frame contains noise, which is random variation in the value of each pixel. Noise comes from the arrival of light itself, from heat in the sensor and from the camera electronics. Faint objects are hard to see when the noise is as large as their signal.

## Combining frames

Noise is different in every frame, but the real objects stay in the same place. Averaging many frames keeps the objects and reduces the noise. This is called stacking. Combining four times as many frames reduces the noise by half.

Stacking also averages out defects that appear in only one frame, such as a satellite streak or a cosmic ray hit.

## Calibration frames

A light frame also contains fixed patterns that are not part of the sky. Calibration frames record these patterns so that they can be subtracted or divided out.

The camera adds a small constant value, called the offset, to every pixel. Noise makes some readings fall below the true zero, and the camera cannot store a value below zero. Without the offset, those readings would be cut off at zero and faint areas would read too bright. The bias frame records the offset so that it can be subtracted.

| Frame | How it is taken | What it corrects |
| --- | --- | --- |
| Bias frame | The shutter is closed and the exposure is as short as possible. | The constant offset that the camera electronics add to every pixel. |
| Dark frame | The shutter is closed, with exposures as long as the light frames. | Signal made by heat in the sensor, including hot pixels, which are pixels that always read too bright. |
| Flat frame | The camera views an evenly lit surface. | Uneven brightness across the image caused by the optics, dust and differences between pixels. |

Many calibration frames of one kind are averaged into a master frame, which has much less noise than a single frame. The stacking pipeline picks the masters that best match each light frame and applies them before stacking. Photometry applies the same masters to each light frame it measures. The planner asks the same rule what the library still lacks for pictures not yet taken.

Each master must match the light frames it corrects. Biases and darks need the same camera, gain, offset and binning as the light frames. Gain is how much the camera amplifies the signal, and binning joins neighboring pixels into one. Darks also need the same exposure and sensor temperature. Flats need the same telescope and filter. Take new calibration frames when any of these settings changes. Flats also record dust and the optics, so take new flats when dust moves or the camera is removed or turned.

## Calibrated stack

Calibration and stacking produce one clean image, the calibrated stack. Finding the position of the image on the sky starts from this image. Measuring how a star's brightness changes uses the light frames one by one, each calibrated with the same masters.

## Summary

- A frame is one image, and noise limits how faint an object can be seen.
- Stacking many frames reduces noise and averages out defects that appear in only one frame.
- Bias, dark and flat frames correct fixed patterns in the light frames.
- Calibration and stacking produce the calibrated stack, the start of all later steps.

## Sections

- [Stacking](../pipelines/stacking.md)
- [Sky positions](sky_positions.md)
- [Moving objects](moving_objects.md)
- [Glossary](../Glossary.md)
