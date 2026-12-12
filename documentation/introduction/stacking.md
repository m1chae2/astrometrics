# Stacking

Stacking combines many exposures of the same target into one image with less noise.

## Noise reduction with many short frames

Every frame contains noise, which is random variation in pixel values from the camera and the sky. The light of a star is the same in every frame, but the noise differs.

Averaging frames keeps the star and partly cancels the noise. Noise falls with the square root of the number of frames: four frames give half the noise of one, and sixteen give one quarter.

A stack of short frames has about the same total exposure as one long frame, with two advantages:

- One bad moment, such as a gust of wind, a satellite or a tracking slip, spoils one short frame and not the whole night.
- A mount that cannot track perfectly only has to stay steady for a short time.

## Registration

The sky drifts slightly between frames, even with good guiding. Before combining, each star must fall on the same pixel in every frame. This alignment is called registration. The software finds the stars in each frame, matches them to a reference frame, and shifts or rotates the frame to fit.

## Pixel rejection

Satellite trails, airplane lights, cosmic ray hits and hot pixels (camera pixels that glow when they should not) appear in one frame and not the others. After registration, the software finds pixel values that disagree with the rest, excludes them and averages the remainder. This process is called rejection, or sigma clipping.

## Stacking in Astrometrics

Astrometrics runs Siril, a free stacking program, in the background. The app performs these steps:

1. Calibrates the frames with dark, bias and flat frames. See [frames and calibration](frames_and_calibration.md).
2. Sets aside frames not suitable for stacking, such as frames with clouds, trailed stars or a very different sky background.
3. Registers the remaining frames and rejects outlying pixels.
4. Averages the frames and saves the stack as a FITS file.
5. Creates a stretched preview picture that shows faint detail.

Longer frames collect more light, so frames of different exposure lengths do not combine well in one pass. Astrometrics stacks each exposure length as a separate group, scales the groups to match and combines them. A group with too few frames is excluded, and the app states the reason.

## Stacking in the app

In the Image Processing view, select a target and click Stack Frames in the Image Controls panel. A status box shows the running job. When the job ends, the Image Viewer shows the stack.

The stack summary below the viewer shows:

- The number of submitted frames used, and the frames set aside, each with a reason.
- The share of pixels rejected.
- The star width in the stack, compared with the width predicted from the input frames. Wider stars indicate poor alignment.
- A table of each exposure length, with the frames used and the reason any group was excluded.
- Warnings, each with the measured value and the limit it was checked against.

The summary does not grade the stack. For more on these checks, see [judging quality](judging_quality.md).

## Related pages

- [Image Processing and Analysis Tutorial](../user_interface/user_guides/Image_Processing_and_Analysis_Tutorial.md)
- [User manual](../user_interface/user_guides/User_Manual.md)
- [Plate solving](plate_solving.md)
