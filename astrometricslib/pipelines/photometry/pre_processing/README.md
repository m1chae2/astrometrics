# Photometry pre-processing

This stage turns the frames into one brightness measurement for each star and frame, with an error bar and a time. It does not decide whether a star is variable.

Terms are defined in the [glossary](../../../../documentation/Glossary.md).

## Steps

1. **Leave out bad frames.** Frames that stacking set aside are skipped, and each is listed with its reason.
2. **Make one list of stars.** The list holds the named stars of the stack and the catalog stars near the edges that the stack trimmed off. Every night measures the same list, so nights can be compared. Two stars too close to separate are measured as one and marked.
3. **Find each star in each frame.** A frame has no plate solution of its own. The pipeline makes a sky map for it from the record of how the stack was lined up, or by matching its stars with the stack. A frame with no map is left out. A guessed position is never used, because a circle on the wrong spot gives a false brightness.
4. **Calibrate the frame.** The master dark (or bias) is subtracted and the frame is divided by the master flat. Stacking's rules choose them, and stacking's Siril step builds them. A flat from another telescope is not used.
5. **Center on the star.** The circle is moved to the center of the star's own light. Even half a pixel off loses some light, and that loss changes as the telescope drifts. A faint star keeps the position from the map, because its own center is mostly noise.
6. **Add up the light.** The light inside the circle is summed, and the sky, measured in a ring around it, is subtracted. The result is divided by the exposure time. Saturation is judged on the raw pixels.
7. **Work out the error.** The error comes from the light of the star, the sky, the dark signal and the noise of the camera, which is read from the camera profile. Where the flat dims a place, each step of the number there holds fewer particles of light, and the error counts that.
8. **Convert the time.** The time is the middle of the exposure, corrected for the motion of Earth around the Sun. A frame with no usable capture time is left out and never given another time.

All stars of a frame are measured together, on the graphics card when there is a suitable one and on the processor otherwise.

## Files

| File | Purpose |
| --- | --- |
| `skip_set_aside_frames.py` | Leaves out the frames stacking set aside |
| `stack_star_list.py` | Makes the list of stars |
| `stack_frame_maps.py`, `frame_mapping.py` | Give each frame its sky map and use it to place the stars |
| `run_calibration.py` | Chooses and builds the calibration frames of a run |
| `pixel_calibration.py` | Takes the dark and the flat out of a frame |
| `run_frame_measurement.py` | Measures all frames, several at a time |
| `batch_aperture_photometry.py`, `gpu_aperture_photometry.py` | Measure all stars of a frame, on the processor or the graphics card |
| `frame_photometry.py` | Reads the times of a frame, centers a star and works out its error |
| `detector_noise.py` | Finds the gain and read noise of the camera |
| `observation_times.py` | Converts the times |
| `assess_input_quality.py` | Says how complete and clean the measurements of a star are |

## Related pages

- [Photometry](../../../../documentation/pipelines/photometry.md)
- [Photometry pipeline](../README.md)
- [Processing](../processing/README.md), the next stage
