# Stacking

A single astronomy frame of a faint object is noisy, and it carries flaws from the camera and the telescope. Stacking combines many frames of one target into one cleaner, sharper image. The pipeline first removes the known flaws from each frame, drops frames that are poor, lines the rest up, and averages them. It produces a calibrated stack and a stretched preview picture that shows faint detail.

A target has one stack for each camera, optic and filter, and one more for spectral frames. Imaging and spectral frames are never stacked together.

## Process

:::{admonition} In Python
:class: python-call

- `Astrometrics()` opens the library, and {py:meth}`astrometrics.targets.get("M 13") <astrometricslib.TargetCatalog.get>` reads a target.
- {py:meth}`astrometrics.processing.stacking.run(target) <astrometricslib.StackingPipeline.run>` runs every step below on all frames of the target.
- A page of frames from {py:meth}`astrometrics.targets.frames.query <astrometricslib.TargetFrames.query>`, given as a second argument, limits the stack to those frames.
:::

1. **Match calibration frames.** Calibration frames record the flaws of the camera. A dark frame records the signal that heat adds, a bias frame records the fixed electronic offset of each pixel, and a flat frame records how sensitive each pixel is, which shows dark corners and dust shadows. The pipeline picks the calibration frames that best fit the settings of the light frames. Any substitution is flagged.
2. **Check the calibration frames.** Frames with satellite trails or with overexposed pixels are left out of the masters, the combined calibration frames.
3. **Calibrate the light frames.** The external program Siril builds the masters. The pipeline subtracts the bias and dark signal from each light frame and divides by the flat.

   :::{admonition} Tools used
   :class: tip
   - Calibration and master frames: [Siril](https://siril.readthedocs.io/en/stable/preprocessing/calibration.html), and its [stacking command](https://siril.readthedocs.io/en/stable/preprocessing/stacking.html).
   :::
4. **Screen the frames.** The pipeline compares each frame with the others from the same session. Frames with clouds, trailed stars, a sudden change in sky brightness or a pointing off the field are moved aside with a recorded reason. No frame is deleted.

   :::{admonition} In Python
   :class: python-call

   {py:meth}`astrometrics.processing.stacking.predict(target) <astrometricslib.StackingPipeline.predict>` reports which frames a stack would set aside, without stacking.
   :::
5. **Align and combine.** Frames of different exposure length are stacked in separate groups. Siril finds the stars in each frame, shifts and rotates the frame so that the stars coincide, and averages the frames. A pixel value far from the typical value for that pixel, such as a satellite trail or a cosmic ray hit, is rejected before averaging. Spectral frames are aligned by comparing the frames directly, because they have no usable star pattern.

   :::{admonition} Tools used
   :class: tip
   - Star alignment: [Siril registration](https://siril.readthedocs.io/en/stable/preprocessing/registration.html).
   - Combining with pixel rejection: [Siril stacking](https://siril.readthedocs.io/en/stable/preprocessing/stacking.html).
   :::
6. **Merge the groups.** The group stacks are matched to the largest group, scaled to the same brightness and combined with a weight based on their noise. Edges that fewer frames cover are trimmed.

   :::{admonition} Tools used
   :class: tip
   - Lining up the group stacks: [Siril plate solving](https://siril.readthedocs.io/en/stable/astrometry/platesolving.html) and [Siril registration](https://siril.readthedocs.io/en/stable/preprocessing/registration.html).
   :::
7. **Make the preview.** A stack is linear, so it looks almost black on a screen. The preview removes the sky gradient, balances color, stretches the brightness to lift faint detail and reduces noise. A restack keeps the earlier stack in a separate folder.

   :::{admonition} Tools used
   :class: tip
   - Sky gradient: [GraXpert](https://graxpert.com/).
   - Color balance and stretch: [Siril](https://siril.readthedocs.io/en/stable/).
   - Noise reduction: [Cosmic Clarity](https://www.setiastro.com/).
   :::

   :::{admonition} In Python
   :class: python-call

   {py:attr}`astrometrics.processing.enhancement.run(target, stack) <astrometricslib.ProcessingPipelines.enhancement>` makes the preview again for a stack, an entry of `target.stacks`.
   :::

An unchanged set of frames, calibration frames and settings does not rebuild the stack.

## Results

- A stack file and a stretched preview picture, shown in the Image Processing view.
- A stack summary that lists the frames used, the frames set aside with reasons, the exposure groups and warnings.
- Quality measurements stored for the stack.

:::{admonition} In Python
:class: python-call

- The result of `stacking.run` gives the stack file as `stacked_path` and the number of frames used as `frames_selected`.
- {py:meth}`astrometrics.visualization.plot_image(path) <astrometricslib.Visualization.plot_image>` draws an image file.
- The [stacking notebook](../notebooks/astrometrics/user_guide/02_stacking.ipynb) runs these calls on sample data.
:::

In the desktop app, open Image Processing, pick a target and click Stack Frames. Check Frames, in the Stack Frames menu, shows what the stack would do without stacking. Stack Frames is off when the frames come from more than one camera or optic. The Calibration Library panel in the Observatory Manager shows the calibration sets and their health.

## Quality checks

The pipeline checks that enough frames were kept, that each master was built from enough calibration frames, that the calibration frames fit the light frames, and that the stars in the stack are as sharp as the input frames predict. A failed check appears as a warning in the stack summary. The stack is still built.

## Related pages

- [Images and calibration](../basics/images_and_calibration.md)
- [Astrometry](astrometry.md)
- [Photometry](photometry.md)
- [Quality checks](../introduction/judging_quality.md)
- [Using the libraries](../api/using_the_libraries.md)
- [Stacking images](../tutorials/stacking_images.md)
- [Image Processing](../user_interface/manual/image_processing.md)
