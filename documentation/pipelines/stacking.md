# Stacking

A single frame of a faint object is noisy and carries camera flaws. Stacking combines many frames of one target into one cleaner, sharper image. The pipeline removes the known flaws from each frame, sets aside poor frames, lines up the rest and averages them. It produces a calibrated stack and a stretched preview image that shows faint detail. A target has one stack for each camera, optic and filter, and one for spectral frames. This page explains the processing steps, the results, the desktop app controls and the quality checks of stacking.

:::{figure} ../_static/diagrams/stacking.svg
:alt: The seven steps of stacking, from calibration frames and light frames to a calibrated stack and a preview stored in the library.
:width: 100%

The steps of stacking, in order. A dashed box holds the frames a step sets aside.
:::

## Process

:::{admonition} In Python
:class: python-call

- `Astrometrics()` opens the library. While the app is open, run changes through `app.astrometrics` instead ([Working with the running app](../api/using_the_libraries.md#working-with-the-running-app)).
- {py:meth}`astrometrics.targets.get("M 13") <astrometricslib.TargetCatalog.get>` reads a target.
- {py:meth}`astrometrics.processing.stacking.run(target) <astrometricslib.StackingPipeline.run>` runs every step below. A page of frames from {py:meth}`astrometrics.targets.frames.query <astrometricslib.TargetFrames.query>`, given as `frames=`, limits the stack to those frames.
- `run(..., save=False)` works for every pipeline. It returns the result and leaves the library as it was ([Trying a run without saving](../api/using_the_libraries.md#trying-a-run-without-saving)).
:::

1. **Match calibration frames.** The pipeline picks the [dark, bias and flat frames](../basics/images_and_calibration.md) that best match the light frames, and flags any that differ, such as in gain or sensor temperature.
2. **Check the calibration frames.** Calibration frames with satellite streaks or overexposed pixels are left out.
3. **Calibrate the light frames.** The program Siril combines the calibration frames of each kind into one master frame. It then subtracts the bias and dark signal from each light frame and divides by the flat. Learn more: [*Astronomy 2e*, 6.3 Visible-Light Detectors and Instruments](https://openstax.org/books/astronomy-2e/pages/6-3-visible-light-detectors-and-instruments).

   :::{admonition} Tools used
   :class: tip
   - Calibration and master frames: [Siril](https://siril.readthedocs.io/en/stable/preprocessing/calibration.html), and its [stacking command](https://siril.readthedocs.io/en/stable/preprocessing/stacking.html).
   :::
4. **Screen the frames.** The pipeline compares each frame with the others from the same night. Frames with clouds, trailed stars, a sudden change in sky brightness or a pointing off the field are set aside with a recorded reason, not deleted. Clouds show as lost starlight: the same stars give much less light than in the clearest frames of that night, after allowing for the light the air takes from a low target. New frames are checked the same way as they arrive, so the verdict on a frame can change once clearer frames follow. You can put a set-aside frame back. Every later stack then uses it, even if it fails one of these checks, and the job log says which. That can make the stack worse. Only a frame that cannot be read or lined up with the others is still left out.

   :::{admonition} In Python
   :class: python-call

   - {py:meth}`astrometrics.processing.stacking.check_frames(target) <astrometricslib.StackingPipeline.check_frames>` reports which frames a stack would set aside, without stacking.
   - {py:meth}`astrometrics.targets.frames.restore(frames) <astrometricslib.TargetFrames.restore>` puts set-aside frames back.
   :::
5. **Align and combine.** Frames of different exposure lengths form separate groups, because each length needs dark frames of the same length. Frames taken with different camera settings, such as the ISO or the offset, are kept apart for the same reason. Each group is aligned and combined in one of two ways. Learn more: [*Introductory Statistics 2e*, 7.1 The Central Limit Theorem for Sample Means (Averages)](https://openstax.org/books/introductory-statistics-2e/pages/7-1-the-central-limit-theorem-for-sample-means-averages) and [*Introductory Statistics 2e*, 12.6 Outliers](https://openstax.org/books/introductory-statistics-2e/pages/12-6-outliers).

   **5a. Imaging frames.** Siril finds the stars in each frame, shifts and rotates the frame so that the stars coincide, and averages the frames. A pixel value far from the typical value, such as a satellite streak or a cosmic ray hit, is rejected first.

   **5b. Spectral frames.** The frames are aligned by comparing them directly, because they have no usable star pattern. They are then combined in the same way.

   :::{admonition} Tools used
   :class: tip
   - Star alignment: [Siril registration](https://siril.readthedocs.io/en/stable/preprocessing/registration.html).
   - Combining with pixel rejection: [Siril stacking](https://siril.readthedocs.io/en/stable/preprocessing/stacking.html).
   :::
6. **Merge the groups.** The group stacks are matched to the largest group, scaled to the same brightness and combined with a weight based on their noise. Their sky backgrounds are matched as well, so that no step shows where one group ends. The sky of the largest group is kept, unless the sky of another group is clearly more even. Only the difference between groups is removed, so a galaxy or nebula that every group shows stays. Edges that fewer frames cover are trimmed. In a spectral stack, the overexposed parts of a spectrum are left out of a group, and the shorter exposures fill them in.

   :::{admonition} Tools used
   :class: tip
   - Lining up the group stacks: [Siril plate solving](https://siril.readthedocs.io/en/stable/astrometry/platesolving.html) and [Siril registration](https://siril.readthedocs.io/en/stable/preprocessing/registration.html).
   :::
7. **Make the preview.** A stack looks almost black on a screen. The preview removes the sky gradient, balances color, sharpens the bright parts of nebulas and galaxies, stretches the brightness to lift faint detail and reduces noise. Only the preview is sharpened, never the stack.

   :::{admonition} Tools used
   :class: tip
   - Sky gradient: [GraXpert](https://graxpert.com/).
   - Color balance, sharpening and stretch: [Siril](https://siril.readthedocs.io/en/stable/).
   - Stars taken out before the sharpening: [StarNet](https://starnetastro.com/).
   - Noise reduction: [Cosmic Clarity](https://www.setiastro.com/).
   :::

   :::{admonition} In Python
   :class: python-call

   - {py:attr}`astrometrics.processing.enhancement.run(stack) <astrometricslib.ProcessingPipelines.enhancement>` makes the preview again for a stack, an entry of `target.stacks`.
   :::

## Results

- A stack file and a stretched preview image.
- A stack summary that lists the frames used, the frames set aside with reasons, and warnings.
- A forecast, when you ask for one: how much less noise the stack would have after more exposures, and whether more time still helps. It uses stored numbers and opens no frame.

:::{admonition} In Python
:class: python-call

- {py:meth}`astrometrics.processing.stacking.run <astrometricslib.StackingPipeline.run>` returns the stack it made, with its file and the number of frames used.
- {py:meth}`astrometrics.processing.stacking.check_frames(target, planned=plan) <astrometricslib.StackingPipeline.check_frames>` gives the forecast for a {py:class}`PlannedExposures(count=36, exposure_s=300) <astrometricslib.PlannedExposures>`, in its `forecast`.
- {py:meth}`astrometrics.processing.stacking.predict_signal_to_noise(target, [3600, 14400]) <astrometricslib.StackingPipeline.predict_signal_to_noise>` gives how clear faint stars would be with 1 or 4 hours in total, compared with the stack you have.
- {py:meth}`astrometrics.processing.stacking.measure_noise_curve(target) <astrometricslib.StackingPipeline.measure_noise_curve>` shows whether more frames still help. It stacks half of the frames, then all of them, and compares how clear faint stars are. Twice the frames can make them at most about 41 percent clearer. It takes a minute or two for 100 frames and leaves your stack as it is.
- {py:meth}`astrometrics.calibration.match(frames) <astrometricslib.CalibrationCatalog.match>` names the dark, bias and flat files that fit your frames.
- {py:meth}`astrometrics.processing.stacking.compare(target) <astrometricslib.StackingPipeline.compare>` compares the stack with the one it replaced.
- {py:meth}`astrometrics.visualization.plot_image(path) <astrometricslib.Visualization.plot_image>` draws an image file.
- The [stacking notebook](../notebooks/astrometrics/user_guide/02_stacking.ipynb) runs these calls on sample data.
:::

## In the desktop app

Open the Image Processing view, pick a target and click Stack Frames. Check Frames, in the Stack Frames menu, shows what the stack would do without stacking. Post Process Target, in the same menu, makes the preview again from the existing stack. Stack Frames is grayed out when the frames come from more than one camera or optic.

## Quality checks

The pipeline checks that enough frames were kept, that each master has enough calibration frames, that the calibration frames fit the light frames, that the brightest star, or in a spectral stack the brightest spectrum, is not too bright for the exposure, that the stars in the frames are not stretched, and that the stars are as sharp as the input frames predict. The checks of darks, temperature and clipping speak of the frames that are in the stack, not of the ones left out. A failed check is kept with the stack and in the job log, and the stack is still built. The stack summary in the app names only what is wrong with the result, such as flats that do not match or stretched stars.

## Summary

- Stacking combines many frames of one target into a calibrated stack and a stretched preview.
- The pipeline calibrates each frame, sets aside poor frames, aligns the rest and averages them.
- Quality checks appear as warnings in the stack summary, and the stack is still built.

## Sections

- [Images and calibration](../basics/images_and_calibration.md)
- [Astrometry](astrometry.md)
- [Photometry](photometry.md)
- [Spectroscopy](spectroscopy.md)
- [Asteroid detection](asteroid_detection.md)
- [Quality checks](../introduction/judging_quality.md)
- [Using the libraries](../api/using_the_libraries.md)
- [Image Processing](../user_interface/manual/image_processing.md)
- [Stacking images](../tutorials/stacking_images.md)
