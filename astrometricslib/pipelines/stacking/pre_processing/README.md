# Stacking pre-processing

This stage checks the light frames and the calibration frames before they are combined. A bad calibration frame marks every light frame in the same way, and that does not average away.

Terms are defined in the [glossary](../../../../documentation/Glossary.md).

## Steps

1. **Compare the gain.** Frames taken at another camera gain have different noise. The most common gain is kept.
2. **Look for clouds and trails.** Each frame is compared with the others of its night. The same stars giving much less light than in the clearest frames, or an uneven sky with dimmer stars, mean cloud. The light the air takes from a low target is allowed for first. Long stars mean trailing. Very wide stars mean poor focus or blur. The width is compared with all nights of the target, so that a whole blurry night is found too. A frame that points off the field is found too. An uneven sky with normal stars is kept, because a glow in a corner does little harm. So is a frame with a satellite streak, because Siril rejects those pixels. A night with few frames is not judged, since nothing shows what is normal.
3. **Compare the sky brightness.** A sudden jump in the sky level means cloud or twilight. A slow change can pass. The sky differs from night to night, so a frame is compared only with frames of its own night, camera gain, camera offset and exposure length. A night that is bright from start to end is not left out.
4. **Check the flats.** Overexposed flats are left out. The noise of the flats is copied into every frame, so a noisy flat is smoothed. The better cure is to take more flats.
5. **Check the darks and biases.** A master is judged by its level, its noise, its number of frames, and signs that light reached the sensor. A dark crossed from edge to edge by a satellite is left out.
6. **Compare settings.** Calibration frames that do not match the light frames, for example in temperature, give a warning.
7. **Compare with the last stack.** When the frames, the calibration frames and the settings are the same, the stack is not made again.

Frames that fail are moved to a folder beside the originals and never deleted. A failed calibration check only warns. When a stack holds no frame of a night, its warnings name the night and the cause.

## Files

| File | Purpose |
| --- | --- |
| `frame_homogeneity.py`, `background_homogeneity.py` | Compare the gain and the sky brightness |
| `frame_set_aside.py`, `set_aside_listing.py` | Find and move bad frames, put them back, and list them with their reasons |
| `star_light.py` | Compares the light of the same stars between frames |
| `blink_pair.py` | Picks a normal frame to compare with a bad one in the viewer |
| `flat_calibration.py` | Checks the flats and smooths a noisy one |
| `calibration_assessment.py`, `dark_defect_judgement.py` | Judge a set of calibration frames, and each dark |
| `stack_calibration_health.py`, `assess_input_quality.py` | Build the checks on the calibration a stack used |
| `exposure_weighting.py` | Chooses how much frames of different lengths count |
| `stack_inputs.py` | Records what a stack was made from and says whether to make it again |
| `sensor_noise.py` | Measures the gain and read noise of a camera from pairs of flats and biases |
| `set_aside_tuning.py`, `dark_current_tuning.py` | Work out limits from stored measurements |

## Related pages

- [Stacking](../../../../documentation/pipelines/stacking.md)
- [Stacking pipeline](../README.md)
- [Processing](../processing/README.md), the next stage
