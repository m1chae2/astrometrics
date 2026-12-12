# What the app keeps track of

A target has frames. Frames become a stack. A stack is solved against the sky and yields stars. Stars yield light curves and spectra. At every step the app also stores the quality of the result. For the functions that use these items, see [what Astrometrics does](what_astrometrics_does.md).

## Overview

```{mermaid}
flowchart LR
    SETUP["Equipment setup"] --> FRAME["Frames"]
    TARGET["Target"] --> FRAME
    CAL["Calibration frames"] --> STACK
    FRAME --> STACK["Stack"]
    STACK --> SOLVE["Plate solution"]
    SOLVE --> STAR["Stars"]
    STAR --> LC["Light curves"]
    STAR --> SPEC["Spectra"]
    PLAN["Observation plan"] --> NIGHT["Observing session"]
    NIGHT --> FRAME
    STACK -.-> Q["Quality measurements and limits"]
    SOLVE -.-> Q
    LC -.-> Q
    SPEC -.-> Q
```

Solid arrows show which item feeds which. Dotted arrows show where the app measures quality.

## The models

| Concept | What it holds | Made and used by | In the code |
|---|---|---|---|
| Target | The object to be imaged: name, sky position and type, such as galaxy or star. It owns its frames and stacks. | Created by the user. Every later step reads it. | `Target` |
| Frame | One exposure and its header facts: time, exposure length, gain, filter, camera and sky altitude. Its role is light, dark, flat or bias. | The capture software writes the file. The app reads the header and measures the frame. | `FrameRecord` |
| Equipment setup | A telescope, camera, filter wheel, mount and focuser used together. Each filter is listed, and a grating counts as a filter. | Described once by the user. Frames refer to it, and limits are set from it. | `ObservatoryConfiguration` |
| Camera profile | Facts about one camera, such as saturation level, gain and read noise. | Measured from flat and bias frames. Photometry uses it for brightness uncertainty. | `camera_profile.py` |
| Stack | One combined image from many frames, for one setup and filter. A spectrum stack is also a stack. | Made by [stacking](../pipelines/stacking.md). Later steps start here. | `StackConfigurationResult` |
| Plate solution | Where the image points: center, pixel size on the sky and rotation, plus the full map from pixels to sky. | Made by [plate solving](../pipelines/astrometry.md). Star matching requires it. | `PlateSolution` |
| Star | One star in a stack: names, sky position, catalog match and measurements. | Made when the app finds and matches stars. [Photometry](../pipelines/photometry.md) and [spectroscopy](../pipelines/spectroscopy.md) add to it. | `StellarObject` |
| Light curve | A star's brightness over time, with an uncertainty for each point. | Part of a star's photometry result. | `PhotometryResult` |
| Spectrum | A star's light by wavelength, with its best-matching star type. | Part of a star's spectroscopy result. | `SpectroscopyResult` |
| Quality measurement | One measured number about a frame, stack or run, such as star width or sky brightness. It carries an uncertainty and a label: measured, assumed or not measured. | Made at every step. Read by [quality checks](judging_quality.md). | `QualityMeasurement` |
| Limit | The value a measurement is compared with, its unit and the source of the value. | Set from the equipment and from tests on real data. | `QualityLimit` |
| Observation plan | The intended capture: a field, framing and rows of exposures. Its status is planned, suggested or complete. | Made by planning. The night executes it. | `ObservationPackage` |
| Observing session | One night at the telescope: the plan, target order, guiding, weather and frame count. | Made by observatory control. | `ObservationSession` |

## Two kinds of session

An observing session is the live night: equipment, guiding, weather and the queue of targets. It belongs to observatory control.

An imaging night is a group of frames taken on the same date, read from their headers. Image processing uses it to sort and weigh frames. It does not require the telescope.

## Evidence labels

The app labels how well each limit is supported:

- **Measured.** A test on real data chose or confirmed the value.
- **Partly measured.** The test is incomplete, for example one target or a small sample.
- **Design estimate.** A reasoned choice that has not been measured. The Observatory Manager displays this label as "Tentative."

A value that could not be measured is marked as not measured, with the reason, and is never shown as a default number. See [how the app judges quality](judging_quality.md).

## Data flow

Example: a 75 mm refractor, a mono camera and a Star Analyzer grating.

1. The night produces frames. Each is stored with its equipment setup and header facts. The app measures each frame, for example star width and sky brightness.
2. Light frames, with the dark, bias and flat frames, become a stack with its own quality summary.
3. Plate solving gives the stack a sky map and its own quality summary.
4. Stars in the stack are matched to a catalog. Each match is a star record.
5. A normal stack gives each star a light curve. A grating stack gives each star a spectrum.

Each step keeps the results of the previous step. A star's record names its stack, and the stack names its frames and setup, so an unexpected result can be traced back.

## Related pages

- [What Astrometrics does](what_astrometrics_does.md)
- [Quality checks](judging_quality.md)
- [Glossary](../Glossary.md)
