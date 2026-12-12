# Frames and calibration

## What a frame is

A frame is one exposure from a camera, saved as one file. Most astronomy cameras save frames in FITS, the standard astronomy image format. A FITS file holds the pixel values and a header, which lists facts about the exposure such as exposure time, filter and sensor temperature.

A frame of the sky is a light frame. An ASI 533MM Pro takes light frames through the Luminance filter or the Star Analyzer 200 grating. Light frames hold the stars and also unwanted signal from the camera and optics.

## Calibration frames

Every light frame carries three kinds of unwanted signal. Each has its own calibration frame.

| Frame | Acquisition | Signal removed |
| --- | --- | --- |
| Dark | Cover the telescope. Use the same exposure time and sensor temperature as the lights. | Heat noise, including hot pixels. The sensor produces a faint glow of its own. |
| Bias | Cover the telescope. Use the shortest exposure the camera allows. | The fixed offset the camera electronics add to every pixel. |
| Flat | Point at an evenly lit surface or a twilight sky. Use the same filter and focus as the lights. | Dust shadows and dark corners (vignetting). |

Darks and bias frames are subtracted from the lights. Flats are divided into them. A single calibration frame is noisy, so many are averaged into a master frame, which adds little noise back.

## Matching calibration to light frames

A calibration frame is valid only if it was taken under the same conditions as the light frame. These settings must match:

- **Exposure time** for darks.
- **Sensor temperature** for darks. Heat noise grows fast as the sensor warms. A cooled camera holds the same temperature every night.
- **Gain and offset** for darks, bias frames and flats.
- **Filter** for flats. Each filter has its own dust shadows, so a Luminance flat does not fit a frame taken through the grating.
- **Focus and camera angle** for flats. Dust shadows move when the camera rotates.

Flats must be retaken after a change of focus or any other change in the optical train.

## Calibration handling in Astrometrics

Astrometrics keeps a calibration library. When darks, bias frames and flats are added, the app sorts them by camera, temperature, filter and exposure. At stacking, it selects the best match for each group of lights. No separate calibration step is needed.

Before stacking, the app sets aside frames that would degrade the result:

- Trailed or smeared stars, for example from a bump or a guiding slip.
- Clouds, where far fewer stars show and the sky is brighter.
- Out of focus or off the field.
- A different gain or sky background.

Set-aside frames move to an `_excluded` folder. They are not deleted.

## Locations in the app

- **Observatory Manager, Calibration Library.** Select a camera. The Darks, Biases and Flats tabs show how many sets exist. A Health column shows OK, Warning or Not checked, with the reason.
- **Image Processing, Data tab.** The Session Frames table has one row for each filter and exposure length. The Library Match column shows how many matching darks the library has, or Missing. If it shows Missing, take or add those darks before stacking.
- **Check Frames.** In the Stack Frames menu, Check Frames shows what stacking would do without stacking. It lists which frames it would set aside and why, and which darks, bias frames and flats it would use, with a warning for a near match.
- **Stack Summary and frame timeline.** After stacking, the summary gives the number of frames used and why others were set aside. The timeline shows each frame as a small square marked Included, Flagged or Set aside.

## Related pages

- [Stacking](stacking.md)
- [Judging quality](judging_quality.md)
- [Image processing tutorial](../user_interface/user_guides/Image_Processing_and_Analysis_Tutorial.md)
