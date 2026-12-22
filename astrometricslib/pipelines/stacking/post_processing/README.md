# Stacking post-processing

This stage judges the finished stack, measures it and makes a picture of it. It trims thin edges and may turn the stack by a quarter turn, but it never changes a pixel value.

Terms are defined in the [glossary](../../../../documentation/Glossary.md).

## Judging the stack

- **Checks.** The pipeline checks for blank areas, saturated stars, many rejected pixels and stars wider than the frames predict. A failed check is a warning.
- **Noise.** The noise is measured in empty patches of sky. The same patches serve every later stack of the target with the same equipment, so two stacks can be compared. A stack much noisier than its frames predict holds noise that more frames do not remove.
- **Two halves.** Two stacks, each of half the frames, are subtracted. What they share cancels and the random noise stays.
- **Frames.** Each frame gets its weight, and its turn and shift are recorded. They show drift and poor polar alignment.

## Making the picture

A stack looks almost black on a screen, because most detail lies just above the sky. These steps run on a copy:

1. **Remove the sky gradient.** A weak one is fitted as a plane. A strong one goes to the program GraXpert, which can mistake a large nebula for sky.
2. **Balance the colors** of a color stack by comparing its stars with a catalog. A channel with wider stars is sharpened first, so stars get no colored rings.
3. **Stretch.** A curve lifts the faint detail. A faint target gets a lighter sky than a bright one.
4. **Remove noise** with the program Cosmic Clarity. This comes after the stretch, which would otherwise bring the noise back.
5. **Tone the stars**, so bright and faint stars look different again.
6. **Protect bright objects.** Small bright objects, such as the ring of M 57, keep their detail. The Moon gets a stretch of its own.

A sharp monochrome stack can also take its color from a color stack of the same target. A step that fails is skipped with a warning, and the picture is made without it.

## Files

| File | Purpose |
| --- | --- |
| `assess_output_quality.py`, `stack_quality.py`, `exposure_saturation.py`, `exposure_group_report.py` | Check the stack and describe its exposure groups |
| `record_quality.py`, `record_science.py`, `calibration_record.py` | Store the measurements and the calibration used |
| `stack_noise.py`, `empty_apertures.py`, `aperture_placement.py`, `aperture_storage.py`, `aperture_size_noise.py`, `stack_image.py` | Choose the empty patches and measure the noise in them |
| `expected_noise.py`, `normalization_scale.py`, `flat_noise_contribution.py` | Work out the noise to expect |
| `depth_limits.py` | Says how faint a stack reaches |
| `difference_noise.py`, `odd_even_apertures.py`, `half_pattern.py` | Compare two halves of the frames |
| `stack_membership.py`, `field_rotation.py`, `registration_shifts.py` | Record the weight, turn and shift of each frame |
| `stack_star_shape.py`, `background_gradient.py` | Measure the star shapes and the sky |
| `stack_crop.py`, `quarter_turn.py`, `display_turn.py` | Trim and turn the stack, and turn a raw frame on screen to match |
| `previous_stack.py`, `interrupted_jobs.py` | Keep the last stack and restore it after a failure |
| `stack_measurement.py`, `stack_quality_report.py`, `stack_comparison.py` | Report on a stack and compare two |
| `stack_preview.py`, `preview_remake.py`, `preview_settings.py`, `preview_steps.py`, `preview_notices.py`, `viewer_copy_check.py` | Make the picture, record how it was made and check it |
| `sky_plane.py`, `preview_graxpert.py` | Remove the sky gradient |
| `preview_color.py`, `star_width_match.py`, `sun_like_balance.py`, `sky_levelling.py` | Balance the colors |
| `sky_level.py`, `stretch_sky.py`, `starnet_stretch.py`, `star_tone.py`, `preview_cosmic_clarity.py` | Stretch the picture, tone the stars and remove noise |
| `bright_object.py`, `masked_stretch.py`, `cluster_nebula.py`, `bright_object_choices.py` | Protect bright objects |
| `color_from_other_stack.py`, `solution_alignment.py`, `star_color_measurement.py` | Take the color from another stack |
| `registration_step_tuning.py`, `stack_blank_tuning.py` | Work out limits from stored measurements |

## Related pages

- [Stacking](../../../../documentation/pipelines/stacking.md)
- [Stacking pipeline](../README.md)
- [Processing](../processing/README.md), the stage before
- [Shared quality measurements](../../shared/quality/README.md)
