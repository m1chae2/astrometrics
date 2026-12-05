# Stacking Validation and Tuning

*Version 1.0 · 2026-10-15 · Status: current*

This file lists the evidence behind the tuned numbers of the stacking pipeline: the limits, thresholds and defaults that the method documents state without proof. Each entry names the setting, the data you need, the library calls that produce the number, what we measured, and how to tune the setting on your own equipment. It is written for two readers: a learner who wants to see how a number was found, and a reviewer who wants to repeat the check. Terms are defined in the [glossary](../../Glossary.md), and the status labels (Measured, Partly measured, Design estimate) are explained in [index.md](index.md).

Every Python example assumes the library is installed and configured with your own frame library. `astro = Astrometrics()` reads your configuration, and target names such as `"M 27"` stand for targets in your library. Functions marked "internal" are not part of the public API: they are named so you can repeat a measurement exactly, and they may change. FITS files are opened with `memmap=False` so that no file handle stays open.

## Measured and partly measured values

### STK-01

**Which frames the set-aside check moves (clouds, trailed stars and a wrong pointing)**

- **Claim:** The set-aside check is a cloud and target alignment check. Within one session, half the median star count separates clouded frames from clear ones, and, as a cloud check on star quality, a star-elongation limit of 1.32 (long star width over short), applied only when a frame is also 0.12 above the session median (0.22 for a color camera), separates trailed frames from round ones. Every capture setting (camera, optic, filter, exposure and gain) is judged in its own sessions, and the star limits use the larger of the session median and the target's other sessions taken the same way. Two further rules set frames aside: an uneven sky across the frame (a cloud check, thin cloud, STK-D72) and a center far from the session's main field (an alignment check, STK-D73). A batch of eight frames is enough for a stable median. Each rule may set aside at most a quarter of a batch (STK-03).
- **Settings it supports:**
  - code constant `CLOUD_STAR_FRACTION` = 0.5 in `pipelines/stacking/pre_processing/frame_set_aside.py` (changing it means editing the code). Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.stacking.pre_processing.frame_set_aside.CLOUD_STAR_FRACTION -->
  - code constant `TRAILED_ELONGATION_LIMIT` = 1.32 in the same file. Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.stacking.pre_processing.frame_set_aside.TRAILED_ELONGATION_LIMIT -->
  - code constant `ELONGATION_RISE_ABOVE_MEDIAN` = 0.12 in the same file. Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.stacking.pre_processing.frame_set_aside.ELONGATION_RISE_ABOVE_MEDIAN -->
  - code constant `ELONGATION_RISE_SIGMAS` = 2.7 in `pipelines/stacking/pre_processing/set_aside_tuning.py`: the rise in robust spreads that the tuner uses. Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.stacking.pre_processing.set_aside_tuning.ELONGATION_RISE_SIGMAS -->
  - code constant `MINIMUM_FRAMES_TO_JUDGE` = 8 in the same file. Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.stacking.pre_processing.frame_set_aside.MINIMUM_FRAMES_TO_JUDGE -->
  - code constant `CLOUD_SKY_MULTIPLE` = 1.15 in the same file (it changes only the wording of the reason). Relation: sanity check only; it is a warning threshold and blocks nothing. <!-- impl: astrometricslib.pipelines.stacking.pre_processing.frame_set_aside.CLOUD_SKY_MULTIPLE -->
  - on/off: config key `[Processing.Siril] set_aside_bad_frames_enabled` (default `true`). Relation: sanity check only; it is a warning threshold and blocks nothing.
- **Status:** Partly measured. The limits sit between clean and bad frames of one target and a few M 27 sessions, with only two clouded and two trailed frames as known bad cases. Since 2026-11-20 trailing is judged on the stored `frame.star_elongation`; that rule is Partly measured on NGC 7331 (123 frames, five trailed) and 21 sessions of one monochrome camera.
- **Data you need:** At least one session of 20 or more monochrome light frames of one field (same camera, filter and exposure), in which you can tell by eye which frames had cloud or poor tracking. A session that clouds over part way through, or one with a known mount drift, is ideal.
- **Procedure:**
  1. Measure every frame of the session and look at the star count and sky level of each, and its stored star elongation (`frame.star_elongation`).
  2. Ask what the set-aside check would move, without moving anything.
  3. Compare the frames it would move with the frames you judged bad by eye.

  ```python
  from astrometricslib import Astrometrics

  astro = Astrometrics()
  diagnostics = astro.quality
  # Step 1: per-frame star count, star width and sky level for one session.
  check = diagnostics.measure_frames(
      "M 27", kind="raw_check", filter_name="L", since="2026-09-24T18:00", until="2026-09-25T06:00", limit=300
  )
  for row in check.frames:
      print(row.get("path"), row.get("star_count"), row.get("fwhm_px"), row.get("sky_median_adu"))
  # Step 2: what the set-aside check would move, and why. Nothing is moved.
  preview = astro.processing.stacking.predict(astro.targets.get("M 27"))
  for frame in preview.set_aside:
      print(frame.path, frame.reason)
  print(preview.warnings)
  ```

  `QualityFrames.measure` <!-- impl: astrometricslib.api._quality_frames.QualityFrames.measure --> runs the same measurement (`measure_raw_frame`, internal function, not part of the public API; may change) <!-- impl: astrometricslib.pipelines.shared.quality.raw_frame_check.measure_raw_frame --> and the same judgment (`judge_batch`, internal function, not part of the public API; may change) <!-- impl: astrometricslib.pipelines.stacking.pre_processing.frame_set_aside.judge_batch --> as the stacker.
- **Acceptance criterion:** A good limit moves every frame you judged bad and none you judged good. For the batch-size check, the median star count of every run of eight consecutive clean frames stays well inside the factor of 2 that the star limit allows.
- **What to look at:** Each frame's star count divided by the session median (no units; clear frames sit near 1), its star elongation (long width over short width, 1.0 for a circle), and its sky level divided by the session median. A good limit moves every frame you judged bad and none you judged good. For the batch-size check, take the median star count of every run of eight consecutive clean frames and compare it with the median of the whole session: the spread should stay well inside the factor of 2 that the star limit allows.
- **Our result:** On a 56-frame monochrome target of 2026-10-02 (target name not recorded):

  | Measurement | Clean frames | Bad frames |
  | --- | --- | --- |
  | Detected stars (median 3,348) | 3,076 to 3,651 (0.92 to 1.09 of the median) | 1,245 (0.37) and 203 (0.06), shot as cloud thickened |
  | Sky level, times the median | at most 1.09, with the moon rising | 2.25 and 3.52 (the two clouded frames) |
  | Median star roundness | 0.87 to 0.99 | 0.44 and 0.65 (mount drift) |

  These roundness numbers were measured with the earlier test, which used the x and y widths only and was replaced on 2026-11-20 (see the next paragraph). The mildest cloud frame held 2,966 stars (0.89) with the sky 1.17 times normal and stays in the stack. A frame with one 4 arcsec guiding spike (roundness 0.90) stays. On the M 27 session of 2026-09-24 (median roundness 0.90), the fixed 0.80 limit alone moved nine of 40 frames. The 0.15 drop (a cut-off of 0.75 there) moves the five clearly trailed frames (0.47, 0.49, 0.55, 0.71, 0.74) and keeps four mildly elongated ones. Batch size: on the 2026-10-02 target the median of any eight consecutive clean frames stayed within 3.9% of the whole session's; on four older M 27 sessions (18 to 60 frames) it stayed within 5.8% to 18.3%.
  **Star elongation instead of roundness (2026-11-20).** The old roundness took the x and y widths of the 150 brightest peaks and no cross term, so it missed trails at an angle: NGC 7331 L_037 (elongation 1.58) read 0.93, and L_123 (1.64) read 0.87. The stored `frame.star_elongation` (full second moments of isolated, unsaturated stars) ranks them correctly. The tuner (`stacking.trailed_elongation_limits`) gives, on 21 sessions and 675 frames of the ZWO ASI533MM Pro, a library median of 1.096, a spread inside sessions of 0.045, a rise of 0.22 (five spreads) and a fixed limit of 1.32. Read-only preview on NGC 7331 (123 frames, session median 1.096): trailed frames 031 (1.39), 037 (1.58), 112 (1.35) and 123 (1.64) move; 120 (1.306) is just under the limit (it moves for its uneven sky). M 52 of 2026-10-02: the earlier two "drift" frames 001 and 002 are round by elongation (1.15 and 1.06, stars 1.97 px wide); 001 moves for its star count (783 against 3,348) and 002 stays, so the old roundness of 0.65 was a misreading. M 27 session of 2026-09-24 (40 frames, median 1.29, limit 1.51): frames 050 (1.60), 051 (4.38), 062 (1.71) and 072 (1.58), set aside earlier, move again, as do 035, 039, 055 and 074; 044, 056 (1.14 and 1.21) and 058 (no stars measured) no longer move. A second 10-frame session of that night breaks the rule for four frames, over the cap, and moves none.
  **Library-wide re-run (2026-11-20).** A read-only preview of 37 targets (3,796 frames, both cameras, every gain) on a copy of the library, with each frame measured once and the rules re-applied from the cached measurements. Trailing: the frames between the session median + 0.10 and + 0.30 of ten sessions with a median above 1.2 were drawn as star cut-outs. M 27 of 2026-09-24 frames 057 and 059 (+0.14 and +0.13), M 27 (ASI, earlier) 017 and 020 (+0.14, +0.15), M 106 frames 002 and 021 (+0.15, +0.21) and NGC 2903 frame 015 (+0.12, doubled stars) show stretched stars; NGC 2403 frames 022 and 028 (+0.11, +0.08) look like the rest of their session. The mono rise is therefore 0.12 (2.7 spreads of 0.045); the color rise stays 0.22 because NGC 6888 frame 113 (+0.20) is round while M 106 frame 021 (+0.21) is trailed. NGC 6888 frame 078 shows a faint tail on every star at the session median (1.16): a jump during the exposure that the elongation does not see. Set-aside counts over the 37 targets with the final rules (uneven sky is cloud only below the transparency limit of its own session; one main pointing, with a second field set aside as "Other field"; every capture setting judged; elongation rise 0.12 mono and 0.22 color): 234 frames, against 284 under the earlier rules. NGC 7331 35 to 29 (6 flagged), M 81 26 to 5 (21 flagged), NGC 6888 12 to 0 (12 flagged), M 31 50 to 50, M 27 17 to 23, M 101 13 to 14, M 42 10 to 8, M 45 7 to 7 (4 as "Other field"), M 52 10 to 8 (8 as "Other field"), NGC 4438 18 to 17 (11 as "Other field"). The counts are not yet checked by eye.
- **Verdict:** Not judged.
- **Limits:** Two clouded and two trailed frames make a small set of known bad cases. The sessions are all from the ZWO ASI533MM Pro (a monochrome camera). The 1.15 sky multiple only changes the text of the reason. `frame.set_aside_roundness` is retired (no new rows since 2026-11-20; old rows stay). Since 2026-10-24 the `frame.set_aside_sky_median_adu` row of a frame the step moved carries `action_taken` = `frame moved to _excluded/: <kind> (<reason>)` (a processing decision is its measurement plus the action taken). Rows written before this date lack it; for those frames `TargetFrames.get_set_aside` falls back to the folder's `excluded_frames.json` and says so (`reason_source`: stored_row, manifest, folder_only). The limits are untouched.
- **To tune for your setup:** If good frames are moved, raise `TRAILED_ELONGATION_LIMIT` or `ELONGATION_RISE_ABOVE_MEDIAN`; if clouded frames stay, raise `CLOUD_STAR_FRACTION`. Re-run step 2 after each change. If your sessions are short, check the eight-frame spread before lowering `MINIMUM_FRAMES_TO_JUDGE`. Tuner `stacking.trailed_elongation_limits` sets both limits at 5 robust deviations above the stored star elongation of the camera's sessions (the spread taken inside sessions); `build/config/tune_parameters.py` runs it.
- **Regenerate with:** No script; measured by hand with the calls above (dates in the result).
- **Guarded by tests:** `astrometricslib/pipelines/stacking/test/test_frame_set_aside.py` and `test_frame_set_aside_gate.py` check the rules on made-up batches.
- **Raw record:** None kept.

### STK-02

**The elongation allowance for color cameras**

- **Claim:** A color (Bayer) camera with small, coarsely sampled stars measured roundness less steadily, so the earlier roundness test needed a drop of 0.20 below the session median instead of 0.15. Since 2026-11-20 trailing is judged on the stored star elongation, measured on 2 x 2 super-pixels for a raw mosaic, and the color allowance is 0.22 (the mono one is 0.12 since 2026-11-20; see STK-01).
- **Settings it supports:**
  - code constant `COLOUR_CAMERA_ELONGATION_RISE_ABOVE_MEDIAN` = 0.22 in `pipelines/stacking/pre_processing/frame_set_aside.py` (changing it means editing the code). Relation: sanity check only; it is a warning threshold and blocks nothing. <!-- impl: astrometricslib.pipelines.stacking.pre_processing.frame_set_aside.COLOUR_CAMERA_ELONGATION_RISE_ABOVE_MEDIAN -->
- **Status:** Measured. 667 frames of eight Nikon D5300 targets, with four monochrome targets as controls.
- **Data you need:** Several sessions from a color camera whose FITS headers carry a `BAYERPAT` keyword, with stars 2 to 3 pixels wide, and a list of the frames you judge bad by eye (for example satellites, dawn, cloud).
- **Procedure:**
  1. Run the set-aside preview of STK-01 on each target.
  2. For each frame it would move, note how far its roundness sits below its session median.
  3. Check that every frame you judged bad sits at least 0.20 below its median, and look at the thumbnails of the frames between 0.15 and 0.20 below.
- **Acceptance criterion:** The allowance is the largest one that still catches every bad frame.
- **What to look at:** The drop below the session median for each moved frame (no units). The right allowance is the largest one that still catches every bad frame.
- **Our result:** On 667 frames of eight Nikon D5300 targets (checked again on 2026-10-13), session medians were 0.73 to 0.97, against 0.97 to 0.99 on the mono ZWO ASI533MM Pro. The 37 frames moved on 2026-10-12 with 0.15 included 14 that sat 0.15 to 0.20 below their median with nothing visibly wrong. The 13 clearly bad frames (the dawn run of NGC 6888 frames 159 to 168, NGC 6888 008, M 106 035 and 018, NGC 2024 004) sat 0.20 to 0.45 below their medians; 0.25 would miss two of them. No frame kept before is caught now, and the mono controls (M 13, M 57, NGC 7331, M 81) decide as before. Measuring on 2 by 2 summed pixels changed roundness by a median of 0.004 (at most 0.07) on 1,070 frames, so the color filter pattern is not the cause; true 2 by 2 binning caught 24 more frames, mostly good ones in crowded fields.
  **Star elongation on color frames (2026-11-20).** The library holds no stored `frame.star_elongation` of the color camera, so 257 Nikon frames were measured with the frame measurement's own star-shape code, read-only. NGC 6888 (167 frames, one session): median 1.16, spread inside the session 0.019, so five spreads is 0.10. M 106 (two sessions, 90 frames): medians 1.39 and 1.36 and spreads of 0.31, so most of those frames would read as trailed. Pooling the three sessions gives a rise of 0.17. Whether the M 106 scatter is trailing or noise in a sparse field was not settled. The allowance is kept at 0.22, above the clean NGC 6888 session, and is a design estimate until more color sessions are stored.
- **Verdict:** Not judged.
- **Limits:** One color camera at one focal length (405 mm).
- **To tune for your setup:** Raise the allowance if good frames of a color camera are moved; lower it if a bad frame escapes. Re-run the set-aside preview. Tuner `stacking.colour_camera_elongation_rise` sets the allowance by the same rule, for a color camera only; `build/config/tune_parameters.py` runs it.
- **Regenerate with:** No script; measured by hand on 2026-10-12 and 2026-10-13.
- **Guarded by tests:** `astrometricslib/pipelines/stacking/test/test_frame_set_aside.py`.
- **Raw record:** None kept.

### STK-03

**The set-aside warning: more than a quarter of a session**

- **Claim:** On normal sessions the set-aside check moves at most about 13% of a batch, so a warning above 25% marks an unusual share. The set-aside check moves every frame that fails a check, however many; the warning only tells the reader that a limit may not suit the equipment.
- **Settings it supports:**
  - code constant `WARN_SET_ASIDE_FRACTION` = 0.25 in `pipelines/stacking/pre_processing/frame_set_aside.py` (changing it means editing the code). Relation: sanity check only; it is a warning threshold and blocks nothing. <!-- impl: astrometricslib.pipelines.stacking.pre_processing.frame_set_aside.WARN_SET_ASIDE_FRACTION -->
- **Status:** Partly measured. The normal share is measured, but no session with a genuinely bad night was available to show where the warning should sit.
- **Data you need:** Your whole library of imaging targets, or at least ten sessions.
- **Procedure:**
  1. Run the set-aside preview (STK-01, step 2) on every imaging target.
  2. For each batch, divide the number of frames it would move by the batch size.

  ```python
  from astrometricslib import Astrometrics

  astro = Astrometrics()
  for target in astro.targets.query(include_empty=True).items:
      preview = astro.processing.stacking.predict(target)
      if preview.frames_selected:
          print(target.id, len(preview.set_aside), preview.frames_selected, preview.warnings)
  ```

- **Acceptance criterion:** The cap is well above the largest share moved in any batch.
- **What to look at:** The largest share moved in any batch, as a fraction. The cap should be well above it. A `warnings` line saying a batch was left alone because too many frames would move points to limits that do not suit the equipment.
- **Our result:** A dry run on the library picked 4 of 56 frames (7%) of the 2026-10-02 target, 4 of 30 (13%) and 5 of 40 (12%) of two M 27 sessions, and none in the other six batches. A quarter is about twice the largest share.
- **Verdict:** Not judged.
- **Limits:** Nine batches, one camera.
- **To tune for your setup:** If the warning appears on a night you know was clear, a limit does not suit your equipment: fix the limit (STK-01), because the set-aside check moves every frame that fails a check. The `frame_set_aside` gate (`QualityStacks.measure`, or the stack's gate list) reports the measured share and the limit.
- **Regenerate with:** No script; dry run by hand (date not recorded).
- **Guarded by tests:** `astrometricslib/pipelines/stacking/test/test_frame_set_aside_gate.py`.
- **Raw record:** None kept.

### STK-04

**The background split detector**

- **Claim:** The largest gap between sorted sky levels, divided by the spread within the groups on either side, stays below 1 on normal nights and rises above 6 when cloud arrives, so a ratio of 4 separates them.
- **Settings it supports:**
  - code constant `DEFAULT_GAP_RATIO_THRESHOLD` = 4.0 in `pipelines/stacking/pre_processing/background_homogeneity.py` (changing it means editing the code). Relation: sanity check only; it is a warning threshold and blocks nothing. <!-- impl: astrometricslib.pipelines.stacking.pre_processing.background_homogeneity.DEFAULT_GAP_RATIO_THRESHOLD -->
  - on/off: config key `[Processing.Siril] background_homogeneity_check_enabled` (default `true`). Relation: sanity check only; it is a warning threshold and blocks nothing.
- **Status:** Partly measured. The two ranges come from the unit tests, whose sky levels are made up; no record of a real-session measurement exists.
- **Data you need:** One clear session and one session where cloud arrived suddenly, each with at least three frames of one exposure length.
- **Procedure:**
  1. Read each frame's sky level with `QualityFrames.measure(frames)` (its `checks`).
  2. Pass the levels to the detector and read the gap ratio it reports.

  ```python
  from astrometricslib import Astrometrics
  from astrometricslib.pipelines.stacking.pre_processing.background_homogeneity import detect_background_split

  astro = Astrometrics()
  # One night, one exposure length: narrow the selection with filter_name, since and until.
  target = astro.targets.get("NGC 2403", required=True)
  frames = astro.targets.frames.query(
      target, filter_name="L", since="2026-03-14T18:00", until="2026-03-15T06:00"
  )
  check = astro.quality.frames.measure(frames).checks
  levels = [row["sky_median_adu"] for row in check.frames if row.get("sky_median_adu") is not None]
  print(detect_background_split(levels, gap_ratio_threshold=0.0))
  ```

  A threshold of 0 makes the detector report the largest gap and its `gap_ratio` whatever its size, so you can see where your clear and clouded nights fall. The selection must hold one exposure length, as the stacker's check does.

  `detect_background_split` is an internal function, not part of the public API; may change. <!-- impl: astrometricslib.pipelines.stacking.pre_processing.background_homogeneity.detect_background_split -->
- **Acceptance criterion:** Clear nights stay well below the threshold and clouded ones well above it.
- **What to look at:** The gap ratio (no units). Clear nights should stay well below the threshold and clouded ones well above.
- **Our result:** Measured value not recorded; no real-session numbers exist.
- **Verdict:** Not judged.
- **Limits:** Synthetic only. A slow build-up of cloud leaves no single gap and passes by design. Method change, 2026-11-23: the check judges the frames of one exact exposure length (rounded to three significant figures), no longer the exposure groups. A frame folded into a group of another length has a sky level that scales with its own length, so inside the group it looked like a change of sky. Motivating data: the stacks of 2026-11-22 left out 12 valid frames this way (M 27 spectral `Spectroscopy_023`, 180 s in a 120 s group; M 42 `Luminance_023`, 300 s among 30 s; M 81 `Luminance_001`, 30 s among 60 s, and `_040` and `_041`, 600 s among 300 s; NGC 2403 `Luminance_001`, 30 s among 60 s; M 45 `_001`, `_002` and `_015`, 30, 60 and 60 s among 300 s; M 101 `Luminance_Spectroscopy_001` to `_004`, 30 s among 300 s). Per second their sky matched the group within a few percent (M 101: 9.6 against 14.4 ADU/s, on a different night). A length with fewer than `MINIMUM_MEASURED_FRAMES_TO_JUDGE` measured frames (STK-D62) is kept without a judgment. Not corrected for: a bias pedestal (only a suspicion). Not measured on a stack: the method change is checked by the unit tests and a read-only run on the raw frames of the six targets. Method change, 2026-11-23 (sky level of a raw color frame): the level is the sigma-clipped median of 2 x 2 super-pixels (the mean of one red, two green and one blue pixel), no longer of the mixed color pixels, and it is stored with a method version, so a level of the older method is measured again and never compared with a new one. The change makes the check about 2.5 times faster on a 24 megapixel frame (a Nikon D5300 frame: 4.2 to 5 s before, 1.7 to 2.4 s after, on a loaded 12-core machine, one thread). Read-only on stored levels and raw frames, 2026-11-23: NGC 6992 (64 D5300 frames, 180 s and 300 s) levels fell 3.6 to 8.7 percent (median 4.5); M 51 (47 D5300 frames, 60, 180 and 300 s) fell 0.6 to 3.8 percent (median 3.2); M 81 (45 ASI533MM frames, mono) did not change on any frame. The shift varies with the sky level because the three colors brighten at different rates, so the old number was a median of three unequal sets of pixels. The check's decision did not change on any of the three targets: no frame is left out before or after, and the largest gap ratio of an exposure length stayed under the threshold of 4 (NGC 6992 180 s 0.18 before, 0.09 after, 300 s 0.16 and 0.18; M 51 180 s 3.04 and 2.75, 300 s 0.22 and 0.29; M 81 60 s 0.17 and 0.17, 300 s 2.74 and 2.74). A strided subsample (every second or third pixel) was tried and not adopted: it saves 1 to 1.5 s more on a D5300 frame but moves a level stored in steps of 4 ADU by one step (0.7 percent on one of eight ASI533MM frames), and it would add two tuned numbers. The frame quality database keeps its own `frame.background_level_adu` on the mixed color pixels, unchanged, and it is not compared with the stored level.
- **To tune for your setup:** Measure the ratio on your clear and clouded sessions and place the threshold between them.
- **Regenerate with:** No script.
- **Guarded by tests:** `astrometricslib/pipelines/stacking/test/test_background_homogeneity_by_exposure.py` and `test_background_homogeneity_tasks.py`. Their made-up sky levels give a ratio below 1.0 for normal conditions and above 6.0 for sudden cloud.
- **Raw record:** None kept.

### STK-05

**How noisy a master flat may be**

- **Claim:** A master flat whose relative noise is at most 0.5% adds under 3% to the variance of a typical stack's sky noise. A noisier flat leaves a visible fixed pattern, and blurring it removes most of that pattern. A flat frame that is clipped (more than 0.1% of the pixels of one color channel at the saturation level of STK-D18) has lost the vignette in that channel, so it is left out of the master flat. Averaging it in would flatten the master in the clipped channels only and tint the corners of every calibrated light.
- **Settings it supports:**
  - code constant `MAXIMUM_FLAT_NOISE_FRACTION` = 0.005 in `pipelines/stacking/pre_processing/flat_calibration.py` (changing it means editing the code). Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.stacking.pre_processing.flat_calibration.MAXIMUM_FLAT_NOISE_FRACTION -->
  - the per-frame clipping rule `find_clipped_channels` in the same file, which uses the saturation level of STK-D18 and the 0.001 share limit `_CLIPPED_SHARE_LIMIT` that the bright-flat check always used. Relation: sanity check only (one flat set, shown below). <!-- impl: astrometricslib.pipelines.stacking.pre_processing.flat_calibration.find_clipped_channels -->
- **Status:** Partly measured. The stack noise level and the effect of one bad flat are measured; the 3% variance figure follows from them by arithmetic. The per-frame clipping rule is a design estimate: it was written after one set was seen, and no stack has been compared before and after it yet.
- **Data you need:** A flat set (ideally a single flat and a set of 20 or more), and an undithered stack (frames not moved between exposures) of a faint field calibrated with each.
- **Procedure:**
  1. Measure the flat set the way the stacker does.
  2. Measure the pixel noise of the stack as a fraction of its sky level.
  3. Restack after changing the flats, and compare the two stacks.

  ```python
  import glob

  from astrometricslib import Astrometrics
  from astrometricslib.pipelines.stacking.pre_processing.flat_calibration import assess_flats

  astro = Astrometrics()
  flats = sorted(glob.glob("/path/to/flats/L/*.fits"))
  assessment = assess_flats(flats, camera="ZWO ASI533MM Pro")
  print(assessment.frame_count, assessment.noise_fraction, assessment.smoothing_sigma_pixels, assessment.issues)
  report = astro.quality.stacks.measure(astro.targets.get("M 101"), compare_to="previous")
  print(report.comparison.before.fine_grain_noise_fraction, report.comparison.after.fine_grain_noise_fraction)
  ```

  `assess_flats` is an internal function, not part of the public API; may change. <!-- impl: astrometricslib.pipelines.stacking.pre_processing.flat_calibration.assess_flats --> `CalibrationCatalog.assess` (with `kind="flat"`) is the public form for flats already in the calibration library. <!-- impl: astrometricslib.api.calibration.CalibrationCatalog.assess --> The comparison uses `QualityStacks.measure`. <!-- impl: astrometricslib.api._quality_frames.QualityStacks.measure -->
- **Acceptance criterion:** If the flat's noise squared is small next to the stack's noise squared, the flat adds nothing visible.
- **What to look at:** `noise_fraction` of the master flat (standard deviation over mean; 0.005 is 0.5%). The stack's `fine_grain_noise_fraction` (pixel-to-pixel noise over the sky level; lower is cleaner; it is not the noise number of the target report, which `measure_stack` now reports as `normalized_noise`, see STK-36). If the flat's noise squared is small next to the stack's noise squared, the flat adds nothing visible.
- **Our result:** The sky noise of the ZWO ASI533MM Pro stacks of 20 targets was 3% to 6% of the sky level. The master flat of the single-flat library measured 4.5%, and its fixed pattern made up 86% of the fine-scale noise of the undithered M 101 stack. Smoothing that flat halved the stack's noise. Dates not recorded.

  Clipping, found 2026-11-23: the 40 flats of the Nikon D5300 with the Apertura 75Q (2024-02-01, RGGB, bias about 600 ADU, clip ceiling 16383). Frames 1 to 20 (0.00025 s) are faint and unclipped. Frames 21 to 40 (0.01 s) have the green and blue pixels at 16383 in every pixel, and red near 8600. The old check read only frame 1, so it never reported them. The master of all 40 had corner to center ratios of red 0.756, green 0.971 and blue 1.000 (the Siril master, which the calibrated lights are divided by). The faint frames alone give about 0.75 in each channel, so dividing by the old master left the corners about 32% too red. A NumPy median master of the library's frames (bias level 600 subtracted, corner and center boxes of 200 pixels per channel) gave red 0.695, green 0.989 and blue 0.987 for all 40 frames, and red 0.737, green 0.723 and blue 0.724 for the 20 kept frames. The check reports "20 of 40 flat frames are clipped (green and blue at the sensor's ceiling) and were left out of the master flat". The kept frames are faint (6.7% of full scale) and the master flat noise is 0.80%, so those two warnings now describe the real master.
- **Verdict:** Not judged. The clipping rule was fitted to one flat set and has no held-out set.
- **Limits:** One bad flat on one stack. The clipping rule was seen on one camera and one night of flats, and a set that is clipped in every frame is kept whole, with a warning. A dithered stack hides the pattern, so the same flat would look harmless there.
- **To tune for your setup:** If your stacks are much less noisy than 3% of the sky (long, dark-site stacks), lower the limit so the flat stays well below the stack noise. Re-run the comparison after each change.
- **Regenerate with:** No script. To repeat the clipping check, call `assess_flats` on the flat set and read `left_out_paths` and `issues`. Then compare the corner to center ratio of each color channel in the master flat (they should be nearly equal), and the red and green corner to center ratios of the stack's sky.
- **Guarded by tests:** `astrometricslib/pipelines/stacking/test/test_flat_calibration.py`, `astrometricslib/_internal/drivers/test/test_flat_master_preparation.py`.
- **Raw record:** None kept.

### STK-06

**The width of a dark temperature slot**

- **Claim:** Darks taken more than a few degrees from the lights over- or under-subtract, and mixing darks of two temperatures into one master gives a stack with many negative pixels. A slot 3 °C wide keeps such darks apart.
- **Settings it supports:**
  - code constant `DEFAULT_DARK_TEMPERATURE_TOLERANCE_C` = 3.0 in `drivers/calibration_library.py` (changing it means editing the code). Relation: sanity check only; it is a warning threshold and blocks nothing. <!-- impl: astrometricslib._internal.drivers.calibration_library.DEFAULT_DARK_TEMPERATURE_TOLERANCE_C -->
- **Status:** Partly measured. Two real incidents show the harm of mixing temperatures; the 3 °C width itself is not fitted to the camera's dark-current curve.
- **Data you need:** Darks of one exposure and gain at several sensor temperatures (for example 0, -5, -10 and -15 °C), and lights at one of them.
- **Procedure:**
  1. Ask the calibration library which darks it would pick for your lights.
  2. Stack once with darks from the lights' own slot and once with darks a slot away, and read the negative-pixel warning and the stack noise.

  ```python
  from astrometricslib import Astrometrics

  astro = Astrometrics()
  match = astro.calibration.match(astro.targets.get("Arcturus").frames)
  print(match)
  arcturus = astro.targets.get("Arcturus")
  spectra = astro.targets.frames.query(arcturus, filter_name="SPEC")
  result = astro.processing.stacking.run(arcturus, frames=spectra, force=True)
  metrics = result.quality_summary.stacking_metrics
  print(metrics.negative_pixel_max_pct, metrics.calibration_mismatch_flags)
  ```

  `CalibrationCatalog.match` <!-- impl: astrometricslib.api.calibration.CalibrationCatalog.match --> and `processing.stacking.run` <!-- impl: astrometricslib.pipelines.stacking.stack_request.stack_target -->.
- **Acceptance criterion:** `negative_pixel_max_pct` is 0 or empty.
- **What to look at:** `negative_pixel_max_pct` (the worst "many negative pixels" warning Siril printed, in percent; 0 or empty is good). The dark-current difference between neighboring slots, measured as the mean of a master dark minus the mean of a bias, in ADU.
- **Our result:** Arcturus's 0.5 s, gain-0 darks clustered near 0 °C and -10 °C, while its lights drifted from -2.9 °C to -10.7 °C; Siril reported 57% to 64% negative pixels with the mixed master. A library file of 2026-10-03 had no temperature in its keys; without the slotting rule, -12 °C lights received a master of 61 darks at 0 °C and 30 at -10 °C, with no flag.
- **Verdict:** Not judged.
- **Limits:** Two incidents; no dark-current curve measured.
- **To tune for your setup:** Measure your camera's dark current against temperature. If it doubles in fewer than about 3 °C, narrow the slot; if your cooler holds within 1 °C and dark current changes slowly, the slot can stay as it is.
- **Regenerate with:** No script.
- **Guarded by tests:** `test_a_library_saved_before_temperatures_does_not_pool_them` in `astrometricslib/_internal/drivers/test/test_calibration_matching.py` reproduces the 2026-10-03 case.
- **Raw record:** None kept.

### STK-07

**Noise weighting for mixed exposure lengths**

- **Claim:** For sky-limited frames, equal weights leave a stack noisier than the best weighting by the factor P = √(mean(1/t) × mean(t)) for exposure times t, and Siril's noise weighting recovers most of that loss.
- **Settings it supports:**
  - code constant `MINIMUM_PENALTY_TO_WEIGHT` = 1.05 in `pipelines/stacking/pre_processing/exposure_weighting.py` (changing it means editing the code). Relation: sanity check only; it is a warning threshold and blocks nothing. <!-- impl: astrometricslib.pipelines.stacking.pre_processing.exposure_weighting.MINIMUM_PENALTY_TO_WEIGHT -->
  - config key `[Processing.Siril] stack_weight` (default empty, which lets the rule choose). Relation: sanity check only; it is a warning threshold and blocks nothing.
- **Status:** Partly measured. The benefit was measured on one stack; the 1.05 switch-on point is a design estimate.
- **Data you need:** An imaging target with frames of at least two exposure lengths that differ by a factor of 2 or more, all sky-limited (the sky noise is larger than the read noise).
- **Procedure:**
  1. Compute P from the exposure times.
  2. Stack with the weighting the rule picks, writing to a scratch file.
  3. Stack again with equal weights. The public API always lets the rule decide when no weight is configured, so raise `MINIMUM_PENALTY_TO_WEIGHT` in the running process for this one call.
  4. Compare the pixel noise of the two stacks.

  ```python
  import shutil

  from astrometricslib import Astrometrics
  from astrometricslib.pipelines.stacking.pre_processing import exposure_weighting  # internal
  from astrometricslib.pipelines.shared.frame_grouping import frame_exposure_s  # internal

  astro = Astrometrics()
  target = astro.targets.get("M 27")
  frames = [frame for frame in target.frames if frame.filter.name in ("L", "NONE")]
  print(exposure_weighting.equal_weight_noise_penalty([frame_exposure_s(frame) for frame in frames]))
  weighted = astro.processing.stacking.run(target, frames=frames, force=True)
  shutil.copy2(weighted.stacked_path, "/tmp/m27_weighted.fits")  # each run replaces the target's stack
  exposure_weighting.MINIMUM_PENALTY_TO_WEIGHT = 100.0  # equal weights for this run only
  equal = astro.processing.stacking.run(target, frames=frames, force=True)
  report = astro.quality.stacks.measure(equal.stacked_path, compare_to="/tmp/m27_weighted.fits")
  print(report.comparison.changes["noise_fraction"])
  ```

  `equal_weight_noise_penalty` is an internal function, not part of the public API; may change. <!-- impl: astrometricslib.pipelines.stacking.pre_processing.exposure_weighting.equal_weight_noise_penalty --> `frame_exposure_s` (internal function, not part of the public API; may change) reads each frame's exposure the way the stacker does. <!-- impl: astrometricslib.pipelines.stacking.processing.exposure_groups.frame_exposure_s -->
- **Acceptance criterion:** The measured gain approaches 1 − 1/P.
- **What to look at:** P (no units; 1.17 means 17% more noise with equal weights) and the relative change in `noise_fraction` between the two stacks (a negative change means the weighted stack is quieter). The measured gain should approach 1 − 1/P.
- **Our result:** M 27, 26 frames of 30 s, 33 of 60 s, 22 of 120 s and 1 of 300 s: P = 1.17. Noise weighting (`-weight=noise`) lowered the measured pixel noise by 13% (date not recorded).

  Frame weights on real data: with `-weight=wfwhm`, the weights rebuilt from Siril's formula on the M 57 stack of 61 frames (night of 2026-10-03, 2026-10-23) have mean 1. The blurriest frame (6.93 px) gets weight 0 and the sharpest (2.09 px, the registration reference) gets 3.18. The effective frame count is 40.8 of 61. The formula is Siril's `compute_wfwhm_weights`, read from its source. Siril prints no weights, so [STK-59](#stk-59) recovered them from known tiles on made-up frames with `-nonorm`, and they match the formula within 2e-6. On these real frames, with normalization on, each frame's contribution is not yet shown: see [STK-60](#stk-60). Weights for `-weight=noise` and `-weight=nbstars` are not rebuilt and are stored as not measured (Siril's noise weight needs a scale factor it does not save in the sequence file).

  Folded groups (2026-10-26, issue #134, folded exposure groups; library copy, code of branch `134-group-weights-nikon` after commit 30f53f77, uncommitted; one run each, in-sample). A group that holds frames folded in from a short exposure length (fewer than 5 frames) now gets frame weights like any group: Siril weights by star width inside the group, not by exposure, so the folded frame's raw weight is the group's weight times its share. It is refused, with a reason, only when a frame has no usable exposure (0 s) or the group's registration reference frame cannot be named. M 27 (a 120 s group of 23 frames that holds one 300 s frame): 79 of 79 frame weights measured and the 300 s frame stacked with raw weight 6.9; the same restack before D10 stored no weights. M 42 (21 x 30 s and one 300 s) and M 81 (three folded frames) had weights for every frame (21 of 21 and 42 of 42), but Siril did not stack the folded frames, so the folded path ran on M 27 only. Weights are as in the table above: not compared with weights Siril prints.
- **Verdict:** Not judged.
- **Limits:** One stack, plus one folded group on M 27. Frames limited by read noise rather than sky noise follow a different rule: read noise weights a frame by 1/t² where sky noise weights it by 1/t. The stack therefore stores both effective times, `stacking.effective_time_s` (sky noise) and `stacking.effective_time_read_noise_s` (read noise), so a forecast over frames of unlike lengths can use the read noise of [PHO-03](photometry.md#pho-03). The read-noise time has not been compared with a measurement; it is a design estimate.
- **To tune for your setup:** If small exposure differences in your sessions trigger weighting with no visible gain, raise `MINIMUM_PENALTY_TO_WEIGHT`; to force a weighting, set `stack_weight`.
- **Regenerate with:** No script.
- **Guarded by tests:** `astrometricslib/pipelines/stacking/test/test_exposure_weighting.py`.
- **Raw record:** None kept.

### STK-08

**Pixel rejection limits for small stacks (simulation)**

- **Claim:** For stacks of 5 to 15 frames, the plain Chauvenet limit throws out several percent of good values. A floor of 2.5 on the high limit, with the low limit 0.5 looser, cuts that loss by more than half, at the cost of leaving some weak outliers in.
- **Settings it supports:**
  - config key `[Processing.Siril] stack_rejection_sigma_floor` (default 2.5). Relation: confirmed by this entry.
  - config key `[Processing.Siril] stack_rejection_low_extra_sigma` (default 0.5). Relation: confirmed by this entry.
  - config key `[Processing.Siril] rejection_sigma_mode` (default `adaptive`). Relation: sanity check only; it is a warning threshold and blocks nothing.
  - the rule itself: `rejection_bounds` <!-- impl: astrometricslib.utilities.rejection_thresholds.rejection_bounds --> and `chauvenet_sigma` <!-- impl: astrometricslib.utilities.rejection_thresholds.chauvenet_sigma --> (internal functions, not part of the public API; may change). Relation: derived from this entry.
- **Status:** Partly measured. The numbers come from a simulation of pure Gaussian noise that models Siril's Winsorized sigma clipping approximately; there is no measurement on real stacks of 5 to 15 frames.
- **Data you need:** None for the simulation. To check it on real data, a session of 40 or more frames of one field from which you can draw subsets of 5, 8 and 15 frames.
- **Procedure:**
  1. Run the simulation for 5σ and 8σ outliers.

     ```bash
     python -m astrometricslib.scripts.rejection_small_n_check --outlier-sigma 5
     python -m astrometricslib.scripts.rejection_small_n_check
     ```

     The script draws 100,000 pixels of Gaussian noise per frame count (5, 8, 15, 40), applies each rule with the median as center and a Winsorized spread (values beyond 1.5 standard deviations pulled in, repeated, times 1.134). It adds one outlier to one frame of each pixel. <!-- impl: astrometricslib.scripts.rejection_small_n_check -->
  2. On real data, stack subsets of N frames at the default limits and at the plain Chauvenet limit, with the rejection map on, and compare the rejected share and star width.

     ```python
     from astrometricslib import Astrometrics
     from astrometricslib.utilities.rejection_thresholds import chauvenet_sigma

     astro = Astrometrics()
     target = astro.targets.get("M 13")
     subset = [frame for frame in target.frames if frame.filter.name == "L"][:8]
     for limits in (None, (chauvenet_sigma(8), chauvenet_sigma(8))):
         result = astro.processing.stacking.run(
             target, frames=subset, rejection_sigma=limits, generate_rejmap=True, force=True
         )
         quality = astro.quality.stacks.measure(result.stacked_path, include=["fwhm", "rejected_fraction"])
         print(limits, quality.fwhm_px, quality.rejected_fraction)
     ```

- **Acceptance criterion:** Not recorded (set after the result).
- **What to look at:** In the simulation, "good rej %" (the share of good samples thrown out; lower is better) and "caught %" (how often the outlier is removed; higher is better). On real data, the rejected fraction (0 to 1) and the stack's star width in pixels (smaller is sharper).
- **Our result:** Re-run on 2026-10-15 with the default seed; the output matches the earlier figures exactly. Good samples rejected (Winsorized spread):

  | Frames | Chauvenet limit on both sides | Floor 2.5 on both sides | Default (low 3.0, high 2.5) |
  | --- | --- | --- | --- |
  | 5 | 7.4% | 3.0% | 2.4% |
  | 8 | 5.4% | 2.1% | 1.6% |
  | 15 | 3.7% | 1.9% | 1.3% |
  | 40 | 1.5% | 1.5% | 0.9% |

  Share of one outlier caught, Chauvenet limit against the floor:

  | Frames | 5σ outlier | 8σ outlier |
  | --- | --- | --- |
  | 5 | 83% to 60% | 98.5% to 89% |
  | 8 | 95% to 84% | 100% to 99.7% |
  | 15 | 98% to 96% | 100% to 100% |

  With a plain sample standard deviation instead of the Winsorized estimate, a stack of 5 or 8 frames cannot reject anything at 2.5. No one of n values can lie more than (n−1)/√n sample standard deviations from their mean, which is 1.79 for 5 values and 2.47 for 8.
- **Verdict:** Not judged.
- **Limits:** The Winsorized estimate is a simplified model of Siril's, so the figures show the size of the effect, not Siril's exact output. The noise is Gaussian only, so the simulation cannot show the benefit of the looser low limit on real data, where the bad values are mostly bright. The 2.5 floor and the 0.5 extra are design choices, not fitted values.
- **To tune for your setup:** If small stacks keep satellite trails, lower `stack_rejection_sigma_floor`; if they look noisier than expected, raise it. Re-run step 2 on subsets of your own frames.
- **Regenerate with:** `astrometricslib/scripts/rejection_small_n_check.py` (`python -m astrometricslib.scripts.rejection_small_n_check [--pixels N] [--outlier-sigma S] [--seed K]`).
- **Guarded by tests:** `astrometricslib/utilities/test/test_rejection_thresholds.py`.
- **Raw record:** None kept.

### STK-09

**Rejection limits on large real stacks: no loss of sharpness**

- **Claim:** On stacks of 40 or more frames, lowering the rejection limit from 3.0 to 2.5 does not change the stacked star width, so the frame-count rule (which lands near 2.5 at 40 frames) costs no sharpness there. The rejected share stays below about 10% even on a cloud-affected session.
- **Settings it supports:**
  - config key `[Processing.Siril] rejection_sigma_mode` (default `adaptive`). Relation: confirmed by this entry.
  - config keys `rejection_sigma_low` and `rejection_sigma_high` in `[Processing.Siril]` (default 3.0 each, used only in `fixed` mode). Relation: sanity check only; it is a warning threshold and blocks nothing.
- **Status:** Partly measured. Three real targets with 40 or more frames; the result tables were written to the run log folder and are not kept in the repository.
- **Data you need:** A monochrome luminance session of 40 or more frames of one field, ideally one clear session and one partly clouded.
- **Procedure:** Run the sweep. It stacks the target's luminance frames once for each pair of limits (2.0 to 4.0) and each Siril sharpness filter (`-filter-wfwhm` off, 90%, 80%), then measures the stacked star width and the rejected share with `QualityStacks.measure(path, include=["fwhm", "rejected_fraction"])`.

  ```bash
  python -m astrometricslib.scripts.rejection_threshold_analysis "M 81" --date 2026-05-23
  ```

  The camera name is fixed in the script (`ZWO ASI 533MM Pro`); edit it for another camera. <!-- impl: astrometricslib.scripts.rejection_threshold_analysis -->
- **Acceptance criterion:** A good limit gives the smallest width without a jump in the rejected share.
- **What to look at:** `fwhm_px` (stacked star width in pixels; smaller is sharper) and `rej_frac` (mean share of frames rejected per pixel, 0 to 1) for each row. A good limit gives the smallest width without a jump in the rejected share.
- **Our result:** On M 81, M 13 and NGC 2403 (40 or more frames each) the stacked width did not differ between sigma 2.5 and 3.0. The rejected share never went above about 10%, even on NGC 2403's cloud-affected 70-frame session at the loosest limits tried. Dates not recorded.
- **Verdict:** Not judged.
- **Limits:** No stacks of 5 to 15 frames were swept, so STK-08 rests on simulation alone. The raw tables are not kept.
- **To tune for your setup:** Run the sweep on your own sessions; if a lower limit sharpens your stacks, use `fixed` mode with that pair, or change the floor.
- **Regenerate with:** `astrometricslib/scripts/rejection_threshold_analysis.py` (`python -m astrometricslib.scripts.rejection_threshold_analysis [TARGET] [--date YYYY-MM-DD]`; writes `rejection_threshold_analysis_<target>[_<date>].json` to the configured logs folder).
- **Guarded by tests:** None.
- **Raw record:** None kept.

### STK-10

**The fewest frames left after the sharpness filter**

- **Claim:** On one session, stacks of 5 to 20 frames got steadily worse as frames were removed, with no sudden failure at 5, so a floor of 5 surviving frames does not produce a broken stack.
- **Settings it supports:**
  - code constant `DEFAULT_MINIMUM_SURVIVING_FRAMES` = 5 in `utilities/stack_filter_floor.py` (changing it means editing the code). Relation: sanity check only; it is a warning threshold and blocks nothing. <!-- impl: astrometricslib.utilities.stack_filter_floor.DEFAULT_MINIMUM_SURVIVING_FRAMES -->
  - the loosening order `FILTER_WFWHM_LOOSENING_LADDER` ("80%", "90%", off) in the same file. Relation: sanity check only; it is a warning threshold and blocks nothing. <!-- impl: astrometricslib.utilities.stack_filter_floor.FILTER_WFWHM_LOOSENING_LADDER -->
  - config key `[Processing.Siril] filter_wfwhm_percentile` (default empty, no filter). Relation: sanity check only; it is a warning threshold and blocks nothing.
- **Status:** Partly measured. One session, and no failure point was found to set the value against.
- **Data you need:** One session of 20 or more luminance frames of one field.
- **Procedure:** Stack the first N frames for N = 5, 6, 8, 10, 15 and 20, with the default rejection limits and no sharpness filter, and measure each stack.

  ```python
  from astrometricslib import Astrometrics

  astro = Astrometrics()
  target = astro.targets.get("M 13")
  frames = [frame for frame in target.frames if frame.filter.name == "L"]
  for count in (5, 6, 8, 10, 15, 20):
      result = astro.processing.stacking.run(target, frames=frames[:count], generate_rejmap=True, force=True)
      quality = astro.quality.stacks.measure(result.stacked_path, include=["fwhm", "rejected_fraction"])
      print(count, quality.fwhm_px, quality.rejected_fraction)
  ```

  `resolve_filter_wfwhm_with_floor` (internal function, not part of the public API; may change) shows which filter a given frame count would really get. <!-- impl: astrometricslib.utilities.stack_filter_floor.resolve_filter_wfwhm_with_floor -->
- **Acceptance criterion:** A smooth curve, with no cliff, means the floor is not critical.
- **What to look at:** Stacked star width in pixels and rejected fraction against N. Look for a cliff; a smooth curve means the floor is not critical.
- **Our result:** M 13 luminance, one session: stacked width rose smoothly from 3.72 px (N = 20) to 4.07 px (N = 5, about 9% worse), and the rejected share from 4.8% to 8.2%. The raw per-N table was not kept. Date not recorded.
- **Verdict:** Not judged.
- **Limits:** One session; no cliff found, so the exact value is not calibrated.
- **To tune for your setup:** If your small stacks fall apart below some N, set the floor at that N.
- **Regenerate with:** No script; measured by hand.
- **Guarded by tests:** `astrometricslib/utilities/test/test_stack_filter_floor.py`.
- **Raw record:** None kept.

### STK-11

**Stacking each exposure length on its own**

- **Claim:** Stacking frames of very different exposure lengths in one batch, with Siril's normalization and sigma clipping, throws away the longest frames' values as outliers. Stacking each length on its own and combining the group stacks gives a much less noisy result.
- **Settings it supports:**
  - the split itself (`split_frames_by_exposure`) <!-- impl: astrometricslib.pipelines.stacking.processing.exposure_groups.split_frames_by_exposure --> and the combination (`combine_exposure_group_images`). Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.stacking.processing.group_combination.combine_exposure_group_images -->
  - code constant `MINIMUM_FRAMES_PER_EXPOSURE_GROUP` = 5 in `pipelines/stacking/processing/exposure_groups.py`. Relation: sanity check only; it is a warning threshold and blocks nothing. <!-- impl: astrometricslib.pipelines.stacking.processing.exposure_groups.MINIMUM_FRAMES_PER_EXPOSURE_GROUP -->
- **Status:** Measured. On one session (the comparison with a plain sum).
- **Data you need:** A bracketed session: many frames of one bright star at several exposure lengths (for example 0.5, 1, 2, 3 and 5 s), slitless spectra or imaging.
- **Procedure:**
  1. Stack the session with the pipeline (it splits by exposure length).
  2. Stack the same frames as one batch with Siril yourself, and make a plain sum of the calibrated frames.
  3. Extract the same faint star from each and compare the noise of its spectrum (or its flux).

  ```python
  from astrometricslib import Astrometrics

  astro = Astrometrics()
  star = astro.targets.get("Vega")
  result = astro.processing.stacking.run(
      star, frames=astro.targets.frames.query(star, filter_name="SPEC"), force=True
  )
  for group in result.quality_summary.stacking_metrics.exposure_groups:
      print(group.exposure_s, group.frames_stacked, group.gain_mid_range, group.left_out_reason)
  ```

- **Acceptance criterion:** Not recorded (set after the result).
- **What to look at:** Relative noise of the extracted spectrum: 1.4826 × the median absolute deviation of neighboring-point differences, divided by √2 and by the median, over 4200 to 7000 Å. It includes real spectral structure, so compare only like with like.
- **Our result:** On the Vega session (140 frames, 0.5 to 5 s, 2026-09-20), the single-batch recipe made a faint star's spectrum about 8 times noisier than a plain sum of the same frames. With per-group stacking, on the same star positions: Vega 0.0039 to 0.0037, Alcor 0.0055 to 0.0033 relative noise (old stack to new). Alnath gave no usable spectrum either way (1.25 and 0.82).
- **Verdict:** Not judged.
- **Limits:** One bracketed session for the 8-times figure. The minimum of five frames per group is not tested.
- **To tune for your setup:** Nothing to tune for the split. If your short groups have fewer than five frames, they fold into the nearest group when it is within a factor of two in exposure (STK-D79); farther ones are left out of the stack and recorded. Take more frames of a length to give it a group of its own.
- **Regenerate with:** No script; see the raw record.
- **Guarded by tests:** `astrometricslib/pipelines/stacking/test/test_exposure_groups.py`.
- **Raw record:** `documentation/evidence/stack_exposure_groups_20260920.json` (sections `spectrum_comparison_same_star_position` and `relative_noise_definition`).

### STK-12

**Registration retries for spectral frames**

- **Claim:** Siril's standard star detection registers bracketed spectral frames well on most sessions, but fails on some short groups and on fields with one or two stars. Retrying with relaxed detection, then with phase correlation, recovers those groups.
- **Settings it supports:**
  - code constant `MINIMUM_REGISTERED_FRACTION` = 0.9 in `pipelines/stacking/stack_runner.py` (changing it means editing the code). Relation: sanity check only; it is a warning threshold and blocks nothing. <!-- impl: astrometricslib.pipelines.stacking.stack_runner.MINIMUM_REGISTERED_FRACTION -->
  - the order of attempts `SPECTRAL_STAR_DETECTION_ORDER` in the same file. Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.stacking.stack_runner.SPECTRAL_STAR_DETECTION_ORDER -->
  - the phase-correlation fallback `align_calibrated_frames`. Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.stacking.processing.spectral_frame_alignment.align_calibrated_frames -->
- **Status:** Partly measured. The registration counts are measured on four sessions; the 0.9 limit is a design estimate.
- **Data you need:** Slitless spectral sessions of a bright single star, a double star, and a faint star, with several exposure lengths each.
- **Procedure:** Stack each session and read how many frames registered in each group.

  ```python
  from astrometricslib import Astrometrics

  astro = Astrometrics()
  star = astro.targets.get("Alcor")
  result = astro.processing.stacking.run(
      star, frames=astro.targets.frames.query(star, filter_name="SPEC"), force=True
  )
  for group in result.quality_summary.stacking_metrics.exposure_groups:
      print(group.exposure_s, group.frames_submitted, group.frames_stacked)
  alcor = astro.targets.get("Alcor", required=True)
  report = astro.quality.stacks.measure(alcor, stack=alcor.stacks[-1].stacked_image, include=["registration"])
  print(len(report.registration or []))
  ```

  The job log names the detection that won for each group.
- **Acceptance criterion:** Not recorded (set after the result).
- **What to look at:** The share of frames registered per group (frames stacked over frames submitted, 0 to 1). A group below 0.9 triggers the retry.
- **Our result:** From 2026-09-20: Vega, 5 groups, standard detection registered 140 of 140 frames (relaxed detection alone had registered 94). Alcor: 133 registered, 5 failed; two groups fell below 90% with standard detection and were retried with relaxed. Alnath: 56 registered, 7 failed; standard detection registered no frame of the 0.1 s group, relaxed was used, and one group stayed at 77%. Albireo (a close double): both Siril detections left most frames of some groups unregistered and one group failed outright, which is why phase correlation is the last fallback.
- **Verdict:** Not judged.
- **Limits:** Four sessions. The 0.9 limit tolerates one lost frame in ten; it has not been tuned.
- **To tune for your setup:** If good sessions trigger retries, lower `MINIMUM_REGISTERED_FRACTION`; if a registration that lost a third of the frames is accepted, raise it.
- **Regenerate with:** No script; see the raw record.
- **Guarded by tests:** `astrometricslib/pipelines/stacking/test/test_siril_stacking.py` and `test_spectral_frame_alignment.py`.
- **Raw record:** `documentation/evidence/stack_exposure_groups_20260920.json` (section `registration`).

### STK-13

**When a shift between two group stacks is trusted**

- **Claim:** After moving one group stack onto another, real pairs of stacks of the same field correlate at 0.55 or more, and stacks of different fields at 0.09 or less, so a correlation of 0.3 separates true shifts from false ones.
- **Settings it supports:**
  - code constant `MINIMUM_ALIGNMENT_CORRELATION` = 0.3 in `pipelines/stacking/processing/group_alignment.py` (changing it means editing the code). Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.stacking.processing.group_alignment.MINIMUM_ALIGNMENT_CORRELATION -->
- **Status:** Measured. Same-field and different-field pairs of group stacks from several targets.
- **Data you need:** Pairs of stacks of the same field (two exposure groups, or two halves of one group) and pairs of stacks of different fields.
- **Procedure:**

  ```python
  import numpy as np
  from astropy.io import fits

  from astrometricslib.pipelines.stacking.processing.group_alignment import measure_alignment

  reference = np.asarray(fits.getdata("/path/to/groups/NGC_2244_300s.fits", memmap=False), dtype=float)
  other = np.asarray(fits.getdata("/path/to/groups/NGC_2244_60s.fits", memmap=False), dtype=float)
  result = measure_alignment(reference, other)
  print(result.shift_rows_pixels, result.shift_columns_pixels, result.correlation, result.trusted)
  ```

  `measure_alignment` is an internal function, not part of the public API; may change. <!-- impl: astrometricslib.pipelines.stacking.processing.group_alignment.measure_alignment --> The group stacks are in the `groups` folder beside each combined stack.
- **Acceptance criterion:** The threshold sits in the gap between same-field and different-field pairs.
- **What to look at:** `correlation` (no units; 1 for identical images, near 0 for unrelated ones). The threshold should sit in the gap between same-field and different-field pairs.
- **Our result:** Same-field pairs (NGC 2244, NGC 2903, NGC 2403, NGC 1893, and the halves of one group): 0.55 to 0.96. Different-field pairs: 0.03 to 0.09. Date not recorded.
- **Verdict:** Not judged.
- **Limits:** The same-field pairs are all from one camera. Nikon D5300 pairs that correlation refused scored 0.01 to 0.26, below the threshold, although they were the same field. Imaging stacks are no longer lined up by correlation (STK-64); the threshold now judges only a zero-order or correlation shift.
- **To tune for your setup:** Measure the correlation of your own same-field pairs; keep the threshold below the lowest and above every different-field pair.
- **Regenerate with:** No script.
- **Guarded by tests:** `astrometricslib/pipelines/stacking/test/test_group_alignment.py`.
- **Raw record:** None kept.

### STK-14

**Refining a group shift with a rotation and a scale**

- **Claim:** Stacks of different nights differ by a small rotation and scale that a shift cannot remove. Fitting a shift, a rotation and a scale to a few hundred matched stars brings the leftover offset from about a pixel to 0.05 pixels.
- **Settings it supports:** None. The constants this entry supported (`REFINEMENT_MINIMUM_PAIRS`, `REFINEMENT_MAX_ROTATION_DEGREES`, `REFINEMENT_MAX_SCALE_DEVIATION`, `REFINEMENT_MAX_RESIDUAL_PIXELS`) were removed with the star refinement.
- **Status:** Retired. Superseded by [STK-64](#stk-64).
- **Data you need:** A target stacked from two or more nights at two exposure lengths, so that the group stacks come from different nights.
- **Procedure:** The function was removed; Siril's plate solutions line the groups up now (STK-64).
- **Acceptance criterion:** The limits sit about ten times above what real pairs show.
- **What to look at:** `residual_pixels` (root mean square distance of matched stars after the fit, in pixels; lower is better), `rotation_degrees` and `scale`. The limits should sit about ten times above what real pairs show.
- **Our result:** M 57 (2026-10-03), 30 s against 60 s: rotation -0.040°, scale +0.022%. M 27, 30 s and 60 s against 127.8 s: rotations 0.053° and -0.004°, scales -0.012% and -0.052%. With the best shift alone, stars were still 0.86 px (M 57) and 1.09 and 0.61 px (M 27) off, up to 1.9 px toward the edges. The fit, on 368 to 375 matched stars (92% to 94% of the 400 brightest), left 0.05 to 0.06 px.
- **Verdict:** Not judged.
- **Limits:** Three pairs. The limits were chosen on them alone.
- **To tune for your setup:** Nothing to tune; Siril's solutions have no rotation limit.
- **Regenerate with:** No script.
- **Guarded by tests:** None; the code was removed.
- **Raw record:** None kept.

### STK-15

**The star-pattern fallback for group alignment**

- **Claim:** When correlation fails, matching triangles of stars finds the move between two group stacks with no starting guess, including the half turn of a meridian flip, and the stars confirm it. When the stars still miss by more than the limit with a shift, rotation and scale because of smooth lens distortion (two groups framed hundreds of pixels apart), a quadratic correction fitted on top brings them under the same limit; the move is then accepted with the correction (see STK-D85).
- **Settings it supports:** None. The constants this entry supported (`PATTERN_MAX_RESIDUAL_PIXELS` and the star-pattern constants of STK-D14) were removed with the star-pattern search.
- **Status:** Retired. Superseded by [STK-64](#stk-64).
- **Data you need:** Group stacks that correlation refuses, such as stacks from before and after a meridian flip, or from a color camera.
- **Procedure:** The function was removed; Siril's plate solutions line the groups up now (STK-64).
- **Acceptance criterion:** Not recorded (set after the result).
- **What to look at:** Whether a match is found, the model (shift, similarity or polynomial), its rotation in degrees, its scale (1 means equal), the number of star pairs and the leftovers in pixels (with a similarity alone, and after the distortion correction when one was fitted). When none is found, the reason.
- **Our result:** On 2026-10-13, on Nikon D5300 group stacks that correlation had refused (correlation 0.01 to 0.26): M 106 (turn -0.40°), NGC 7023 (+0.16°), M 51 300 s (-6.28°), NGC 2024 (-179.59°) and NGC 6992 (+179.53°); scales 0.9996 to 1.0014. Leftovers: 0.13 px (NGC 7023, 249 pairs), 0.31 px (NGC 2024, 350; NGC 6992, 193), 0.44 px (M 106, 249) and 1.20 px (M 51 300 s, 223). M 106's leftover is smooth lens distortion; M 51 300 s's is scatter of star centers in a soft stack. Distortion correction (2026-11-24): NGC 7023 at 300 mm, Nikon D5300: the 30 s, 120 s and 181.6 s group stacks against the 50.1 s reference, framed about 470 px apart. A similarity left 1.69, 1.58 and 1.51 px (just over the 1.5 px limit), so all three were refused; a quadratic correction left 0.26, 0.07 and 0.06 px (172, 266 and 294 pairs, rotations 0.96, 177.2 and -1.85 degrees, scales within 0.0024 of one). The leftover with a similarity alone is 2.9 to 3.9 px on the larger set of pairs the corrected move finds (stars near the frame edge, out of reach of the first guess). Checked on the stacks of one camera and one target only. The group stacks of M 27 (five groups, ASI533MM) and NGC 6992 (180 s and 300 s, Nikon) gave the same model and the same move as before to the printed digits (shift 0.001 px, rotation 0.0001 degrees), because their similarity already passed. The overlap of the NGC 7023 groups with the reference was 0.93, 0.86 and 0.86 of the frame.
- **Verdict:** Not judged.
- **Limits:** One camera, five targets. The 1.5 px limit sits just over the largest leftover seen.
- **To tune for your setup:** Nothing to tune.
- **Regenerate with:** No script.
- **Guarded by tests:** None; the code was removed.
- **Raw record:** None kept.

### STK-16

**Group alignment and combination compared with Siril's own commands**

- **Claim:** The pipeline's own group alignment leaves group stacks within about 0.05 pixels of the reference, while Siril's registration of the same group stacks is 0.06 to 3 pixels off. Siril's stacking of the aligned groups also has no per-pixel saturation handling. These steps therefore stay in Python.
- **Settings it supports:** None. The claim that the library's alignment beats Siril's registration is contradicted for imaging stacks by STK-64: Siril's plate-solve registration is as accurate as the removed star-pattern code or better. The group combination (`combine_exposure_group_images`) stays in the library, since Siril's stacking has no per-pixel saturation handling.
- **Status:** Retired. Superseded by [STK-64](#stk-64).
- **Data you need:** Targets already stacked in two or more exposure groups (their `groups` folder and manifest), including one bright object that saturates the longest group. Siril installed.
- **Procedure:** Run the comparison script. For each target it aligns the non-reference group stacks with the library and with Siril (`register -transf=shift`). It measures the leftover shift by fine phase correlation and by matched star centers (or the zero-order star for spectra). It compares a Siril noise-weighted stack of the aligned groups with the pipeline's combined stack at the pixels the longest group saturates. It changes nothing in the library.

  ```bash
  python -m astrometricslib.scripts.compare_group_steps_with_siril --targets "M 81" "Moon" "Albireo"
  ```

  <!-- impl: astrometricslib.scripts.compare_group_steps_with_siril -->
- **Acceptance criterion:** Not recorded (set after the result).
- **What to look at:** The phase-correlation residual and the star-center offset of each aligned image, in pixels (closer to 0 is better), and, for the combination, the ratio of Siril's blend to the pipeline's stack at saturated pixels (near 1 means no loss).
- **Our result:** On the groups measured, the library placed frames within 0.05 pixels, against 0.06 to 3 pixels for Siril's registration. The target list and date of that run, and the combination ratios, are not recorded.
- **Verdict:** Not judged. The comparison measured Siril's star-matching `register -transf=shift`, not its plate-solve registration, which STK-64 measured.
- **Limits:** The run's output was not kept.
- **To tune for your setup:** Nothing to tune; re-run the script if you consider replacing a step with Siril's.
- **Regenerate with:** `astrometricslib/scripts/compare_group_steps_with_siril.py` (`python -m astrometricslib.scripts.compare_group_steps_with_siril --targets NAME [NAME ...] [--work-dir DIR]`).
- **Guarded by tests:** None.
- **Raw record:** None kept.

### STK-17

**Finding the zero-order star in a spectral stack**

- **Claim:** The spectroscopy target is framed near the image center, so the brightest smoothed spot within 150 pixels of the center is the zero-order star, unless a spot more than 40 pixels away reaches half its brightness.
- **Settings it supports:**
  - code constant `ZERO_ORDER_SEARCH_HALF_WIDTH_PIXELS` = 150 <!-- impl: astrometricslib.pipelines.stacking.processing.group_alignment.ZERO_ORDER_SEARCH_HALF_WIDTH_PIXELS --> in `pipelines/stacking/processing/group_alignment.py` (changing it means editing the code). Relation: derived from this entry.
  - code constant `ZERO_ORDER_RIVAL_SEPARATION_PIXELS` = 40 <!-- impl: astrometricslib.pipelines.stacking.processing.group_alignment.ZERO_ORDER_RIVAL_SEPARATION_PIXELS --> in `pipelines/stacking/processing/group_alignment.py` (changing it means editing the code). Relation: sanity check only; it is a warning threshold and blocks nothing.
  - code constant `ZERO_ORDER_MAX_RIVAL_FRACTION` = 0.5 <!-- impl: astrometricslib.pipelines.stacking.processing.group_alignment.ZERO_ORDER_MAX_RIVAL_FRACTION --> in `pipelines/stacking/processing/group_alignment.py` (changing it means editing the code). Relation: sanity check only; it is a warning threshold and blocks nothing.
- **Status:** Partly measured. The 150-pixel window rests on the Vega nights; the 40-pixel distance and the one-half fraction are not validated.
- **Data you need:** Slitless spectral frames of a single bright star, centered as you usually center targets.
- **Procedure:**

  ```python
  import numpy as np
  from astropy.io import fits

  from astrometricslib.pipelines.stacking.processing.group_alignment import find_zero_order_position

  plane = np.asarray(fits.getdata("/path/to/Vega_spectral_stack.fits", memmap=False), dtype=float)
  print(plane.shape, find_zero_order_position(plane))
  ```

  `find_zero_order_position` is an internal function, not part of the public API; may change. <!-- impl: astrometricslib.pipelines.stacking.processing.group_alignment.find_zero_order_position -->
- **Acceptance criterion:** Not recorded (set after the result).
- **What to look at:** The distance of the found position from the image center, in pixels, over many frames and nights; and the brightest other spot as a fraction of the star.
- **Our result:** On the Vega nights the star sat within 35 pixels of the center; 150 pixels covers four times that and stays well inside the 350 pixels to the spectrum streak. On the Vega group stacks the brightest spot away from the star was well under half the star's brightness. Dates not recorded.
- **Verdict:** Not judged.
- **Limits:** One star. A target framed more than about 150 pixels off center is not found.
- **To tune for your setup:** If your framing is looser, raise the search window, keeping it short of the distance to the spectrum.
- **Regenerate with:** No script.
- **Guarded by tests:** `astrometricslib/pipelines/stacking/test/test_group_alignment.py`.
- **Raw record:** None kept.

### STK-18

**Finding an extended target (a cluster) in a spectral frame**

- **Claim:** For a broad glow such as a globular cluster, smoothing with a 25-pixel Gaussian (on M 13, about a fortieth of its catalog size) and accepting the peak only when no rival within 300 pixels reaches a third of its height finds the cluster reliably, to within a few pixels.
- **Settings it supports:**
  - code constant `EXTENDED_TARGET_MAX_RIVAL_FRACTION` = 1/3 <!-- impl: astrometricslib.pipelines.stacking.processing.group_alignment.EXTENDED_TARGET_MAX_RIVAL_FRACTION --> in `pipelines/stacking/processing/group_alignment.py` (changing it means editing the code). Relation: confirmed by this entry.
  - code constant `EXTENDED_TARGET_SMOOTHING_SIGMA_PIXELS` = 25 <!-- impl: astrometricslib.pipelines.stacking.processing.group_alignment.EXTENDED_TARGET_SMOOTHING_SIGMA_PIXELS --> in `pipelines/stacking/processing/group_alignment.py` (changing it means editing the code). Relation: confirmed by this entry.
  - code constant `EXTENDED_TARGET_SMOOTHING_SIZE_FRACTION` = 25/1034 (25 px ÷ M 13's 1034 px) <!-- impl: astrometricslib.pipelines.stacking.processing.group_alignment.EXTENDED_TARGET_SMOOTHING_SIZE_FRACTION --> in `pipelines/stacking/processing/group_alignment.py` (changing it means editing the code). Relation: derived from this entry.
  - code constant `extended_target_rival_half_width_pixels()` = 300 <!-- impl: astrometricslib.pipelines.stacking.processing.group_alignment.extended_target_rival_half_width_pixels --> in `pipelines/stacking/processing/group_alignment.py` (changing it means editing the code). Relation: confirmed by this entry.
- **Status:** Partly measured. Six frames of one target.
- **Data you need:** Slitless spectral frames of an extended target near the frame center, single frames and a stack.
- **Procedure:**

  ```python
  import numpy as np
  from astropy.io import fits

  from astrometricslib.pipelines.stacking.processing.group_alignment import locate_zero_order

  plane = np.asarray(fits.getdata("/path/to/M_13_spectral_frame.fits", memmap=False), dtype=float)
  position = locate_zero_order(plane)
  print(position)
  ```

  `locate_zero_order` is an internal function, not part of the public API; may change. <!-- impl: astrometricslib.pipelines.stacking.processing.group_alignment.locate_zero_order --> `measure_spectral_frame_file` reports the same result for a frame as `zero_order_source`. <!-- impl: astrometricslib.pipelines.spectroscopy.pre_processing.spectral_frame_check.measure_spectral_frame_file -->
- **Acceptance criterion:** The positions across frames agree to about a pixel.
- **What to look at:** `is_extended_target`, the position (row, column) across frames (they should agree to about a pixel), and the rival fraction (rival height over peak height above the sky; near 0 is one clear glow).
- **Our result:** On the six M 13 spectroscopy frames (five single frames and the stack), the point-source search returned nothing because its rival reached 0.61 to 0.64 of the peak (limit 0.5). The extended search found the cluster on all six, with a rival fraction of 0.08. The positions were within about 1 pixel of each other, 3 to 4 pixels from the fixed cluster-core point (row 1493, column 1485) used by the golden tests, mostly along the columns. Other peaks of similar height lie 380 pixels and farther from the center.
- **Verdict:** Not judged.
- **Limits:** One target; the one-third limit, the 25-pixel smoothing and the 300-pixel window were chosen from these frames alone.
- **To tune for your setup:** For a cluster with bright neighbors, measure the rival fraction on your frames and keep the limit above it.
- **Regenerate with:** No script.
- **Guarded by tests:** `astrometricslib/pipelines/stacking/test/test_group_alignment.py` (the golden M 13 point).
- **Raw record:** None kept.

### STK-19

**Measuring the brightness scale between exposure groups on stars**

- **Claim:** The median flux ratio of isolated, unclipped stars measures the scale between two group stacks correctly; the median pixel ratio is pulled by sky gradients and star-width differences. Dropping stars below 10 times their ratio noise removes a bias in the faintest quarter.
- **Settings it supports:**
  - code constant `STAR_GAIN_MINIMUM_SIGNAL_TO_NOISE` = 10 <!-- impl: astrometricslib.pipelines.stacking.processing.group_star_gains.STAR_GAIN_MINIMUM_SIGNAL_TO_NOISE --> in `pipelines/stacking/processing/group_star_gains.py` (changing it means editing the code). Relation: derived from this entry.
  - code constant `STAR_GAIN_APERTURE_RADIUS_PIXELS` = 14 <!-- impl: astrometricslib.pipelines.stacking.processing.group_star_gains.STAR_GAIN_APERTURE_RADIUS_PIXELS --> in `pipelines/stacking/processing/group_star_gains.py` (changing it means editing the code). Relation: sanity check only; it is a warning threshold and blocks nothing.
  - code constant `STAR_GAIN_MINIMUM_STARS` = 16 <!-- impl: astrometricslib.pipelines.stacking.processing.group_star_gains.STAR_GAIN_MINIMUM_STARS --> in `pipelines/stacking/processing/group_star_gains.py` (changing it means editing the code). Relation: sanity check only; it is a warning threshold and blocks nothing.
  - code constant `STAR_GAIN_CLIP_FRACTION_OF_CEILING` = 0.5 <!-- impl: astrometricslib.pipelines.stacking.processing.group_star_gains.STAR_GAIN_CLIP_FRACTION_OF_CEILING --> in `pipelines/stacking/processing/group_star_gains.py` (changing it means editing the code). Relation: sanity check only; it is a warning threshold and blocks nothing.
- **Status:** Measured. On three Nikon D5300 targets.
- **Data you need:** An imaging target stacked in two or more exposure groups, with a few hundred stars per frame.
- **Procedure:**
  1. Stack the target and read each group's scale factor, its faint- and bright-quarter ratios and its method.
  2. To compare with the pixel method, call it on the same counts-per-second group images.

  ```python
  from astrometricslib import Astrometrics

  astro = Astrometrics()
  result = astro.processing.stacking.run(astro.targets.get("NGC 6888"), force=True)
  for group in result.quality_summary.stacking_metrics.exposure_groups:
      print(group.exposure_s, group.gain_mid_range, group.gain_bright_end_ratio, group.gain_disagreement)
  ```

  The two methods are `measure_group_gains_with_stars` <!-- impl: astrometricslib.pipelines.stacking.processing.group_star_gains.measure_group_gains_with_stars --> and `measure_group_gains` <!-- impl: astrometricslib.pipelines.stacking.processing.group_gains.measure_group_gains -->, both internal functions, not part of the public API; may change. `measure_star_flux_ratios` gives the per-quarter ratios. <!-- impl: astrometricslib.pipelines.stacking.processing.group_star_gains.measure_star_flux_ratios -->
- **Acceptance criterion:** Not recorded (set after the result).
- **What to look at:** `gain_mid_range` (the scale factor, a ratio of two counts-per-second values; no units) from each method, and the ratio of the faintest quarter. A scale factor close to the sky ratio rather than to the star ratio means the pixel method is measuring sky, not stars.
- **Our result:** NGC 6888 60 s: pixel method 1.39, star fluxes 1.04. M 51 60 s: pixel method 1.007, equal to its sky ratio (1.00), while its stars read 2.15. M 106, without the signal-to-noise cut: the faintest quarter of 1,600 stars read 1.62 against 1.137 overall. On the D5300 stacks the 10-noise floor of the pixel method sits at 5% to 8% of the sky level, so the source pixels are mostly sky gradients. Dates not recorded.
- **Verdict:** Not judged.
- **Limits:** One color camera. Spectral stacks keep the pixel method by design.
- **To tune for your setup:** If too few stars pass on sparse fields, lower `STAR_GAIN_MINIMUM_SIGNAL_TO_NOISE` and watch the faint-quarter ratio.
- **Regenerate with:** No script.
- **Guarded by tests:** `astrometricslib/pipelines/stacking/test/test_exposure_group_star_gains.py`.
- **Raw record:** None kept.

### STK-20

**The linearity tolerance between exposure groups**

- **Claim:** On good group pairs, the faint- and bright-quarter star ratios sit within 4.5% of the group scale factor, so a tolerance of 5% passes them and catches a group that one scale factor cannot describe.
- **Settings it supports:**
  - config key `[Processing.Siril] exposure_group_gain_tolerance` (default 0.05). Relation: confirmed by this entry. <!-- impl: astrometricslib.pipelines.stacking.processing.group_gains.DEFAULT_GAIN_DISAGREEMENT_TOLERANCE -->
- **Status:** Partly measured. The good-pair spread and one failing group are measured; the 5% value is a design choice inside that range.
- **Data you need:** Imaging targets stacked in two or more exposure groups.
- **Procedure:** Stack each target (STK-19) and collect `gain_disagreement` for every non-reference group. `report_gate_limits` reads the same values from every saved stack.

  ```bash
  python -m astrometricslib.scripts.report_gate_limits
  ```

  <!-- impl: astrometricslib.scripts.report_gate_limits -->
- **Acceptance criterion:** Good groups sit well below the tolerance. A group above it is left out and the `exposure_group_linearity` gate fails.
- **What to look at:** `gain_disagreement`: `max(|faint-quarter ratio − scale|, |bright-quarter ratio − scale|) / scale` (a fraction; 0.05 is 5%). Good groups sit well below the tolerance; a group above it is left out and the `exposure_group_linearity` gate fails.
- **Our result:** On the real stacks, the worst quarter of good pairs sat 0.7% to 4.5% from the scale factor, and M 51's 60 s group sat 8% from it. Date not recorded.
  Two changes followed from rechecking two groups that were left out on 2026-11-23 (group stacks read only, the same numbers as the run). First, M 51's 60 s group (Nikon D5300) read 2.040 overall, 2.087 on the faintest quarter of 226 stars and 1.887 on the brightest, 7.5% from the overall ratio. Its single raw frames are linear (the per-second flux of 63 unclipped stars at 180 s and 60 s agrees to 0.99 to 1.00), and no measured star reaches the clip level, so the message no longer says the group is clipped: it gives the ratios and the limit. Second, M 27 spectra (ASI533MM Pro): the 30 s group read 1.330 on mid-range pixels and 1.603 on the brightest 1% (20.5% apart) against the 120 s reference, whose brightest star is clipped (peak 4.26 times the room below the ceiling, against 0.85 for the 30 s group). The reference reads too low there, so a group that reads higher than its scale factor at the bright end, against a reference with more pixels at the clip level, is no longer left out. Masking stack pixels at half the ceiling did not help (22%); masking at 0.25 or 0.10 of full scale did (8.4% and 6.7%), which is why the bright-end ratio is not masked at half the ceiling. Neither change is validated on a second target. The same rule would have kept Vega's 2 s group (9.1% on a recheck) and, by the recorded numbers, Aldebaran's 0.2 s group (5.6%); Mirfak's 1.5 s group reads lower than its scale factor and is still left out.
- **Verdict:** Not judged.
- **Limits:** A handful of targets on one color camera. The clipped-reference rule rests on one target (M 27 spectra) and the recorded numbers of two more; it compares counts of pixels at half the ceiling, and a group whose star is sharper than the reference's would also read higher at the bright end and be kept.
- **To tune for your setup:** If good groups of your camera are left out, raise the tolerance a little above their largest disagreement.
- **Regenerate with:** `astrometricslib/scripts/report_gate_limits.py` (`python -m astrometricslib.scripts.report_gate_limits`).
- **Guarded by tests:** `astrometricslib/pipelines/stacking/test/test_exposure_group_linearity.py`.
- **Raw record:** None kept.

### STK-21

**Leaving out a group with a flooded sky or a failed scale**

- **Claim:** Good groups have a sky brightness per second per unit ISO within a factor of 0.5 to 2 of the reference group; a group with a flooded or foreign sky reads far above that. A scale factor outside 0.25 to 4 is a failed measurement, not a real scale, and the group is left out.
- **Settings it supports:**
  - code constant `SKY_RATIO_LIMIT` = 3.0 <!-- impl: astrometricslib.pipelines.stacking.processing.group_gains.SKY_RATIO_LIMIT --> in `pipelines/stacking/processing/group_gains.py` (changing it means editing the code). Relation: derived from this entry.
  - code constant `PLAUSIBLE_GAIN_RANGE` = (0.25, 4.0) <!-- impl: astrometricslib.pipelines.stacking.processing.group_gains.PLAUSIBLE_GAIN_RANGE --> in `pipelines/stacking/processing/group_gains.py` (changing it means editing the code). Relation: sanity check only; a group measured outside it is left out of the combined stack, with its measured value kept in the summary.
- **Status:** Partly measured. Two bad groups set the sky limit; the scale range is a judgment placed far from two failed measurements.
- **Data you need:** Imaging targets stacked in exposure groups, including one group shot into twilight or moonlight.
- **Procedure:** Stack each target and read each group's sky ratio and left-out reason.

  ```python
  from astrometricslib import Astrometrics

  astro = Astrometrics()
  stack = astro.targets.get("M 51").stacks[0]
  for group in stack.quality.stacking.stacking_metrics.exposure_groups:
      print(group.exposure_s, group.gain_mid_range, group.left_out_reason)
  ```

  `stack.quality.stacking` <!-- impl: astrometricslib.models.target.StackQualitySummaries --> holds what the stage saved for that stack. The sky ratio itself is on the internal `GroupGainMeasurement.sky_ratio` <!-- impl: astrometricslib.pipelines.stacking.processing.group_gains.GroupGainMeasurement --> (not part of the public API; may change) and is quoted in the left-out reason.
- **Acceptance criterion:** Not recorded (set after the result).
- **What to look at:** The sky ratio (group sky per second over the reference's; no units) and the scale factor of each group.
- **Our result:** Good Nikon groups: sky ratio 0.5 to 2.0. Groups with a flooded or foreign sky: 3.9 and 7.6. On Albireo, two short groups clipped at zero measured scale factors of 1.4e-18 and 6e-31. Dates not recorded. The 3.9 and 7.6 are raw sky ratios of groups shot at 4 times the reference ISO (M 51 300 s at ISO 800 against 180 s at ISO 200, IC 1805 300 s against 360 s), so that evidence was confounded with the ISO. The sky ratio is now divided by the ISO ratio; the ISO-normalized values are not yet re-measured. A group clipped at zero used to have its sky read over its trusted pixels, which are mostly signal, so on Vega's real group stacks (read only, 2026-11-28) the 1 s and 0.5 s groups read gains of 0.237 and 0.165 and were wrongly left out; with the sky over the usable pixels they read about 1.03 and 0.84 (raw ratios 0.88 and 0.73). Albireo and Alnath were hit the same way and are not rechecked. Vega's groups of 0.25 s and shorter at offset 0 still fall outside the scale range, as they should, and the left-out reason now calls the number a ratio and says the group may be nonlinear or clipped. Partly measured: the fix is checked by unit tests only, with no real restack.
- **Verdict:** Not judged.
- **Limits:** Two bad groups for the sky limit, both confounded with ISO.
- **To tune for your setup:** Place `SKY_RATIO_LIMIT` between your good groups' largest ratio and your bad groups' smallest.
- **Regenerate with:** No script.
- **Guarded by tests:** `astrometricslib/pipelines/stacking/test/test_exposure_groups.py` and `test_exposure_groups_combined.py`.
- **Raw record:** None kept.

### STK-22

**Raw frames clipped at zero**

- **Claim:** When the camera offset is below the read noise, a share of raw pixels reads exactly zero and the measured frame noise reads too low. A zero share of 20% separates clipped groups from unclipped ones.
- **Settings it supports:**
  - code constant `CLIPPED_FRAME_ZERO_FRACTION` = 0.2 in `pipelines/shared/quality/clipped_frames.py` (changing it means editing the code). The stacking, photometry and spectroscopy pipelines all read it, so they agree on which frames are clipped. Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.shared.quality.clipped_frames.CLIPPED_FRAME_ZERO_FRACTION -->
- **Status:** Partly measured. One session on one camera and offset.
- **Data you need:** A session at several short exposure lengths at low gain and offset, such as a bright-star spectral bracket.
- **Procedure:** Measure the noise and zero share of a few raw frames per exposure length.

  ```python
  from astrometricslib.pipelines.stacking.processing.group_combination import measure_frame_noise

  for path in ["/path/to/Vega_0.5s_001.fits", "/path/to/Vega_1s_001.fits", "/path/to/Vega_2s_001.fits"]:
      print(path, measure_frame_noise(path))
  ```

  `measure_frame_noise` is an internal function, not part of the public API; may change. It returns the frame noise in counts and the zero share. <!-- impl: astrometricslib.pipelines.stacking.processing.group_combination.measure_frame_noise --> After a stack, the `raw_frame_clipping` gate reports the worst group's share.
- **Acceptance criterion:** Not recorded (set after the result).
- **What to look at:** The zero share (0 to 1) and the noise in counts per exposure length. Noise that rises with exposure until it levels off marks the clipped lengths.
- **Our result:** Vega session (ZWO ASI533MM Pro, gain 0), measured with the earlier estimator (1.4826 times the median absolute deviation of neighbor differences, before 2026-10-26; the zero shares are unaffected): zero share 71% at 0.5 s, 31% at 1 s, 1% at 2 s, 0.2% at 3 s, 0.02% at 5 s; measured noise 0, 4.2 and 8.4 counts (2, 3 and 5 s all gave 8.4). 0.2 sits between the 1 s group (clipped) and the 2 s group (not).
- **Verdict:** Not judged.
- **Limits:** One camera, one offset.
- **To tune for your setup:** Measure your shortest exposures at your usual gain and offset; place the limit between the clipped and unclipped lengths. Better still, raise the camera offset until no length clips.
- **Regenerate with:** No script.
- **Guarded by tests:** `astrometricslib/pipelines/stacking/test/test_exposure_groups.py`.
- **Raw record:** None kept.

### STK-23

**Trimming the thinly covered edges of a stack**

- **Claim:** Edges covered by fewer frames are noisier, and noise goes as one over the square root of the frame count. The linear stack is cut only where fewer than half the included frames cover it, so it keeps every real star for the photometry, astrometry and shape measurements. The processed picture is cropped to the area covered by at least 85% of the frames, so no kept pixel is more than 1.085 times as noisy as a fully covered one. Both cuts keep the original shape, and the stack's reason (sides, pixels, frame counts, the rule's numbers) is logged. The picture's crop is made before GraXpert and Cosmic Clarity run, and its header records the crop box with its sky map moved to match. For a stack of exposure groups, each frame's transform is first moved onto the reference group's grid by the inverse of its group's alignment (shift, rotation, scale), so a group moved by hundreds of pixels is not counted as covering the whole stack (see STK-D84). When the registration transforms are missing, a noise ratio of 1.15 against the interior, measured in 25-pixel strips, trims the stack and the picture keeps all of it.
- **Settings it supports:**
  - code constant `STACK_MINIMUM_COVERAGE_FRACTION` = 0.5 <!-- impl: astrometricslib.pipelines.stacking.post_processing.stack_crop.STACK_MINIMUM_COVERAGE_FRACTION --> in `pipelines/stacking/post_processing/stack_crop.py` (changing it means editing the code). Relation: derived from this entry.
  - code constant `PROCESSED_MINIMUM_COVERAGE_FRACTION` = 0.85 <!-- impl: astrometricslib.pipelines.stacking.post_processing.stack_crop.PROCESSED_MINIMUM_COVERAGE_FRACTION --> in `pipelines/stacking/post_processing/stack_crop.py` (changing it means editing the code). Relation: derived from this entry.
  - code constant `MAXIMUM_EDGE_NOISE_RATIO` = 1.15 (the fallback when no transforms are available) <!-- impl: astrometricslib.pipelines.stacking.post_processing.stack_crop.MAXIMUM_EDGE_NOISE_RATIO --> in `pipelines/stacking/post_processing/stack_crop.py` (changing it means editing the code). Relation: derived from this entry.
  - code constant `STRIP_PIXELS` = 25 <!-- impl: astrometricslib.pipelines.stacking.post_processing.stack_crop.STRIP_PIXELS --> in `pipelines/stacking/post_processing/stack_crop.py` (changing it means editing the code). Relation: confirmed by this entry.
  - code constant `MAXIMUM_TRIM_FRACTION` = 0.25 <!-- impl: astrometricslib.pipelines.stacking.post_processing.stack_crop.MAXIMUM_TRIM_FRACTION --> in `pipelines/stacking/post_processing/stack_crop.py` (changing it means editing the code). Relation: sanity check only; it is a warning threshold and blocks nothing.
  - on/off: config key `[Processing.Siril] trim_noisy_stack_edges_enabled` (default `true`). Relation: sanity check only; it is a warning threshold and blocks nothing.
- **Status:** Partly measured. The coverage rule is checked on two stacks (NGC 7331, M 31) from their registration records, and the link of edge noise to coverage on 15 stacks; the noise rule on one stack with noisy edges and three with clean edges.
- **Data you need:** A stack of several nights with large shifts between them, and a stack of one night with small dithers. Turn the trim off for these stacks so you see the whole frame.
- **Procedure:**
  1. Set `trim_noisy_stack_edges_enabled = false` and restack both targets.
  2. Measure the noise of 25-pixel strips from each edge as a fraction of the interior's, and ask the crop rule what it would keep.

  ```python
  import numpy as np
  from astropy.io import fits

  from astrometricslib.pipelines.stacking.post_processing.stack_crop import find_edge_crop_box

  image = np.asarray(fits.getdata("/path/to/M_27_Stacked.fits", memmap=False), dtype=float)
  plane = image if image.ndim == 2 else image.mean(axis=0)


  def strip_noise(strip):
      """Return the neighbour-difference noise of a strip over its median."""
      differences = np.diff(strip, axis=1).ravel()
      spread = 1.4826 * np.median(np.abs(differences - np.median(differences))) / np.sqrt(2)
      return spread / np.median(strip)


  rows = slice(plane.shape[0] // 5, 4 * plane.shape[0] // 5)
  interior = strip_noise(plane[rows, plane.shape[1] // 2 - 12 : plane.shape[1] // 2 + 13])
  for start in range(0, 200, 25):
      print(start, strip_noise(plane[rows, start : start + 25]) / interior)
  box = find_edge_crop_box(image)
  print(box, box.lost_fraction(plane.shape[1], plane.shape[0]))
  ```

  `find_edge_crop_box` is an internal function, not part of the public API; may change. <!-- impl: astrometricslib.pipelines.stacking.post_processing.stack_crop.find_edge_crop_box --> The rule leaves stars out of its own noise estimate; the short function above does not, so use a starless region or expect a slightly higher ratio.
- **Acceptance criterion:** Not recorded (set after the result).
- **What to look at:** The edge-to-interior noise ratio per strip (1.0 means as clean as the middle). For frames of equal weight, 1.15 means an edge covered by about three quarters of the frames, since noise goes as one over the square root of the frame count.
- **Our result:** On the 82-frame M 27 stack (three nights), the first 100 columns and 400 rows had 18% to 33% more noise than the interior (ratios 1.18 to 1.33). The Bubble Nebula, M 81 and M 13 stacks had edge ratios of at most 1.06 and are not trimmed, although their frame shifts would have cut 14% to 36% of the area by coverage alone. Dates not recorded. Coverage rule, 2026-11-20, from the registration records of the two stacks on a 3008 x 3008 frame grid: NGC 7331 (123 frames; 12 frames after the meridian flip point about 710 px in x and 200 px in y away) cut to 2285 x 2285, 4 px from the left, 719 px from the right, 360 px from the top and 363 px from the bottom, so 42% of the area; its right edge was covered by only 111 of 123 frames, with 1.09 to 1.10 times the interior's noise. M 31 (121 frames, shifts up to 25 px) cut to 2953 x 2953, 55 px from the right, 44 px from the top and 11 px from the bottom, so 3.6% of the area. At 0.90 NGC 7331 would lose only 5% and keep the 111-frame edge.
- **Edge noise by coverage (2026-11-20, 15 stacks).** The mean edge noise, as a multiple of the interior's, was 1.001 for coverage of at least 0.99, 1.014 for 0.95 to 0.99, 1.036 for 0.90 to 0.95 and 1.070 for 0.80 to 0.90. That follows one over the square root of the coverage, and it is why the picture's cut is at 0.85 (at most 1.085 times the interior's noise, and at most 5% of the area lost on 11 of the 15 stacks). A cut at 0.95 would lose 42% of the area on NGC 7331 and on M 13 and 33% on NGC 2244. The stack's cut is at 0.5 because an edge kept there is at most 1.41 times as noisy and still holds real stars, which the measurements use; below 0.5 the registration leaves part-empty borders. The single cut at 0.95 that used to trim the stack is now not made at all; the picture takes the 0.85 cut.
- **Verdict:** Not judged.
- **Limits:** Four stacks for the noise rule, two for the coverage rule, one camera. The coverage rule is computed from the registration records and has not been compared with a measured noise profile of the cropped stacks.
- **To tune for your setup:** If too much of the picture is cut, lower `PROCESSED_MINIMUM_COVERAGE_FRACTION`; if a thin edge remains, raise it. The same holds for the stack and `STACK_MINIMUM_COVERAGE_FRACTION`. Count the coverage with `frame_coverage_counts` and ask `find_coverage_crop_box` what it would keep (its `fraction` argument takes either rule's value). If clean edges are cut by the fallback, raise `MAXIMUM_EDGE_NOISE_RATIO`; if a ragged border remains, lower it.
- **Regenerate with:** No script.
- **Guarded by tests:** `astrometricslib/pipelines/stacking/test/test_stack_crop.py`.
- **Raw record:** None kept.

### STK-24

**The rejected-pixel limit of 15%**

- **Claim:** On normal sessions the stacker rejects well under 10% of pixel values, so a flag at 15% does not fire on a normal stack. A high rejected share is a weaker signal of trouble than star width.
- **Settings it supports:**
  - code constant `DEFAULT_REJECTED_FRACTION_FLAG_THRESHOLD` = 0.15 in `pipelines/stacking/post_processing/stack_quality.py` (changing it means editing the code); false-positive side: normal sessions stay below the limit. Relation: confirmed by this entry. <!-- impl: astrometricslib.pipelines.stacking.post_processing.stack_quality.DEFAULT_REJECTED_FRACTION_FLAG_THRESHOLD -->
  - code constant `REJECTED_PIXEL_FRACTION_LIMIT` = 0.15 in `wayfindinglib/analytics/result_quality/rules.py`, a copy the rule `stack_rejected_fraction_high` compares the stored rejected share with; `test_the_copied_stack_limits_agree_with_the_stacking_pipeline` fails if the copy and the constant above differ (changing the limit means editing both). Relation: derived from this entry. <!-- impl: wayfindinglib.analytics.result_quality.rules.REJECTED_PIXEL_FRACTION_LIMIT -->
  - the same constant, detection side: whether the limit catches a session with a genuinely high rejected share (none was available). Relation: sanity check only; it is a warning threshold and blocks nothing.
- **Status:** Partly measured. The normal range is measured on three sessions; no session with a genuinely high rejected share was available, so the detection side is not measured.
- **Data you need:** Several stacks made with the rejection map on (`generate_rejmap`, default on), including one partly clouded session.
- **Procedure:** Read the rejected share of each stack, or run `report_gate_limits` across the library.

  ```python
  from astrometricslib import Astrometrics

  astro = Astrometrics()
  quality = astro.quality.stacks.measure(astro.targets.get("NGC 2403"), include=["rejected_fraction"])
  print(quality.rejected_fraction)
  ```

- **Acceptance criterion:** The limit sits above every normal session.
- **What to look at:** The rejected fraction (mean share of frames rejected per pixel, 0 to 1). The limit should sit above every normal session.
- **Our result:** Three real sessions (from the rejection sweep of STK-09) never passed about 10%, even NGC 2403's cloud-affected 70-frame session at the loosest limits tried. In the earlier campaign (the first validation campaign, [index.md](index.md#6-validation-sessions) Section 6, before the current rejection limits) M 81 (DS-M81) rejected 0.42% and NGC 2403 (DS-NGC2403) 0.85%; NGC 2403's problem showed in star width (STK-25), not in this share.
- **Verdict:** Not judged.
- **Limits:** Three sessions; the raw sweep tables are not kept.
- **To tune for your setup:** Run `report_gate_limits` on your library and keep the limit above your normal sessions.
- **Regenerate with:** `astrometricslib/scripts/rejection_threshold_analysis.py`, `astrometricslib/scripts/report_gate_limits.py` and `astrometricslib/scripts/run_empirical_validation.py` (`python -m astrometricslib.scripts.run_empirical_validation [--camera NAME]` prints the saved stack summaries of NGC 2403, M 81 and M 13).
- **Guarded by tests:** `astrometricslib/pipelines/stacking/test/test_stack_gates.py`.
- **Raw record:** None kept.

### STK-25

**The sharpness limit: a stack at most 1.2 times wider than expected**

- **Claim:** A stack's expected star width is the root mean square of the widths of all its frames, each weighted as the stack weighted it. Normal stacks measure 0.76 to 1.13 times that, so a limit of 1.2 does not fire on them.
- **Settings it supports:**
  - code constant `DEFAULT_FWHM_DEGRADATION_RATIO` = 1.2 in `pipelines/stacking/post_processing/stack_quality.py` (changing it means editing the code); false-positive side: normal stacks stay below the limit. Relation: confirmed by this entry. <!-- impl: astrometricslib.pipelines.stacking.post_processing.stack_quality.DEFAULT_FWHM_DEGRADATION_RATIO -->
  - code constant `STACK_SHARPNESS_RATIO_LIMIT` = 1.2 in `wayfindinglib/analytics/result_quality/rules.py`, a copy the rule `stack_sharpness_poor` compares the ratio of the stored stack width to the stored predicted width with; the same test fails if the copy and the constant above differ (changing the limit means editing both). Relation: derived from this entry. <!-- impl: wayfindinglib.analytics.result_quality.rules.STACK_SHARPNESS_RATIO_LIMIT -->
  - the same constant, detection side: whether the limit catches a real failed alignment (the library holds no such session). Relation: sanity check only; it is a warning threshold and blocks nothing.
  - code constant `IMAGING_REGISTRATION_INTERPOLATION_OPTIONS` = `-interp=la -noclamp` in `_internal/drivers/siril/stacking/script_builders.py` (changing it means editing the code and raising `STACKING_ALGORITHM_VERSION`); the choice follows from the M 52 widths below. Relation: confirmed by this entry. <!-- impl: astrometricslib._internal.drivers.siril.stacking.script_builders.IMAGING_REGISTRATION_INTERPOLATION_OPTIONS -->
  - the prediction `expected_stack_fwhm`, over every member frame with the stack's own weights (`measure_fwhm_degradation`). Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.stacking.post_processing.stack_quality.expected_stack_fwhm -->
- **Status:** Partly measured. The false-positive side is measured on fifteen stacks; whether 1.2 catches a real failed alignment is untested, because the library holds no such session.
- **Data you need:** Several imaging stacks, ideally including one made from several nights of different seeing.
- **Procedure:** Stack each target and read the stacked, median-input and expected widths. Without restacking, `measure_fwhm_degradation` can be run on a stack's stored registration record (its `_registration_frames.json` and `.seq`) with the stored stack width.

  ```python
  from astrometricslib import Astrometrics

  astro = Astrometrics()
  result = astro.processing.stacking.run(astro.targets.get("M 27"), force=True)
  metrics = result.quality_summary.stacking_metrics
  print(
      metrics.stacked_fwhm_px,
      metrics.median_input_fwhm_px,
      metrics.expected_stack_fwhm_px,
  )
  print(metrics.stacked_fwhm_px / metrics.expected_stack_fwhm_px)
  ```

- **Acceptance criterion:** A well-aligned stack is near 1. A ratio above 1.2 fails `stack_sharpness`.
- **What to look at:** The ratio of stacked to expected width (no units; near 1 is a well-aligned stack, above 1.2 fails `stack_sharpness`). Also the ratio against the median input width, to see why the root mean square is used.
- **Our result:** Fifteen ZWO ASI533MM Pro stacks on the library copy of 2026-11-21, with the stored stack widths, the stored frame widths and the new prediction. Eight single-length stacks, with Siril's `-weight=wfwhm` weights rebuilt: M 42 1.01, M 45 1.00, NGC 4438 1.04, M 101 1.06, NGC 7331 1.07, M 13 1.08, Bubble Nebula 1.12, M 31 1.13. Seven mixed-length stacks, whose group weights exist only during a stack run, with equal weights over all frames: NGC 2244 0.76, NGC 2903 0.89, M 81 0.99, M 57 1.04, M 27 1.05, NGC 2403 1.06, NGC 1893 1.13. None reaches 1.2, so the limit stays. The old prediction (plain root mean square of at most 15 frames) gave 0.80 to 1.12 on the same stacks; it overstated the width of weighted stacks by up to 31% (M 101, 3.51 against 2.67 px, nine frames) and had about 3.5% sampling noise. NGC 7331 (94 frames): expected 2.447 px before, 2.340 px now, stack 2.506 px; ratio 1.02 to 1.07. M 31 (120 frames): 2.058 px before, 1.980 px now, stack 2.242 px; ratio 1.09 to 1.13. Siril's interpolation clamping widened these stacks by several percent, which is part of why ratios sat above 1. Imaging registration now uses Lanczos interpolation without clamping. On the M 52 L stack of 2026-11-22 (44 frames of 120 s, library copy), where the predicted width is 2.173 px, the stack width was 2.434 px with Siril's default (Lanczos with clamping), 2.393 px with cubic and clamping, 2.232 px with cubic and no clamping, and 2.195 px with Lanczos and no clamping (ratio 1.12 down to 1.01). Sky scatter did not change, no pixel went negative (lowest about 0.013), and no ring showed around stars on M 52. Unclamped Lanczos can overshoot (a dark ring) around very bright stars; that is not yet checked on a bright field. The other fourteen stacks above were not restacked, and the spectral path is unchanged. The stored frame widths matched a fresh measurement of all 120 M 31 frames exactly; with them the step takes under 0.1 s, and measuring all 120 frames with 8 workers takes 64 s. An earlier campaign (six stacks on 2026-10-03, old prediction) gave 0.77 to 1.16, and up to 1.34 (M 81) against the median of the inputs, which is why the root mean square is used. In a combined exposure-group stack, stars whose cores came from a shorter group read too wide: on the M 57 stack of 2026-10-03 they read 3.40 px against 2.38 px for the other stars, which is why they are left out of the measurement.
- **Verdict:** Not judged.
- **Limits:** No real failed-registration session; fifteen stacks from one camera; the mixed-length stacks were checked with equal weights.
- **To tune for your setup:** Read the ratio on your normal stacks; keep the limit a little above the largest.
- **Regenerate with:** `astrometricslib/scripts/run_empirical_validation.py` (the first validation campaign) and `astrometricslib/scripts/report_gate_limits.py`.
- **Guarded by tests:** `astrometricslib/pipelines/stacking/test/test_fwhm_degradation_sampling.py`, `test_stack_quality_tasks.py` and `test_combined_stack_fwhm.py`.
- **Raw record:** None kept.

### STK-26

**Blank and over-subtracted stacks: the zero-pixel and negative-pixel limits**

- **Claim:** A stack with more subtracted than the sky it held is mostly exact zeros; normal imaging stacks have at most 39% zero pixels (a bright star on a dark sky) and usually 6% or fewer. Clean spectral stacks have at most 0.4%; the known bad ones 32% or more.
- **Settings it supports:**
  - code constant `DEFAULT_ZERO_FRACTION_FLAG_THRESHOLD` = 0.5 <!-- impl: astrometricslib.pipelines.stacking.post_processing.stack_quality.DEFAULT_ZERO_FRACTION_FLAG_THRESHOLD --> in `pipelines/stacking/post_processing/stack_quality.py` (changing it means editing the code). Relation: derived from this entry.
  - code constant `SPECTRAL_ZERO_FRACTION_FLAG_THRESHOLD` = 0.05 <!-- impl: astrometricslib.pipelines.stacking.post_processing.stack_quality.SPECTRAL_ZERO_FRACTION_FLAG_THRESHOLD --> in `pipelines/stacking/post_processing/stack_quality.py` (changing it means editing the code). Relation: derived from this entry.
  - code constant `DEFAULT_NEGATIVE_PIXEL_FLAG_PERCENT` = 50 <!-- impl: astrometricslib.pipelines.stacking.post_processing.stack_quality.DEFAULT_NEGATIVE_PIXEL_FLAG_PERCENT --> in `pipelines/stacking/post_processing/stack_quality.py` (changing it means editing the code). Relation: sanity check only; it is a warning threshold and blocks nothing.
- **Status:** Measured. Library-wide surveys of stored stacks.
- **Data you need:** All your imaging and spectral stacks.
- **Procedure:** List the zero share of every stack. `rebuild_stacks` reads every stack in the library without changing anything and names the blank ones; `report_gate_limits` reports the stored values.

  ```bash
  python -m astrometricslib.scripts.rebuild_stacks
  python -m astrometricslib.scripts.report_gate_limits
  ```

  <!-- impl: astrometricslib.scripts.rebuild_stacks -->
- **Acceptance criterion:** The limit sits in the gap between clean and broken stacks.
- **What to look at:** The zero-pixel fraction (share of pixels exactly zero, the worst channel for a color stack; 0 to 1). The limit should sit in the gap between clean and broken stacks.
- **Our result:** Imaging (2026-09-21): 15 of the 59 library stacks, nearly all from the Nikon D5300, were 98% to 100% zero, because Siril subtracted the bias again from a dark that already held it. No other imaging stack had more than 39% (Vega L), and the rest 6% or fewer. Siril's "many negative pixels" warning read 99% and 100% in those runs and never appeared on the ASI533MM Pro. Spectral (17 stacks, 2026-10-12): 0% for 13 stacks, 0.28% Deneb, 0.4% Arcturus, 32% Sirius (the matched dark removed the sky), 35% Alnath (every group clipped at zero). Vega and Albireo read 0% although their short raw frames are clipped, so this limit does not detect clipping (STK-22 does).
- **Verdict:** Not judged.
- **Limits:** Two cameras.
- **To tune for your setup:** Run the survey and place the limits between your clean and broken stacks. Tuner `stacking.blank_stack_limits` places each limit in the middle of the widest gap between clean and broken stored stacks; `build/config/tune_parameters.py` runs it.
- **Regenerate with:** `astrometricslib/scripts/rebuild_stacks.py` (`python -m astrometricslib.scripts.rebuild_stacks [--target NAME --apply --backup-dir DIR]`; without `--apply` it only reads).
- **Guarded by tests:** `astrometricslib/scripts/test/test_rebuild_stacks.py` and `astrometricslib/pipelines/stacking/test/test_stack_gates.py`.
- **Raw record:** None kept.

### STK-27

**Star-based color calibration compared with Siril's PCC and SPCC**

- **Claim:** Siril's photometric (PCC) and spectrophotometric (SPCC) color calibrations differ from each other by 10% to 20% in their red and blue gains. A star-based method that took the median star as white agreed with them in direction and rough size, came close to SPCC on galaxy fields and gave too much blue on Milky Way fields. That method is gone (2026-11-26): when PCC is not asked for or fails, the Gaia stars like the Sun set the white point (STK-D86), and with no Gaia colors the colors are left uncalibrated.
- **Settings it supports:**
  - config key `[Processing.Siril] preview_colour_calibration_method` (default `pcc`; `stars` calibrates from the Gaia stars like the Sun alone). Relation: sanity check only; it is a warning threshold and blocks nothing.
- **Status:** Partly measured. The gains of the three methods are measured on six stacks; which one is right is not known, and the default was chosen by eye. On 2026-11-23, PCC with the online Gaia server (`tapvizier.u-strasbg.fr`) timed out after 120 s on all nine Nikon D5300 stacks of the night, because the server did not answer from this network (a connection to it timed out in 6 s with `curl`; Siril waited 2 min 24 s and then failed). On one stack (NGC 6823, 3981 x 5972 pixels, plate solved) Siril's local Gaia catalog file gave a finished PCC in 9.5 s of Siril time (12.4 s on the first run), including loading and saving the image. The online server had taken 4 to 7 s on 2026-10-13. Siril's settings pointed to a catalog file that did not exist, so `-catalog=localgaia` quietly fell back to the server until the script set the path. The calibration factors from the two catalogs were not compared. The Gaia white point that replaced the median-star method was not compared with PCC and SPCC on these six stacks.
- **Data you need:** Color (Bayer) stacks of galaxy fields and of Milky Way fields, after gradient removal, with a plate solution. Siril 1.4 or later for PCC and SPCC. PCC reads Gaia stars from Siril's local catalog file when it is installed, and otherwise needs a network connection. SPCC needs a network connection. The Gaia white point needs the field's Gaia colors (stored after the first question).
- **Procedure:**
  1. Calibrate the linear, gradient-flattened stack from the Gaia stars like the Sun.
  2. Run `pcc` and `spcc` in Siril on the same data and divide Siril's red and blue factors by its green.

  ```python
  from astrometricslib.pipelines.stacking.post_processing.sun_like_balance import balance_sun_like_stars_in_file

  result = balance_sun_like_stars_in_file(
      "/path/to/M_51_graxpert.fits", "/tmp/M_51_balanced.fits", as_calibration=True
  )
  print(result.red_gain, result.blue_gain, result.star_count, result.reason)
  ```

  `balance_sun_like_stars_in_file` is an internal function, not part of the public API; may change. <!-- impl: astrometricslib.pipelines.stacking.post_processing.sun_like_balance.balance_sun_like_stars_in_file -->
- **Acceptance criterion:** The methods agree within a few percent on galaxy fields.
- **What to look at:** The red and blue gains with green fixed at 1 (no units). Agreement between methods within a few percent on galaxy fields; the size of the disagreement on dusty fields.
- **Our result:** Siril 1.4.4; SPCC with the "Nikon D5300" sensor and the "Average Spiral Galaxy" white reference. Red / blue gains, with the median-star method that has since been removed:

  | Target | Median star | PCC | SPCC |
  | --- | --- | --- | --- |
  | M 51 | 1.48 / 1.34 | 1.79 / 1.10 | 1.68 / 1.29 |
  | M 31 | 1.78 / 1.33 | 1.85 / 1.29 | 1.60 / 1.29 |
  | M 106 | 1.69 / 1.33 | 1.93 / 1.24 | 1.72 / 1.29 |
  | NGC 6992 | 1.42 / 1.56 | 1.58 / 1.61 | 1.61 / 1.41 |
  | IC 1805 | 1.51 / 1.66 | 1.62 / 1.74 | 1.78 / 1.41 |
  | NGC 6888 | 1.60 / 1.51 | 1.84 / 1.52 | 1.86 / 1.30 |

  Every method raises red by 1.4 to 1.9 and blue by 1.1 to 1.7. On M 51, M 31 and M 106 the median-star blue gain is within 3% of SPCC; on the three Milky Way fields it is 11% to 18% higher, and its red gain is 2% to 15% below SPCC in five of six fields. PCC took about 10 to 13 seconds per stack (13 s on M 51) and SPCC about 45 seconds. With a shared stretch the pictures differ little; PCC gives the warmest galaxy core. With Siril's default per-channel stretch, the calibrated and uncalibrated pictures of M 51 came out identical. The user chose PCC as the default after seeing the pictures. Date not recorded. The Milky Way bias of the median star (dust reddens the field's stars) is why it was replaced by the Gaia white point.
- **Verdict:** Not judged.
- **Limits:** One camera; the white reference decides much of the PCC-SPCC difference. The Gaia white point is not yet compared with PCC and SPCC here.
- **To tune for your setup:** Choose the method by comparing pictures of your own targets. A field without Gaia colors is left uncalibrated with either method when PCC fails.
- **Regenerate with:** No script; measured by hand with Siril.
- **Guarded by tests:** `astrometricslib/pipelines/stacking/test/test_stack_preview.py` and `astrometricslib/pipelines/stacking/test/test_sun_like_balance.py`.
- **Raw record:** None kept.

### STK-28

**Green removal on color stacks**

- **Claim:** Uncalibrated color stacks have a strongly green sky. Siril's Remove Green Noise changes the linear sky of a calibrated stack by about 0.1%, but the stretch makes that a magenta sky, so the step runs only when the color calibration did not.
- **Settings it supports:**
  - config key `[Processing.Siril] preview_remove_green_noise_enabled` (default `true`). Relation: sanity check only; it is a warning threshold and blocks nothing.
- **Status:** Partly measured. Four stacks for the green cast and four for the effect.
- **Data you need:** Color stacks of a few targets.
- **Procedure:** Remake the preview with and without green removal (change the setting between runs) and compare the sky's mean red, green and blue values in the two JPEGs.

  ```python
  from astrometricslib import Astrometrics

  astro = Astrometrics()
  target = astro.targets.get("M 51")
  result = astro.processing.enhancement.run(target, target.stacks[0], force=True)
  print(result.preview_path, result.steps_run, result.previous_pictures)
  ```

  `processing.enhancement.run` keeps the old pictures in `_previous_preview` for the comparison. <!-- impl: astrometricslib.pipelines.stacking.post_processing.preview_remake.enhance_target -->
- **Acceptance criterion:** Not recorded (set after the result).
- **What to look at:** The sky's green-to-red ratio before calibration, and the change in the sky's green level (0 to 255) between the two pictures.
- **Our result:** The sky of four Nikon stacks had 1.5 to 2 times as much green as red. With the color calibration on, green removal moved the sky's green on M 51 and M 31 by about 2 levels out of 255 (date not recorded). Measured 2026-11-24 on the Siril PCC output of NGC 7023 (300 mm) and NGC 6992, read-only, in a scratch copy: the linear sky channels were equal to 0.2% after PCC, and `rmgreen` moved the sky by about 0.1% in the linear data. After the preview's strong stretch the sky's green over the mean of red and blue was 0.88 to 0.89 with `rmgreen` and 1.01 to 1.03 without it, so the step turned a neutral sky magenta. Since then the preview skips `rmgreen` when the color calibration (Siril PCC or the star-based fallback) succeeded, and keeps it when the calibration is off or failed. The setting stays the master switch, and `settings_used.remove_green_noise` in the preview record says whether the step ran and why.
- **Verdict:** Not judged.
- **Limits:** Few stacks; picture-level check only.
- **To tune for your setup:** Turn it off if it does nothing visible on your stacks.
- **Regenerate with:** No script; measured by hand.
- **Guarded by tests:** `astrometricslib/pipelines/stacking/test/test_stack_preview.py`.
- **Raw record:** None kept.

### STK-29

**The sky level of the preview stretch**

- **Claim:** Placing the brightest extended light at a fixed display brightness gives faint targets a lighter sky and bright targets a darker one, in the right order across many stacks.
- **Settings it supports:**
  - code constant `EXTENDED_LIGHT_BRIGHTNESS` = 0.36 <!-- impl: astrometricslib.pipelines.stacking.post_processing.sky_level.EXTENDED_LIGHT_BRIGHTNESS --> in `pipelines/stacking/post_processing/sky_level.py` (changing it means editing the code). Relation: sanity check only; it is a warning threshold and blocks nothing.
  - code constant `LIGHTEST_SKY_LEVEL` = 0.13 <!-- impl: astrometricslib.pipelines.stacking.post_processing.sky_level.LIGHTEST_SKY_LEVEL --> in `pipelines/stacking/post_processing/sky_level.py` (changing it means editing the code). Relation: sanity check only; it is a warning threshold and blocks nothing.
  - code constant `DARKEST_SKY_LEVEL` = 0.11 <!-- impl: astrometricslib.pipelines.stacking.post_processing.sky_level.DARKEST_SKY_LEVEL --> in `pipelines/stacking/post_processing/sky_level.py` (changing it means editing the code). Relation: sanity check only; it is a warning threshold and blocks nothing.
  - code constant `FALLBACK_SKY_LEVEL` = 0.18 <!-- impl: astrometricslib.pipelines.stacking.post_processing.sky_level.FALLBACK_SKY_LEVEL --> in `pipelines/stacking/post_processing/sky_level.py` (changing it means editing the code). Relation: sanity check only; it is a warning threshold and blocks nothing.
- **Status:** Partly measured. The lightest level (0.13) was set by eye on one stack (NGC 7331) from measured comparisons, and the rule was checked for order on 22 others.
- **Data you need:** Stacks of faint and bright targets from your camera.
- **Procedure:**

  ```python
  from astrometricslib.pipelines.stacking.post_processing.sky_level import choose_sky_level_for_file

  for path in ["/path/to/M_101_Stacked.fits", "/path/to/M_42_Stacked.fits"]:
      choice = choose_sky_level_for_file(path)
      print(path, choice.sky_level, choice.extended_light_snr, choice.reason)
  ```

  `choose_sky_level_for_file` is an internal function, not part of the public API; may change. <!-- impl: astrometricslib.pipelines.stacking.post_processing.sky_level.choose_sky_level_for_file -->
- **Acceptance criterion:** Fainter targets get lighter skies; then the pictures are judged by eye.
- **What to look at:** The chosen sky level (0 to 1 of full brightness) against the extended light's signal-to-noise ratio. Fainter targets should get lighter skies; then judge the pictures by eye.
- **Our result:** ASI533MM Pro stacks: 0.20 for M 101, M 81, M 27 and the faint star fields, about 0.19 for the Bubble Nebula, 0.11 for M 42. The tuned number was set by eye on the Bubble Nebula stack, where the user found a sky of 0.15 too black and chose a level near 0.20 from rendered options. On M 27 a sky of 0.234 looked grainier than 0.19; 0.18 was judged best on M 81; a sky of 0.11 gave M 42 the strongest contrast while M 101's faint arms nearly vanished. Checked on 22 other stacks, where the levels stayed in order. Dates not recorded.

  On 2026-11-21, once the preview was denoised after the stretch (STK-30), the lightest level was lowered from 0.20 to 0.13. On NGC 7331 (extended light 2.9σ above the sky, so held at the old cap) three previews were compared, all with Cosmic Clarity at 0.5: sky 0.20, 0.15 and 0.13 (display units 0 to 255, measured on the same places in each picture). Sky noise fell 7.41, 5.94, 5.25. The same noise after binning 4 by 4 pixels fell 2.94, 2.37, 2.10. The contrast-to-noise ratio of a galaxy arm rose 11.8, 13.4, 14.2. Star width did not grow: 3.30, 3.16, 3.11 px. The cost was a fainter arm over the sky (90, 81, 75) and less sharpness on the diffuse NGC 7320 (26.8, 21.5, 22.6; sharpness is not directly comparable across sky levels). The user chose 0.13 by eye. The method is in the comparison's `METHOD.md`; the measured table is in its `comparison.md`. Across the library, 28 of 49 stacks that have a preview move from a level above 0.13 to 0.13; the rest (bright targets and spectral stacks, at or below 0.13) are unchanged. Only NGC 7331 has been judged by eye at 0.13.
- **Verdict:** Not judged.
- **Limits:** Judged by eye; one camera; the 0.13 level was compared on one faint galaxy only.
- **To tune for your setup:** Raise `EXTENDED_LIGHT_BRIGHTNESS` for darker skies overall, lower it for lighter; adjust the two limits if your stacks are grainier or cleaner.
- **Regenerate with:** No script; judged by eye.
- **Guarded by tests:** `astrometricslib/pipelines/stacking/test/test_sky_level.py`.
- **Raw record:** None kept.

### STK-30

**Denoising after the stretch, and its strength**

- **Claim:** Cosmic Clarity's denoise removes far more visible grain when it runs after the stretch than before it. At strength 0.5 it halves the sky noise without widening stars, and costs little sharpness; higher strengths smear faint diffuse structure.
- **Settings it supports:**
  - config key `[Processing.CosmicClarity] denoise_strength` (default 0.5). Relation: confirmed by this entry. <!-- impl: astrometricslib.foundation.config.AppConfiguration.get_cosmic_clarity_denoise_strength -->
  - config key `[Processing.CosmicClarity] denoise_enabled` (default `true`). Relation: derived from this entry. <!-- impl: astrometricslib.foundation.config.AppConfiguration.get_cosmic_clarity_denoise_enabled -->
  - the order of the preview steps in `write_stack_preview`. Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.stacking.post_processing.stack_preview.write_stack_preview -->
- **Status:** Measured. Strength 0.5 against none, 0.7 and a GraXpert denoise on two stacks (NGC 7331 and M 31, 2026-11-21); the order on one stack (M 13).
- **Data you need:** Stacks of faint targets with visible sky grain, a copy of the library and config (so no real preview is rewritten), and Cosmic Clarity configured.
- **Procedure:** On the copy, call `write_stack_preview` for the same stack once per version, with a `PreviewSettings` that sets `denoise` and `denoise_strength` for that run only, and move each version's picture files to its own folder. Then measure each version's processed FITS (display units 0 to 255) at the same places, chosen once on the baseline: five star-free sky boxes (noise from `measure_sky_background`, and coarse grain after binning 4 by 4), ten isolated stars (fitted FWHM), and a faint diffuse neighbor (center minus surrounding ring).

  ```python
  from astrometricslib.pipelines.stacking.post_processing.preview_settings import PreviewSettings
  from astrometricslib.pipelines.stacking.post_processing.stack_preview import write_stack_preview

  # stack_path and steps come from the copy of the library; run on the copy only.
  for strength in (None, 0.5, 0.7):
      settings = (
          PreviewSettings(denoise=False)
          if strength is None
          else PreviewSettings(denoise=True, denoise_strength=strength)
      )
      write_stack_preview(stack_path, settings, steps)
  ```

  `write_stack_preview` and `PreviewSettings` are internal, not part of the public API; may change. <!-- impl: astrometricslib.pipelines.stacking.post_processing.stack_preview.write_stack_preview -->
- **Acceptance criterion:** Sky noise at least halved, median star width not more than 10% wider than without denoise, and the faint neighbor's sharpness not lower by more than 30%.
- **What to look at:** Sky noise (clipped spread of pixel differences 4 px apart, in display units), star FWHM, and the sharpness of a diffuse neighbor galaxy. A stronger denoise lowers noise more but flattens diffuse structure.
- **Our result:** On NGC 7331 (2026-11-21), strength 0.5 cut sky noise from 14.5 to 7.4 and the star FWHM went from 3.76 to 3.30 px; Stephan's Quintet member NGC 7320 fell in sharpness from 36.3 to 26.8 (to 18.8 at 0.7); the four compact members held. On M 31, sky noise fell from 8.4 to 4.3 and star FWHM from 2.29 to 2.13 px; M 32 was unchanged (3.97 to 4.03). Earlier, on the M 13 stack, visible grain fell by 22% with the denoise before the stretch and by 73% after it, and strength 0.9 had smeared the Quintet on 2026-10-04. The old default of 0.9 came from four stacks (M 101, M 57, NGC 4438, M 81), where it cut grain 14% to 39% more than 0.75.
- **Verdict:** Pass. The default is 0.5 (chosen by the user on 2026-11-21).
- **Limits:** Two targets measured; one camera (ZWO ASI 533MM Pro); the 0.7 result on M 31 was not compared by eye. GraXpert denoise (after the stretch, or before it on linear data) was also tried and gave less noise reduction at about three times the run time.
- **To tune for your setup:** Lower the strength if smooth areas look plastic or a faint galaxy looks smeared; raise it if grain remains.
- **Regenerate with:** The library calls above on a copy; the measurement scripts were scratch and are not kept.
- **Guarded by tests:** `astrometricslib/pipelines/stacking/test/test_stack_preview.py` and `astrometricslib/foundation/test/test_config_loader.py`.
- **Raw record:** None kept.

### STK-31

**The StarNet star-separated stretch**

- **Claim:** Stretching the stars on their own with an arcsinh curve of strength 1000 and blending them back at 0.8 gives rounder, more natural stars than the star toning, at the cost of half a minute per preview.
- **Settings it supports:**
  - code constant `DEFAULT_STAR_STRETCH` = 1000 <!-- impl: astrometricslib.pipelines.stacking.post_processing.starnet_stretch.DEFAULT_STAR_STRETCH --> in `pipelines/stacking/post_processing/starnet_stretch.py`. Relation: sanity check only; it is a warning threshold and blocks nothing.
  - code constant `DEFAULT_STAR_STRENGTH` = 0.8 <!-- impl: astrometricslib.pipelines.stacking.post_processing.starnet_stretch.DEFAULT_STAR_STRENGTH --> in `pipelines/stacking/post_processing/starnet_stretch.py`. Relation: sanity check only; it is a warning threshold and blocks nothing.
  - per-run settings `star_stretch` and `star_strength` of `processing.enhancement.run` (`EnhancementSettings`). Relation: sanity check only; it is a warning threshold and blocks nothing.
- **Status:** Partly measured. Run time is measured; the defaults were chosen by eye on three stacks.
- **Data you need:** Stacks of a galaxy, a nebula and a star field; StarNet set up in Siril.
- **Procedure:**

  ```python
  from astrometricslib import Astrometrics, EnhancementSettings

  astro = Astrometrics()
  for stretch in (300.0, 1000.0, 3000.0):
      settings = EnhancementSettings(starnet=True, star_stretch=stretch, star_strength=0.8)
      target = astro.targets.get("M 51")
      result = astro.processing.enhancement.run(target, target.stacks[0], settings)
      print(stretch, result.preview_path, result.steps_run)
  ```

- **Acceptance criterion:** Not recorded (set after the result).
- **What to look at:** By eye: how many faint stars show, and whether they look soft. The job log gives the time each step took.
- **Our result:** On M 81, M 51 and NGC 6992, StarNet added 33 to 56 seconds to a preview and gave rounder, more natural stars and a slightly cleaner galaxy than the star toning, with the sky at the same level. On M 51, a stretch of 300 showed few faint stars and 3000 made them soft; a strength of 0.6 left stars dim and 1.0 crowded the nebula. StarNet was poor on the core of M 13. Dates not recorded.
- **Verdict:** Not judged.
- **Limits:** Three stacks, judged by eye.
- **To tune for your setup:** Pass `star_stretch` and `star_strength` per run until the pictures look right, then change the defaults in the code.
- **Regenerate with:** No script; judged by eye.
- **Guarded by tests:** `astrometricslib/pipelines/stacking/test/test_starnet_stretch.py`.
- **Raw record:** None kept.

### STK-32

**Star toning and its noise-aware start**

- **Claim:** Dimming star light by a power of 1.8 restores some of the stars' brightness range. Counting light as a star only when it is at least 6 sky-noise widths above the local background stops the toning from dimming the sky itself.
- **Settings it supports:**
  - code constant `STAR_DIMMING_POWER` = 1.8 <!-- impl: astrometricslib.pipelines.stacking.post_processing.star_tone.STAR_DIMMING_POWER --> in `pipelines/stacking/post_processing/star_tone.py` (changing it means editing the code). Relation: sanity check only; it is a warning threshold and blocks nothing.
  - code constant `HIGHLIGHT_KNEE` = 0.65 <!-- impl: astrometricslib.pipelines.stacking.post_processing.star_tone.HIGHLIGHT_KNEE --> in `pipelines/stacking/post_processing/star_tone.py` (changing it means editing the code). Relation: sanity check only; it is a warning threshold and blocks nothing.
  - code constant `STAR_DIMMING_STARTS_AT` = 0.05 <!-- impl: astrometricslib.pipelines.stacking.post_processing.star_tone.STAR_DIMMING_STARTS_AT --> in `pipelines/stacking/post_processing/star_tone.py` (changing it means editing the code). Relation: sanity check only; it is a warning threshold and blocks nothing.
  - code constant `STAR_DIMMING_FULL_AT` = 0.12 <!-- impl: astrometricslib.pipelines.stacking.post_processing.star_tone.STAR_DIMMING_FULL_AT --> in `pipelines/stacking/post_processing/star_tone.py` (changing it means editing the code). Relation: sanity check only; it is a warning threshold and blocks nothing.
  - code constant `NOISE_WIDTHS_ABOVE_THE_BACKGROUND` = 6.0 <!-- impl: astrometricslib.pipelines.stacking.post_processing.star_tone.NOISE_WIDTHS_ABOVE_THE_BACKGROUND --> in `pipelines/stacking/post_processing/star_tone.py` (changing it means editing the code). Relation: derived from this entry.
  - on/off: config key `[Processing.Siril] preview_star_tone_enabled` (default `true`). Relation: sanity check only; it is a warning threshold and blocks nothing.
- **Status:** Partly measured. The noise-aware start is measured on four stacks; the power, the knee and the two fixed limits were chosen by eye.
- **Data you need:** Stretched pictures (the `_processed.fits` beside a stack) of galaxies with spiral-arm knots and of a star field.
- **Procedure:**

  ```python
  import numpy as np
  from astropy.io import fits

  from astrometricslib.pipelines.stacking.post_processing.star_tone import estimate_noise, tone_stars

  picture = np.asarray(fits.getdata("/path/to/M_51_Stacked_processed.fits", memmap=False), dtype=float)
  plane = picture if picture.ndim == 2 else picture.mean(axis=0)
  toned = tone_stars(picture)
  toned_plane = toned if toned.ndim == 2 else toned.mean(axis=0)
  print(estimate_noise(plane), np.median(plane), np.median(toned_plane))
  ```

  `tone_stars` <!-- impl: astrometricslib.pipelines.stacking.post_processing.star_tone.tone_stars --> and `estimate_noise` <!-- impl: astrometricslib.pipelines.stacking.post_processing.star_tone.estimate_noise --> are internal functions, not part of the public API; may change.
- **Acceptance criterion:** The sky level (median of the picture) does not change when the toning is applied.
- **What to look at:** The sky level (median of the picture) before and after toning: it should not change. The noise in stretched units (0 to 1): if it is above the 0.05 start, the fixed limit alone would treat the sky as stars.
- **Our result:** On M 51, M 106, M 81 and M 101, the sky noise was about 0.055 in stretched units, and with the fixed 0.05 start about 90% of sky pixels counted as star light. The toning halved the sky level (0.20 to about 0.10) and smeared the arms of M 81. With the 6-width start (about 0.26 to 0.34 in stretched units on these stacks) the sky level stays where the sky-level rule put it, and bright stars are still toned. The background under the stars lies 2 to 3 noise widths below the sky, so sky noise alone reaches 5.5 widths above it. The power 1.8 (against 1.4) and the knee 0.65 (against 0.5) were picked by the user on the Bubble Nebula. The 0.05 and 0.12 limits were set on the Bubble Nebula, M 81, M 45 and NGC 2244 (M 81's arm knots reach only 0.02 to 0.08 above the background). Toning each color channel alone turned the sky of M 51 yellow in the middle and blue at the edges, which is why a color picture is toned on its brightness. Dimming of the whole star: 2026-11-24, stand-ins from the library stacks of NGC 6992 (Nikon, 1200 by 1200 pixel crop) and M 81 (ZWO ASI533MM Pro, 1200 by 1200 pixel crop), stretched to a sky level of 0.20 with the preview's midtones curve; in-sample. Before the fix, the dimming was worked out per pixel, so the core of a faint star was dimmed and its wing was not. On NGC 6992, the toned over untoned excess of stars with a local peak of 0.18 to 0.35 was 0.33 at the center and 1.0 from 3 pixels out, a dark ring. Now the dimming is worked out at the brightest pixel within 6 pixels and applied to the star's whole light above the sky and one noise width. The same stars go 0.34, 0.37, 0.51, 0.72, 0.87 and 0.93 over the first six pixels, a steady rise with no plateau; those of 0.35 to 0.7 go 0.67, 0.68, 0.71, 0.77, 0.85 and 0.91 (before: 0.67, 0.59, 0.51, 0.68, 0.94, 0.99). On M 81, stars of 0.35 to 0.7 go 0.70, 0.71, 0.77, 0.89, 0.96 and 1.0 (before: 0.68, 0.54, 0.63, 1.0, 1.0). At the brightest unsaturated stars the output differs from the old one by a median of 0.0001 (largest 0.017) on NGC 6992 and 0.0001 (largest 0.009) on M 81. The sky level of the picture moves by less than 0.001. A 6000 by 4000 pixel, three-channel picture takes about the same time as before (5 to 7 seconds on a busy development computer). Judged on crops by eye as well; the dark rings are gone. The spread half-width of 6 pixels (about 2.5 star widths) was picked from 4, 5 and 6 pixels on these two stand-ins. The earlier results above have no recorded dates.
- **Verdict:** Not judged.
- **Limits:** Judged by eye except for the sky-level check and the profile check. Two stand-ins, one crop each. A nebula within the spread half-width of a star is dimmed with it.
- **To tune for your setup:** If faint structure is flattened, raise `STAR_DIMMING_STARTS_AT`; if the sky darkens, raise `NOISE_WIDTHS_ABOVE_THE_BACKGROUND`.
- **Regenerate with:** No script; measured by hand.
- **Guarded by tests:** `astrometricslib/pipelines/stacking/test/test_star_tone.py`.
- **Raw record:** None kept.

### STK-33

**Recognizing a bright extended object such as the Moon**

- **Claim:** The normal stretch whites out at most 0.12% of a nebula, galaxy or star field but 4.4% of the Moon, so a share of 1% switches to the bright-object stretch.
- **Settings it supports:**
  - code constant `SATURATED_FRACTION_LIMIT` = 0.01 in `pipelines/stacking/post_processing/bright_object.py` (changing it means editing the code). Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.stacking.post_processing.bright_object.SATURATED_FRACTION_LIMIT -->
  - `BRIGHT_OBJECT_BRIGHTNESS` = 0.55 <!-- impl: astrometricslib.pipelines.stacking.post_processing.bright_object.BRIGHT_OBJECT_BRIGHTNESS --> and `WHITE_POINT_PERCENTILE` = 99.8 <!-- impl: astrometricslib.pipelines.stacking.post_processing.bright_object.WHITE_POINT_PERCENTILE --> in the same file (chosen by eye). Relation: sanity check only; it is a warning threshold and blocks nothing.
- **Status:** Partly measured. 38 stacks for the white share, but the Moon is the only bright object among them.
- **Data you need:** Your stacks of normal targets and of the Moon (or another large bright object).
- **Procedure:**

  ```python
  from astrometricslib.pipelines.stacking.post_processing.bright_object import (
      choose_bright_object_stretch_for_file,
  )

  for path in ["/path/to/Moon_Stacked.fits", "/path/to/M_45_Stacked.fits"]:
      stretch = choose_bright_object_stretch_for_file(path)
      print(path, None if stretch is None else stretch.white_fraction)
  ```

  `choose_bright_object_stretch_for_file` is an internal function, not part of the public API; may change. <!-- impl: astrometricslib.pipelines.stacking.post_processing.bright_object.choose_bright_object_stretch_for_file --> It returns `None` for a normal stack; `white_fraction_after_autostretch` gives the share for any stack. <!-- impl: astrometricslib.pipelines.shared.image_scaling.white_fraction_after_autostretch -->
- **Acceptance criterion:** The limit sits between the brightest normal stack and the bright objects.
- **What to look at:** The share of pixels the normal stretch pushes to white (0 to 1). The limit should sit between the brightest normal stack and the bright objects.
- **Our result:** On 38 stacks the normal stretch whited out 4.4% of the Moon and at most 0.12% (M 45) of every nebula, galaxy and star field. 1% is eight times above the others and four times below the Moon. Date not recorded.
- **Verdict:** Not judged.
- **Limits:** The Moon only. A planet covers well under 0.01% of the frame and is not caught.
- **To tune for your setup:** If a bright nebula core switches route, raise the limit; if a smaller bright object does not, lower it.
- **Regenerate with:** No script; measured by hand.
- **Guarded by tests:** `astrometricslib/pipelines/stacking/test/test_bright_object.py`.
- **Raw record:** None kept.

### STK-34

**Raw-frame check: star-count limits and the faint-trail detector**

- **Claim:** On the frames below, a typical frame held several thousand bright regions and the frame exposed during a drift held under a quarter of that, so a low limit of half the batch median separates them. On four M 13 lights the star count stayed within 4% of the batch median, and the one light with a faint trail crossed the high limit only because of the trail. The faint trail stood far above the noise level of the trail detector's threshold.
- **Settings it supports:**
  - code constant `LOW_STAR_FRACTION` = 0.5 in `pipelines/shared/quality/raw_frame_check.py` (changing it means editing the code). Relation: sanity check only; it is a warning threshold and blocks nothing. <!-- impl: astrometricslib.pipelines.shared.quality.raw_frame_check.LOW_STAR_FRACTION -->
  - code constant `HIGH_STAR_MULTIPLE` = 1.4 in the same file. Relation: sanity check only; it is a warning threshold and blocks nothing. <!-- impl: astrometricslib.pipelines.shared.quality.raw_frame_check.HIGH_STAR_MULTIPLE -->
  - code constants `TRAIL_BLOCK_PIXELS` = 4, `TRAIL_THRESHOLD_SIGMA` = 3.0, `TRAIL_STAR_SIGMA` = 60.0 and `TRAIL_MIN_DIAGONAL_FRACTION` = 0.25 in the same file (the last is also an argument of `check_raw_frames`). Relation: sanity check only; it is a warning threshold and blocks nothing. <!-- impl: astrometricslib.pipelines.shared.quality.raw_frame_check.TRAIL_BLOCK_PIXELS --> <!-- impl: astrometricslib.pipelines.shared.quality.raw_frame_check.TRAIL_THRESHOLD_SIGMA --> <!-- impl: astrometricslib.pipelines.shared.quality.raw_frame_check.TRAIL_STAR_SIGMA --> <!-- impl: astrometricslib.pipelines.shared.quality.raw_frame_check.TRAIL_MIN_DIAGONAL_FRACTION -->
- **Status:** Partly measured. One session for the low limit and one set of four clean lights and one trailed light for the high limit and the trail detector; no limit was fitted to these frames.
- **Data you need:** A batch of raw light frames of one field from one session. Ideally the batch holds a frame exposed during a drift or a cloud, and a frame crossed by a satellite or aircraft trail. A clean batch of the same field gives the normal spread of the star count.
- **Procedure:**
  1. Run the raw-frame check on the batch and read each frame's star count, the longest straight trail and its angle.
  2. Divide each star count by the batch median and compare with the two limits.
  3. For the trail detector, find the frame with the trail and read the peak of the trail's regions in noise units from the star detection step, and the share of blocks in pure noise above the block threshold.

  ```python
  from astrometricslib import Astrometrics

  astro = Astrometrics()
  diagnostics = astro.quality
  check = diagnostics.measure_frames("M 13", kind="raw_check", limit=300)
  for row in check.frames:
      print(row.get("path"), row.get("star_count"), row.get("line_trail_px"), row.get("line_trail_angle_deg"))
  ```

  `QualityFrames.measure` <!-- impl: astrometricslib.api._quality_frames.QualityFrames.measure --> runs `check_raw_frames` (internal function, not part of the public API; may change). <!-- impl: astrometricslib.pipelines.shared.quality.raw_frame_check.check_raw_frames -->
- **Acceptance criterion:** Not recorded (set after the result).
- **What to look at:** Each frame's star count (connected bright regions) divided by the batch median, with no units; the longest straight trail in pixels; and the peak of the trail's regions in noise units (multiples of the noise standard deviation).
- **Our result:** The star counts for the typical and drifting frames come from a session of 2026-10-02 (STK-01 describes a 56-frame target of the same date; that they are the same session is not recorded). The other rows come from M 13 lights whose date is not recorded. Sample sizes beyond those named are not recorded, and no uncertainty was estimated. The result is in-sample for the trail detector and was measured with an earlier version of the check (code version not recorded).

  | Measurement | Value |
  | --- | --- |
  | Bright regions in a typical frame, 2026-10-02 | 3,200 to 3,550 |
  | Bright regions in the frame exposed during a 2 min drift | 783 (under a quarter of typical) |
  | Bright regions in four clean M 13 lights | 602 to 635 (within 4% of the median) |
  | Bright regions in the M 13 light with a faint trail | 934 against a median of 624 (1.50 times) |
  | Peak of the faint trail after the smoothing used for star detection | about 40 noise units |
  | The 353 detection regions on the trail | median peak 42, 90th percentile 50 noise units |
  | Other detection regions | half peaked above about 95 noise units |
  | Share of pure-noise blocks above 3 noise units | 0.13% |
  | Longest straight chains of stars and noise in the clean M 13 lights | 20 to 228 px (376 px on the spectroscopy frame, where the spectrum is a straight streak) |
  | Longest straight trail found in the trailed light | 3,220 px |
  | Run time of the trail detector on a 3008 by 3008 frame | about 0.3 s |

- **Verdict:** Not judged.
- **Limits:** One session and one trailed frame, from one camera. The high limit of 1.4 was designed to mirror the low limit and was not fitted. No false-alarm rate of the trail detector on a large clean set was measured. The 0.13% is the noise share for a Gaussian model, not a count on real blocks.
- **To tune for your setup:** If clean frames are flagged for a high count, raise `HIGH_STAR_MULTIPLE`; if trailed frames pass, lower `TRAIL_MIN_DIAGONAL_FRACTION`. Re-run step 1 on a batch with a known trail after each change.
- **Regenerate with:** No script; measured by hand with the calls above.
- **Guarded by tests:** `astrometricslib/pipelines/shared/quality/test/test_raw_frame_check.py` checks the rules on made-up frames.
- **Raw record:** None kept.

### STK-35

**Gain and read noise measured from flat and bias pairs in the library**

- **Claim:** `measure_sensor_noise` reproduces the hand-measured gain and read noise of the ASI 533MM Pro at gain setting 0, offset 10 and 1x1 from the stored calibration frames: the gain to within 0.1% and the read noise to within 1.3%.
- **Settings it supports:**
  - code constants `MINIMUM_FLAT_PAIRS` = 5 and `MINIMUM_BIAS_PAIRS` = 3 in `pipelines/stacking/pre_processing/sensor_noise.py` (changing them means editing the code). Relation: sanity check only; it is a warning threshold and blocks nothing. The run used 15 and 5 pairs, so it does not show that fewer pairs suffice. <!-- impl: astrometricslib.pipelines.stacking.pre_processing.sensor_noise.MINIMUM_FLAT_PAIRS --> <!-- impl: astrometricslib.pipelines.stacking.pre_processing.sensor_noise.MINIMUM_BIAS_PAIRS -->
  - code constant `CENTRAL_REGION_SHAPE_PIXELS` = (1000, 1000) in the same file. Relation: confirmed by this entry. It is the region the hand measurement used. <!-- impl: astrometricslib.pipelines.stacking.pre_processing.sensor_noise.CENTRAL_REGION_SHAPE_PIXELS -->
  - code constants `MAXIMUM_TEMPERATURE_SPREAD_C` = 1.0 and `EXPOSURE_RELATIVE_TOLERANCE` = 0.001 in the same file. Relation: sanity check only; it is a warning threshold and blocks nothing. The frames passed both. <!-- impl: astrometricslib.pipelines.stacking.pre_processing.sensor_noise.MAXIMUM_TEMPERATURE_SPREAD_C --> <!-- impl: astrometricslib.pipelines.stacking.pre_processing.sensor_noise.EXPOSURE_RELATIVE_TOLERANCE -->
- **Status:** Partly measured. One camera, one setting and one temperature, checked against the hand measurement of [PHO-03](photometry.md#pho-03) on the same frames; the pair minimums, the 300 s pairing gap and the linearity refusal are not tested on real data. Synthetic frames of known gain also pass. The pair minimums are not tested below the data used.
- **Data you need:** For one camera setting, at one sensor temperature: 5 or more pairs of flat frames of one exposure and 3 or more pairs of bias frames, all indexed in the calibration library.
- **Procedure:**
  1. Call `measure_sensor_noise` on the calibration catalog for the camera and setting. It writes nothing; `record_sensor_noise` would write the profile.
  2. Compare the gain and read noise with a hand measurement ([PHO-03](photometry.md#pho-03)) and check that the gain spread across pairs is small.

  ```python
  from astrometricslib import Astrometrics, CaptureSetting

  astro = Astrometrics()
  camera = astro.observatories.configurations.query(text="ASI 533")[0].camera
  setting = CaptureSetting(
      camera=camera.name,
      gain=0,
      offset=10,
      binning=1,
      temperature_c=-10,
      telescope="Apertura 75Q",
      filter_name="L",
  )
  result = astro.calibration.measure_sensor_noise(camera, setting)
  print(result.gain_e_per_adu, result.gain_spread_e_per_adu, result.read_noise_adu, result.read_noise_e)
  ```

  `CalibrationCatalog.measure_sensor_noise` <!-- impl: astrometricslib.api.calibration.CalibrationCatalog.measure_sensor_noise --> pairs the flats by their `DATE-OBS` time (at most 300 s apart, so a pair never spans two sessions; `MAXIMUM_PAIR_GAP_SECONDS`) <!-- impl: astrometricslib.pipelines.stacking.pre_processing.sensor_noise.MAXIMUM_PAIR_GAP_SECONDS --> and the biases in file-name order, refuses flats above the camera profile's photometric linearity limit, and calls `measure_sensor_noise`. <!-- impl: astrometricslib.pipelines.stacking.pre_processing.sensor_noise.measure_sensor_noise -->
- **Acceptance criterion:** The gain agrees with the hand value within 0.5%. The read noise is not given a criterion.
- **What to look at:** The gain in electrons per ADU and its spread across the flat pairs, the read noise in ADU (RMS and from the median absolute deviation) and in electrons, and the pair counts.
- **Our result:** Stored calibration library frames of the ASI 533MM Pro at gain setting 0, offset 10, 1x1, -10 C (mean -9.88 C), 0.55 s flats through the Apertura 75Q; run on 2026-10-22 with the code of branch `94-phase2a-sensor-noise`, on a copy of the configuration, without saving. The hand values are from 2026-10-11 ([PHO-03](photometry.md#pho-03)).

  | Quantity | L flats | SPEC flats | Hand measurement |
  | --- | --- | --- | --- |
  | Gain (e-/ADU) | 0.7823 | 0.7825 | 0.783 (L), 0.782 (SPEC) |
  | Spread across pairs | 0.0024 | 0.0014 | 0.0004 |
  | Flat pairs | 15 | 15 | 15 |
  | Signal (ADU) | 28871 | 25629 | about 28,000 |
  | Read noise, RMS (ADU) | 4.821 | 4.821 | 4.88 |
  | Read noise, MAD (ADU) | 4.193 | 4.193 | 4.19 |
  | Read noise (e-) | 3.772 | 3.772 | 3.8 |
  | Bias pairs | 5 | 5 | 5 |

  The criterion is met by the data: the gain is within 0.1% (0.7823 against 0.783, and 0.7825 against 0.782). The result above was made with pairing by file name; the pairing by time has not been re-run on the real flats. On synthetic flats from two sessions of different sensitivity pattern (11 frames, the first session with an odd count, true gain 0.8 e-/ADU) pairing by file name put one pair across the two sessions and gave a spread across pairs of 0.35 e-/ADU against 0.015 for pairing by time; the medians were within 0.002 of each other.

  The RMS read noise is 1.2% below the hand value. Taking the difference of two frames cancels the bias level, so the mean-bias subtraction is not the cause. The likely causes are that the new code pairs the bias frames in file-name order and takes the median of the five pair values, where the hand figure pooled hand-chosen pairs and the RMS is sensitive to a few hot pixels or cosmic-ray hits in a pair. The MAD figure agrees to 0.1%, which fits that explanation, but the individual pair values of the hand run were not kept, so it is not proven. The gain differs by under 0.1%, inside the pair spread.
- **Verdict:** Not judged.
- **Limits:** One camera, one gain setting and one temperature, and the same frames as the hand measurement, so the two are not independent. Both use one signal level, so neither shows whether the sensor is linear. The spread across pairs (0.0024) is larger than the hand run's 0.0004; the cause is not known, and a pair across two sessions (possible with pairing by file name) is one candidate that the pairing by time removes. The pair minimums were not tested with fewer pairs.
- **To tune for your setup:** If the spread across pairs is large, raise `MINIMUM_FLAT_PAIRS`. Measure each gain setting you observe with, and check the result against a hand measurement the first time.
- **Regenerate with:** The call in the procedure; add `save=True` to write the camera profile.
- **Guarded by tests:** `astrometricslib/pipelines/stacking/test/pre_processing/test_sensor_noise.py` and `astrometricslib/pipelines/stacking/test/test_sensor_noise_run.py` make flats and biases of known gain (0.8 e-/ADU) and read noise (4 ADU) with Poisson and Gaussian noise and require both back within 2% (3% in the library test).
- **Raw record:** None kept.

### STK-36

**Stack noise in fixed empty apertures, and how it falls with frame count**

- **Claim:** The noise of a stack, measured as the scatter of the summed sky in up to 100 empty patches of 4 pixels radius (chosen by a pixel mask made before placement, away from bright stars and from faint sources found in the stack's own pixels), divided by the flux of 10 reference stars (each measured in an aperture 3 times the star width, as a ratio to its value on the first stack), falls as one over the square root of the effective number of frames. The requirement is agreement within 5% for stacks of 15 to 61 frames. The data in hand cannot test that precision: each spread of 100 patches has an error of 11.7%, and a 5% error needs about 540 independent patches.
- **Settings it supports:**
  - code constants `NOISE_APERTURE_COUNT` = 100 in `pipelines/stacking/post_processing/aperture_placement.py` and `APERTURE_RADIUS_PX` = 4.0 in `pipelines/stacking/post_processing/stack_image.py`. Relation: sanity check only; it is a warning threshold and blocks nothing. One target and one night were measured, with these values only. <!-- impl: astrometricslib.pipelines.stacking.post_processing.aperture_placement.NOISE_APERTURE_COUNT --> <!-- impl: astrometricslib.pipelines.stacking.post_processing.stack_image.APERTURE_RADIUS_PX -->
  - code constant `REFERENCE_STAR_COUNT` = 10 (with `MINIMUM_USABLE_REFERENCE_STARS` = 5) in `pipelines/stacking/post_processing/aperture_placement.py`. Relation: sanity check only; it is a warning threshold and blocks nothing. <!-- impl: astrometricslib.pipelines.stacking.post_processing.aperture_placement.REFERENCE_STAR_COUNT -->
  - code constants `REFERENCE_APERTURE_FWHM_MULTIPLE` = 3.0 in `pipelines/stacking/post_processing/aperture_placement.py` and `MAXIMUM_ROTATION_DEG` = 0.5 (with `ROTATION_STEP_PX` = 1) in `pipelines/stacking/post_processing/stack_noise.py`. Relation: sanity check only; it is a warning threshold and blocks nothing. They are design estimates. Since 2026-10-26 the stored reference stars are matched by a shift and a rotation about the image center (up to 0.5°, trial steps of 1 px at the farthest corner, about 37 trials for a 3000 px stack) instead of a shift alone (limit 0.1°), and a stack that may not choose apertures uses the set its library stack recorded instead of the deepest one. Motivating observation, M 81 on the copy: the earlier-nights subset stack was lined up on a frame whose header rotation was about 0.2° off, and a shift alone gave 3 of 10 agreeing stars (refused), while a rotation of 0.16 to 0.24° gave 9 of 10. M 81's file held a stale `exp=60` set (effective count 22.1) and the current `exp=300` set (9.2, unequal folded weights); the odd–even difference picked the deeper stale set and refused (0 usable reference stars in the 300 s frame). The header rotation errors of 0.07 to 0.21° are from M 81's 2026-01 frames against real plate solves (the data set and the dates of the solves are not recorded here). Checked on synthetic stacks only (`test_stack_noise.py`); the real-data run is not recorded. Status: Design estimate. <!-- impl: astrometricslib.pipelines.stacking.post_processing.aperture_placement.REFERENCE_APERTURE_FWHM_MULTIPLE --> <!-- impl: astrometricslib.pipelines.stacking.post_processing.stack_noise.MAXIMUM_ROTATION_DEG -->
  - code constants `FAINT_SOURCE_THRESHOLD_SIGMAS` = 3.5, `FAINT_SOURCE_SMOOTHING_SIGMAS_PX` = (1.5, 3.0, 6.0), `FAINT_SOURCE_HIGH_PASS_SIGMA_PX` = 12 and `faint_source_clearance_px()` = 13 (the sky ring's outer radius plus 1 px, for the rounding of the aperture's center to a pixel) in `pipelines/stacking/post_processing/aperture_placement.py`. Relation: sanity check only; it is a warning threshold and blocks nothing. The injection and bias tests below used synthetic fields and one real stack, so the values stay design estimates. At 3.5 the rule changed the noise of pure noise by under 1% (paired against the old placement, measured again with the current code); 3.0 pulled it down by 1 to 2% and 2.5 by 8% (an earlier run), so 3.5 was kept. <!-- impl: astrometricslib.pipelines.stacking.post_processing.aperture_placement.FAINT_SOURCE_HIGH_PASS_SIGMA_PX --> <!-- impl: astrometricslib.pipelines.stacking.post_processing.aperture_placement.FAINT_SOURCE_THRESHOLD_SIGMAS --> <!-- impl: astrometricslib.pipelines.stacking.post_processing.aperture_placement.FAINT_SOURCE_SMOOTHING_SIGMAS_PX --> <!-- impl: astrometricslib.pipelines.stacking.post_processing.aperture_placement.FAINT_SOURCE_HIGH_PASS_SIGMA_PX --> <!-- impl: astrometricslib.pipelines.stacking.post_processing.aperture_placement.faint_source_clearance_px -->
  - code constant `REPLACEMENT_DEPTH_FACTOR` = 2 in `pipelines/stacking/post_processing/empty_apertures.py`. Relation: sanity check only; it is a warning threshold and blocks nothing. It is a design estimate. A stored set is replaced when a library stack has at least twice the effective frame count of the stack that chose it; no data tested the factor. <!-- impl: astrometricslib.pipelines.stacking.post_processing.empty_apertures.REPLACEMENT_DEPTH_FACTOR --> Since 2026-10-26 a set is kept per camera, optic and exposure length of the frame the stack is lined up on, and the factor applies within one such set. The reason, on a copy of M 27: a three-group stack lined up on a 120 s frame kept the set chosen on the 60 s stack, its 10 reference stars all saturated in the 120 s frame, and no noise was stored. The fix is checked on synthetic stacks only (`test_stack_noise.py`); the real-data check waits for the forced restack. <!-- impl: astrometricslib.pipelines.stacking.post_processing.aperture_storage.find_library_set_key -->
  - code properties `CameraProfile.usable_peak_level_adu` and `CameraProfile.pixel_saturation_level_adu` in `models/camera_profile.py`, which set the registration reference frame's saturation check (`_saturation_check` in `pipelines/stacking/post_processing/stack_noise.py`) and the saturated pixel count. Relation: sanity check only; it is a warning threshold and blocks nothing. The pixel-saturation level is the profile's saturation threshold capped at its clip ceiling, and an assumed clip ceiling still caps. The usable peak is that level capped again at the photometric linearity limit when the profile has one. For the ASI533MM Pro (threshold 65,000 ADU, ceiling 65,532 ADU, linearity limit 60,000 ADU) the pixel-saturation level is 65,000 ADU and the usable peak 60,000 ADU. For the D5300 the profile's threshold is an assumed 65,000 ADU above the measured clip of 16,383 ADU, so both levels are 16,383 ADU, and the check fires only at the clip itself. A saturated pixel fraction is stored with the level it was counted at, and the stage measures it again when that level differs. These are design rules, not measured values. No data set tests them. <!-- impl: astrometricslib.models.camera_profile.CameraProfile.usable_peak_level_adu --> <!-- impl: astrometricslib.models.camera_profile.CameraProfile.pixel_saturation_level_adu -->
  - code constant `PLATE_SOLVE_WCS_SOURCE` in `pipelines/stacking/post_processing/empty_apertures.py`. It is the `wcs_source` stored with an aperture set chosen from the stack's own plate solve (`AstrometryPipeline.solve_wcs`), so sets whose positions came from a plate solve can be told from sets chosen with a frame's header. Sets written by older versions hold longer texts that begin with it (", refit to cached Gaia" and ", not refit"), which are still read as plate-solved. Relation: sanity check only; it is a warning threshold and blocks nothing. Status: Design estimate. The stack solve is the plate solver's own and sends no query. <!-- impl: astrometricslib.pipelines.stacking.post_processing.empty_apertures.PLATE_SOLVE_WCS_SOURCE -->
  - code constant `SEED_SEARCH_RADIUS_PX` = 500 in `pipelines/stacking/post_processing/stack_noise.py`. Relation: sanity check only; it is a warning threshold and blocks nothing. The value was chosen from the one night below, where frame headers disagreed with the true star positions by up to 82 px. <!-- impl: astrometricslib.pipelines.stacking.post_processing.stack_noise.SEED_SEARCH_RADIUS_PX -->
- **Status:** Partly measured. One target, one night and one camera. The aperture count, aperture radius, reference star count and the 500 px search radius are design estimates (the stacking table). The synthetic test recovers a known noise, with and without faint stars and a nebula, within 10% where the mask's scale is raised by at most about 2 times, and fails where sources dominate that scale (see the masked-regime table). The 5% criterion is not tested at the required precision: on M 57 the three subsets lie 9 to 31% below the prediction, with errors of 14 to 20% on each ratio, and the subsets are nested and share frames with the library stack. The numbers on M 57 used a set defined by the 61-frame library stack (effective count 40.8).
- **Data you need:** A target with at least 40 light frames of one setting from one night, stacked with the stacking pipeline, and the same frames available to stack again as subsets.
- **Procedure:**
  1. Stack the target. The stacking stage measures the noise and stores it as `stacking.empty_aperture_noise_normalized`.
  2. Run the growth job, which stacks subsets of the same frames and measures each one in the same apertures.
  3. Compare each subset's noise with the stack's noise scaled by sqrt(61 / n).

  ```python
  from astrometricslib import Astrometrics

  astro = Astrometrics()
  astro.quality.stacks.record_noise_growth(astro.targets.get("M 57"), include=["odd_even_difference"])
  for row in astro.quality.records.query(
      metric="stacking.empty_aperture_noise_normalized", target=astro.targets.get("M 57")
  ):
      print(row.subject.subject_id, row.value, row.uncertainty)
  ```

  To see the placement, call `analyze_faint_sources` <!-- impl: astrometricslib.pipelines.stacking.post_processing.aperture_placement.analyze_faint_sources --> on the stack's pixels (the distance of every pixel to the nearest flagged pixel, the mask's noise scale at each smoothing, and the flagged and excluded shares) and `place_empty_apertures` <!-- impl: astrometricslib.pipelines.stacking.post_processing.aperture_placement.place_empty_apertures --> for the positions; to repeat the bias test, call `place_empty_apertures` on pure noise with and without the mask. To repeat the paired test, call `measure_stack_noise` on the library stack (with `depth=StackDepth(frames, effective_frames)`) and on each subset (with `may_choose_apertures=False`), then `paired_noise_ratio` <!-- impl: astrometricslib.pipelines.stacking.post_processing.difference_noise.paired_noise_ratio --> on their `aperture_sums`, reference fluxes and `aperture_identity`. Delete the target's `quality_apertures.json` (or call `reset_apertures`) so the next stack chooses new apertures with the current rule. A set is also replaced by itself when a library stack has twice the effective frame count of the stack that chose it; the new set has a new identity, and the stored rows of the old and new sets are never compared.

  `QualityStacks.record_noise_growth` <!-- impl: astrometricslib.pipelines.stacking.noise_records.record_noise_growth --> splits the library stack's frames by night and stacks subsets with `stack_frame_subset` <!-- impl: astrometricslib.pipelines.stacking.subset_stack.stack_frame_subset -->. The noise comes from `measure_stack_noise`. <!-- impl: astrometricslib.pipelines.stacking.post_processing.stack_noise.measure_stack_noise -->
  The aperture set a stack used is stored as the metric `stacking.aperture_set_number` (definition version 1) on every noise stack subject, so that a later comparison of two stacks can tell whether they share one set. The set's identity is the text `v<version>-<12 hex digits>`. It is stored as the whole number `file_version * 2**48 + int(hex, 16)`, which is exact below `2**53` (the version is capped at 31). `aperture_identity_to_number` <!-- impl: astrometricslib.pipelines.stacking.post_processing.empty_apertures.aperture_identity_to_number --> and `aperture_identity_from_number` <!-- impl: astrometricslib.pipelines.stacking.post_processing.empty_apertures.aperture_identity_from_number --> convert both ways, and `aperture_set_measurement` <!-- impl: astrometricslib.pipelines.stacking.post_processing.record_quality.aperture_set_measurement --> builds the row. The number has no size or direction and is only compared for equality. Stacks made before this row existed have none, and it cannot be added later: the identity was kept only in the text of a row's reason. A pair of stacks with one of them is therefore not checkable by the forecast check ([WAY-70](wayfinding.md#way-70)). Status: design estimate. Only unit tests have run it (round trip, the 2**53 limit, one row per noise stack); no real stack has been re-measured with it.

- **Acceptance criterion:** Each subset's noise is within 5% of the 1/sqrt(n) prediction made from the full stack.
- **What to look at:** The normalized noise (noise in the empty patches divided by the flux of the reference stars; no units) of the stack and of each subset, with the stated uncertainty. The error of the noise is 1.1664 times the noise divided by sqrt(n) for n patches (the error of a spread taken as 1.4826 times the median absolute deviation); the earlier formula, 1 / sqrt(2 (n - 1)), is that of a standard deviation and was a third too small, 7% instead of 12% for 100 patches.
- **Our result:** Two placements are reported. The aperture placement paragraph at the end of this result is the current one; the table before it was measured with the first placement (apertures away from the 400 brightest stars only) and no longer describes the code. M 57, night of 2026-10-03, 61 frames, ZWO ASI 533MM Pro, 3008 by 3008 pixels. Stack run on 2026-10-23 on scratch copies of the frames with the cloud and target alignment check off; the light frames were not changed. The numbers below were measured again on 2026-10-23 with the corrected error and the new flux scale (reference stars in an aperture of 3 times the star width, as a ratio to the first stack). The stack's normalized noise was 2.65e-4 with an uncertainty of 3.1e-5 (100 patches of 4 px; 11.7% from the noise, the flux scale adds nothing on the stack that defines it). The earlier table used the old scale (4.245e-4), which is not comparable.

  | Frames | Normalized noise | Zero point | 1/sqrt(n) prediction | Difference | In combined sigma |
  | --- | --- | --- | --- | --- | --- |
  | 15 | 5.13e-4 (6.0e-5) | 0.813 | 5.35e-4 (6.2e-5) | -4% | 0.26 |
  | 30 | 4.36e-4 (5.1e-5) | 0.895 | 3.78e-4 (4.4e-5) | +15% | 0.87 |
  | 45 | 2.98e-4 (3.5e-5) | 1.020 | 3.09e-4 (3.6e-5) | -3% | 0.22 |

  The prediction is the stack's value times sqrt(61 / n), with its error scaled the same way. The last column divides the difference by the two errors added in quadrature. The subsets share frames with the full stack, so the real errors of the differences are smaller and these values are upper limits. The 30-frame point lies 15% above the prediction and is within one combined sigma. The first-guess headers of the subsets were moved onto the stored stars by shifts of 4 to 25 pixels, and the stars agreed to 0.2 px rms or better. The subset stacks of this run had no registration reference frame to check saturation against, so only the stack that chose the stars used the camera-profile saturation check. The earlier statement that the differences were "0.4, 0.6 and 3.0 times the errors" used the old error and old flux scale and no longer stands.

  The run also showed that Ekos writes `CRVAL1` and `CRVAL2` equal to the commanded pointing and no plate-solve card, so the frame headers do not say where the stars are. The headers of that night disagree with each other by up to 82 px (frame header predictions differ by 27 px and 82 px; the stars moved by -7 to +6 px in Siril's output). Because of this every stack, with a header solution or without, is moved onto the stored reference stars by a shift before it is measured (`_move_guess_onto_reference_stars`), and the shift, the number of stars that agreed and their leftover position error are written in the reason of the noise rows. <!-- impl: astrometricslib.pipelines.stacking.post_processing.stack_noise._move_guess_onto_reference_stars --> The frame's star list for the coordinate check must also keep saturated stars, since the averaged stack keeps them (on this stack 0 of 10 stars matched before that was fixed).
  Aperture placement (2026-10-23, branch `94-noise-aperture-fix`; numbers re-run after the board's fixes). The half-stack work of [STK-38](#stk-38) showed that the first placement left faint stars in the "empty" apertures: 18 of 100 sums lay more than 5 robust sigma from the median, the sums of two disjoint halves correlated at 0.9996, and the largest sum was 26,000 ADU. The placement now also keeps every aperture 13 px (the sky ring's outer radius plus 1 px) from any flagged pixel of a mask made from the stack itself, before any aperture is drawn: the stack minus its 12 px Gaussian-smoothed copy (the large-scale background), smoothed at 1.5, 3 and 6 px, with a pixel flagged when any of the three lies more than 3.5 robust sigma (1.4826 times the median absolute deviation of that smoothed image, taken over the pixels that hold data) above zero. The apertures are chosen by a pixel mask made before placement, not by their own sums. The mask is not unbiased by construction: a 3.5σ noise peak within 1.5 px of an aperture's center can put it inside the excluded zone. The measured bias on pure noise is under 1% (below). On the M 57 library stack the mask flagged 9.1% of the pixels, 79% of the pixels lie within 13 px of a flagged pixel, and 100 apertures were still placed. The set was chosen on the library stack (61 frames, effective count 40.8; a private aperture file, the copy's own file was not changed) and applied to the same stacks:

  | Stack | Frames | Noise, first placement | Noise, current | Expected (STK-38) | Current / expected |
  | --- | --- | --- | --- | --- | --- |
  | Library | 61 | 1.65e-3 | 1.07e-3 (1.2e-4) | 4.30e-4 | 2.5 |
  | Subset | 45 | 1.90e-3 | 1.13e-3 (1.3e-4) | 5.07e-4 | 2.2 |
  | Subset | 30 | 1.86e-3 | 1.12e-3 (1.3e-4) | 6.36e-4 | 1.8 |
  | Subset | 15 | 2.55e-3 | 1.45e-3 (1.7e-4) | 9.47e-4 | 1.5 |

  The noise on the library stack fell by 35%. Of the two halves (odd and even frames), the noise of half A fell from 2.27e-3 to 1.34e-3 (2.1 times the model) and that of half B from 1.86e-3 to 1.12e-3 (1.8 times). The difference of the halves, which cancels what they share, was 1.03e-3 with the first placement and 1.05e-3 with the current one, 1.32 times the model, with an error of 12%. The halves' sums correlate at 0.76 (0.9996 before). Some shared structure is left, so the current noise is still about twice the model's. This run's set differs from the one of the first pass of this work (a 12 px clearance, a scale taken over every pixel), whose library noise was 9.3e-4; the two differ by 1.2 times the error of one measurement, which shows how far a different set of 100 apertures can move one value.

  Paired test of the 1/sqrt(n) rule (`paired_noise_ratio`: the subset's normalized spread over the library stack's, in the same 100 apertures; the error is a bootstrap over the apertures and does not include which frames the subset holds). The prediction is the square root of the ratio of the effective frame counts (40.8 for the library; 8.4, 18.6 and 29.3 for the subsets):

  | Frames | Ratio, subset / library | Prediction | Difference | In sigma of the ratio |
  | --- | --- | --- | --- | --- |
  | 15 | 1.52 (0.31) | 2.21 | -31% | 2.2 |
  | 30 | 1.07 (0.20) | 1.48 | -28% | 2.1 |
  | 45 | 1.07 (0.15) | 1.18 | -9% | 0.7 |

  The ratio is the same whether it is paired or not; pairing changes only the error. All three subsets fall below the prediction. The acceptance criterion (within 5%) is not tested at the required precision: the error of each ratio is 14 to 20%, the subsets are nested (the 15 frames are in every later subset) and share frames with the library stack, so the three points are not independent and their errors correlate. They do not show the 1/sqrt(n) rule holds, and they do not show it fails by a given amount. The point estimates agree in direction with a part of the library stack's noise that does not average away. A resampling of the frames (a restack for each draw) was not done. A single spread of 100 apertures has an error of 11.7%, so a 5% error on one spread needs about 540 independent apertures.

  Injection and bias, on synthetic stacks of 1500 by 1500 pixels with known noise (unit sigma per pixel) plus 9,000 Gaussian stars (FWHM 2.2 px, peaks 0.15 to 30 times the noise of one pixel), a smooth halo with knots and, in the confusion case, 60,000 stars with peaks of 0.03 to 0.3. The truth is the spread of the noise alone at 600 unselected positions; each row is the mean of 6 fields, with 100 apertures (each with an error of 11.7% of its own). The old placement is the first one (no mask). "Flagged" is the share of pixels the mask flagged and "excluded" the share within 13 px of a flagged pixel, where no aperture can go. The last column is the mask's noise scale at 1.5, 3 and 6 px divided by that of the noise alone, which is how far sources raise the effective threshold (the threshold is 3.5 times that scale).

  | Case (white noise) | Flagged | Excluded | Old / truth | New / truth | Mask scale / noise-alone scale |
  | --- | --- | --- | --- | --- | --- |
  | Faint stars | 6.9% | 75% | 1.33 | 1.05 (0.05) | 1.2, 1.5, 2.1 |
  | Faint stars and nebula | 6.9% | 75% | 1.33 | 1.04 (0.05) | 1.2, 1.5, 2.1 |
  | Faint stars, nebula and confusion | 6.9% | 74% | 1.28 | 1.02 (0.05) | 1.2, 1.5, 2.1 |
  | 20,000 stars | 8.4% | 90% | 1.71 | 1.15 (0.07) | 1.5, 2.3, 3.7 |
  | 40,000 stars | 8.8% | 96% | 2.94 | 1.35 (0.05); 51 to 77 apertures kept | 2.1, 4.0, 6.0 |
  | Faint stars and nebula, noise correlated over 0.8 px | 2.8% | 58% | 1.12 | 1.06 (0.06) | 1.1, 1.2, 1.3 |
  | 20,000 stars, noise correlated over 0.8 px | 4.3% | 80% | 1.29 | 1.04 (0.04) | 1.2, 1.4, 1.7 |
  | 40,000 stars, noise correlated over 0.8 px | 5.4% | 92% | 1.73 | 1.13 (0.06) | 1.4, 1.9, 2.4 |

  The masked regime (70 to 80% of the pixels excluded) is rows 1 to 3 and 7 (74 to 80% excluded): the new estimate stays within 5% of the truth there and the old one is 28 to 33% high. When the excluded share reaches 90% or more the estimate rises (1.15, then 1.35 with fewer than 100 apertures left). Where sources raise the mask's scale more, the mask misses them. A smooth texture (a correlated random field of 4 px scale over 80% of the frame, with 1% faint stars) with an amplitude of 0.1, 0.2, 0.4 and 0.8 times the pixel noise gives, for white noise, new / truth of 1.07, 1.27, 1.74 and 2.89 (old: 1.45, 1.65, 2.11, 3.44) with the mask's scale at 6 px raised 1.8, 2.3, 3.6 and 6.4 times and only 1 to 3% of the pixels flagged. So once sources raise the 6 px scale by more than about 2 times, the placement leaves most of the structure in the apertures. In a crowded field the effective threshold is 3.5 times the raised scale, for example 4 to 7 times the noise of the smoothed image for the faint-star rows. On M 57 the scale is 10 to 30 times that of the white-noise model (STK-38), far outside every injected case here, so these injection results do not show the estimate is unbiased on M 57. Bias on pure noise: with 600 apertures per field (error 1.5% over 10 fields), the new placement compared with the old on the same fields (paired ratio) was 0.999 (+-0.004) for white noise and 0.996 (+-0.006) for noise correlated over 0.8 px at a threshold of 3.5, so the rule pulls pure noise down by less than 1% (consistent with 0); at 3.0 it was 0.991 (+-0.007) and 0.979 (+-0.009), and at 2.5 it was 0.919 (+-0.013) for correlated noise (an earlier run, clearance 12 px). The rule keeps all 600 apertures on pure noise.

  What the rule does not remove: on the real stack the noise stays at 1.5 to 2.5 times the model with a shared part between the halves. Lowering the threshold to 3.0, 2.5 or 2.0 did not lower the library stack's noise by more than 11% in the first pass (9.3e-4 to 9.3e-4, 8.3e-4 and 8.5e-4) while the pure-noise bias reached -8% at 2.5. The separating tests of [STK-38](#stk-38) (sign of the flagged structure, skewness, growth with aperture radius, the flat) were run on these data and do not point to one cause.

  Sky positions of the set (2026-10-27, #134, code uncommitted on `134-group-weights-nikon` after e27261d0; design estimate for the fix, Measured for the fault). On the copy of the library, 9 of 11 stored sets had `wcs_source` "registration reference frame", and for them the stored reference-star positions were 11 to 50 arcsec from the nearest Gaia stars (NGC 7331 among them), against 0.1 to 0.9 arcsec for the two sets chosen by plate solve (M 13 and M 101). The header solution does not match the stack's pixel grid; the noise still worked because each later stack fits the stored stars to its own, but the depth zero point found no Gaia star within 3 arcsec, and a stack with another scale or reference frame failed the match (M 81's earlier-nights stack). Now a library stack that creates or replaces a set plate-solves itself first (`_plate_solve_stack_wcs`, once per set) and the set records `sky_positions_from_plate_solve`; if the solve fails the set is still created, marked not trusted, and the depth rows say the positions do not come from a plate solve; the next library stack replaces an untrusted set when its own solve works (new identity), and keeps it when not. The zero point also says "the stored reference-star positions do not land on Gaia stars" when fewer than 3 stars match and their median nearest separation is above 9 arcsec (three match radii; a design estimate). Unit tests only; no real stack has been re-measured with it. To repeat the check: read each set in `quality_apertures.json`, convert its `reference_stars_ra_dec_deg` to the nearest Gaia stars with `cached_gaia_lookup`, and compare the separations.

  Memory of the mask (3008 by 3008 and 6000 by 4000 pixel stacks, a float64 plane passed in, each case in a fresh process): the rise of the peak over the process size after the plane was made was 519 MB and 1,374 MB before the change (float64 arrays) and 346 MB and 917 MB after (32-bit working copies, arrays freed as they are used). The Euclidean distance transform is the likely remaining peak; it was not profiled. The test call is in the procedure; the scripts are in the session's scratch folder (`science/aperture/`).

  Use of the model's spread (2026-10-26, #134, code uncommitted on `134-group-weights-nikon` after 9ed5af01; design estimate). The 9% to 31% spread of the M 57 subsets below the prediction now has a named constant: half of it, 11% as noise (22% as variance), is `EXPECTED_NOISE_MODEL_RELATIVE_ERROR`, the model's own one-standard-error. It is added in quadrature to the aperture error (`total_variance_ratio_error`) in the loss account's "cause unknown" test and in the one-stack fixed-pattern noise's model test, so the two agree (WAY-D34 in `wayfinding.md`). One target, one night; the 11% is not tuned on other data.
  Stored from 2026-10-26 (#134 decisions D15, D20, D1; code uncommitted on `134-group-weights-nikon` after 817c7da4; unit tests only, no real library stack measured; design estimates STK-D30, STK-D32 and STK-D34). Three rows are added beside the noise: `stacking.measured_to_predicted_noise_ratio` (the measured noise over the predicted noise, both in the stack's units, with the prediction already scaled by the normalization scale), `stacking.empty_aperture_noise_size_exponent` (the same apertures measured at radii of 0.5, 1, 1.5 and 2 times the noise aperture's, the slope of log noise against log pixel count, with an error from 1000 resamples of the apertures; the prediction is not changed by it) and two depth rows. <!-- impl: astrometricslib.pipelines.stacking.post_processing.record_science.noise_ratio_measurements --> <!-- impl: astrometricslib.pipelines.stacking.post_processing.aperture_size_noise.measure_aperture_size_noise --> The point-source depth is the magnitude whose 5σ flux equals the noise in a circle one star width in radius, and the surface-brightness limit is the 3σ noise over a 10 arcsec by 10 arcsec box (the circle of equal area), both scaled from the nearest measured aperture area with the measured exponent (0.5 when none, marked assumed). The zero point is the median of Gaia G + 2.5 log10(flux) over the target's stored reference stars matched to Gaia DR3 within 3 arcsec, left out when a companion within 3 mag lies in the large measuring aperture, with at least 3 stars. <!-- impl: astrometricslib.pipelines.stacking.post_processing.depth_limits.measure_depth_limits --> <!-- impl: astrometricslib.pipelines.stacking.post_processing.depth_limits.gaia_zero_point --> Stated biases, not corrected: the aperture holds about 94% of a star's light (the point-source depth reads about 0.07 mag shallow); a contaminating companion adds up to 0.03 mag to the zero point; the band is Gaia G, not the stack's filter, with no color term. The depth has not been checked against an independent depth such as injected-star recovery; sample size, uncertainty and held-out status are not recorded. The reference-star match now searches a rotation as well as a shift, applies a negligible fit as none, and a stack that may not choose apertures uses the set its library stack recorded (`record_library_set_key`); the earlier M 81 and M 13 observations are in the settings above and in [STK-42](#stk-42). <!-- impl: astrometricslib.pipelines.stacking.post_processing.aperture_storage.record_library_set_key --> The frame metrics for the sky rate, the sky noise and the read noise were raised to versions 3, 3 and 2, and a frame is measured again when its stored sky rate says the camera profile had no entry that the profile now has, because a rerun on the copy had left M 57 without a predicted noise (`frames_whose_camera_profile_gap_closed`). <!-- impl: astrometricslib.pipelines.stacking.frame_measurement_run.frames_whose_camera_profile_gap_closed -->
- **Verdict:** Not judged.
- **Limits:** One target, one night, one camera. The faint-source mask removes sources found in the stack itself, so it cannot remove structure below its threshold, and it is tuned (3.5σ) on one stack and on synthetic fields only; the injection test used Gaussian stars and a smooth nebula. A very crowded or very nebulous field may leave fewer than 20 clean apertures, and then the noise is not measured (never the first placement); the reason gives the share of the image the mask flagged and the share its clearance excludes. The 500 px search radius comes from this one night. The subsets share frames with the full stack, so their agreement with 1/sqrt(n) is not an independent test of the noise estimate. A translation is applied; a rotation is only estimated, and a stack rotated by more than 0.1 degree is refused (a design estimate, never met on real data). The flux scale and the large reference aperture have been run on this one target only. Definition versions (2026-10-23): `stacking.empty_aperture_noise_stack_unit`, `stacking.noise_reference_flux_stack_unit`, `stacking.empty_aperture_noise_normalized`, `stacking.noise_without_night` and `stacking.noise_difference_without_night` are at definition version 3: the uncertainty is 1.1664 × spread / √n, apertures are at least 24 px apart, the reference flux is measured in a large aperture and scaled by each star's ratio to the first stack, the apertures are placed away from faint sources, and every set of apertures has an identity that the stored rows name. Rows of versions 1 and 2 (scratch copies only) are not comparable. Rows of different sets are never compared: a set is replaced when a library stack has at least twice the effective frame count of the stack that chose it, and a subset stack never chooses or replaces a set (it reports that the apertures are missing or predate version 3). The sample for the mask's noise scale is the pixels that hold data; on a crowded or nebulous field the scale is raised by the sources themselves and the mask then misses them (see the masked-regime rows). The mask's noise scale at each smoothing and its flagged share are kept with each set. Readers can leave subset stacks out with `quality.records.query(library_only=True)` or pick one with `variant=`. **Where the noise step takes its sky coordinates (#134, design estimate; code uncommitted on `134-group-weights-nikon` after dacb635a, 2026-10-26).** The step uses the stack header, then the registration reference frame, then a member frame (STK-D28). When none gives a solution, or a frame's solution fails the check against the stored reference stars, it plate-solves the stack itself in memory with the astrometry pipeline (`PLATE_SOLVE_WCS_SOURCE`, "plate solve of the stack") and does not write the stack header. A failed solve keeps the not-measured result with both reasons, and can take up to about 10 minutes. Copy evidence, one run each, in-sample, no uncertainty recorded: M 13 and M 101 restacked with "no WCS for this stack" before the fallback. After it, M 13's stack solved (18 stars, 0.767 arcsec rms) and so did its earlier-nights subset (23 stars, 0.941 arcsec), whose frames carry a capture-program solution. M 101 has not been rerun. To repeat: restack a target whose frames carry no solution with `astro.processing.stacking.run(target, force=True)` and read the stack's noise rows and their reason.
- **To tune for your setup:** If the check of the reference stars fails on your stacks, raise `SEED_SEARCH_RADIUS_PX` to the largest disagreement between your frame headers and the stars. More apertures make the noise estimate steadier.
- **Regenerate with:** The call in the procedure.
- **Guarded by tests:** `astrometricslib/pipelines/stacking/test/test_stack_noise.py` recovers a known white noise within its stated uncertainty on a synthetic stack, keeps apertures away from a source far below the star finder's limit, checks that the mask leaves pure noise unbiased, recovers the noise under faint stars and a nebula within 10% where the old placement is 15% or more high, refuses to fall back to the old placement when no clean apertures remain and stores the masked share in the not-measured row, keeps the mask's noise scale from being pulled down by an empty border, and covers the set identity, the replacement of a set by a stack with twice the depth, the refusal of a subset stack to choose or to read a version-2 file, and the refusal to pair sums of different sets (`test_subset_noise_run.py` and `test_stacking_record_quality.py` cover the subset and the stored rows). The real-data run has no test.
- **Raw record:** None kept; the rows were stored in the quality store of the run.

### STK-37

**Subset stacks: each night's contribution**

- **Claim:** The normalized noise of the library stack without one night, compared with the noise of the full stack, shows whether that night helped, and each night's share of the summed frame weights says how much it should have helped.
- **Settings it supports:**
  - code constant `MINIMUM_SUBSET_FRAMES` = 4 in `pipelines/stacking/subset_stack.py`. Relation: sanity check only; it is a warning threshold and blocks nothing. It is the smallest sigma-clipping sample where one frame can be rejected and the rest still give a spread. <!-- impl: astrometricslib.pipelines.stacking.subset_stack.MINIMUM_SUBSET_FRAMES -->
  - code constants `DEFAULT_GROWTH_STEPS` = 4 and `SINGLE_NIGHT_FRACTIONS` = (0.25, 0.5, 0.75) in `pipelines/stacking/subset_noise_run.py`. Relation: sanity check only; it is a warning threshold and blocks nothing. Neither value has been tested. <!-- impl: astrometricslib.pipelines.stacking.subset_noise_run.DEFAULT_GROWTH_STEPS --> <!-- impl: astrometricslib.pipelines.stacking.subset_noise_run.SINGLE_NIGHT_FRACTIONS -->
- **Status:** Design estimate. The growth series of one night is measured in [STK-36](#stk-36); leaving a night out has been run on synthetic frames only, and no real target with several nights has been run. The comparison with the library stack uses the paired error (apertures resampled together), the night's share is stored as assumed when the library stack's member list is, and each leave-out stack stores the ratio its own effective frame count predicts (`stacking.subset_expected_noise_ratio`). None of these has been run on real frames of several nights.
- **Data you need:** A target with frames from at least two observing nights, stacked once, with its aperture file beside the stacks.
- **Procedure:**
  1. Call `quality.stacks.record_night_contributions` for the target.
  2. Read `stacking.noise_without_night` and `stacking.night_weight_fraction` for each night.

  ```python
  from astrometricslib import Astrometrics

  astro = Astrometrics()
  astro.quality.stacks.record_night_contributions(astro.targets.get("M 13"))
  for name in ("stacking.noise_without_night", "stacking.night_weight_fraction"):
      for row in astro.quality.records.query(metric=name, target=astro.targets.get("M 13")):
          print(name, row.subject.subject_id, row.value)
  ```

  `QualityStacks.record_night_contributions` <!-- impl: astrometricslib.pipelines.stacking.noise_records.record_night_contributions --> runs `run_night_contributions`. <!-- impl: astrometricslib.pipelines.stacking.subset_noise_run.run_night_contributions -->
- **Acceptance criterion:** Not recorded (set after the first real result).
- **What to look at:** The noise without the night against the noise of the full stack (a higher noise without the night means the night helped), and the night's weight share.
- **Our result:** Synthetic test only (`test_subset_noise_run.py`: a stacker with noise 6/sqrt(n); the two-night subset has 0.71 times the one-night subset's noise, within 30%). Not yet run on a real target.
- **Verdict:** Not judged.
- **Limits:** Siril's own frame filters can drop frames from a subset without naming them. The effective frame counts of such subsets are then stored as assumed. The cost of one leave-out run (about one to three library stacks) is an estimate.
- **To tune for your setup:** Raise `MINIMUM_SUBSET_FRAMES` if small subsets reject too few frames.
- **Regenerate with:** The call in the procedure.
- **Guarded by tests:** `astrometricslib/pipelines/stacking/test/test_subset_noise_run.py`.
- **Raw record:** None kept.

### STK-38

**The noise a stack's frames predict in an empty aperture**

- **Claim:** The noise in an empty aperture that the sky's light and the camera's read noise give, worked out from each frame's sky, read noise, gain and weight, is the part of the measured noise that averaging frames removes. A measured noise above it is expected, because some things repeat in every frame and so do not average away: faint stars and nebulosity, fixed patterns, and the noise of the master calibration frames.
- **Settings it supports:**
  - code constant `STACK_UNITS_PER_ADU` = 1/65535 in `pipelines/stacking/post_processing/expected_noise.py`, which is `1 / FULL_SCALE_COUNTS` of the exposure-group combine, so the two cannot drift. Relation: derived from this entry. Siril divides every integer frame by 65535, a 14-bit raw frame included (stored without scaling up), and a frame stored as floating-point numbers would break the scale; nothing checks for one. The frames' own sky and the stack's median agree to 0.1% on the stack below. <!-- impl: astrometricslib.pipelines.stacking.post_processing.expected_noise.STACK_UNITS_PER_ADU -->
  - the aperture multiplier `effective_aperture_area_px` (about 59 px: about 46 for the squared overlaps of the circle and about 13 for the median of the sky ring, which assumes Gaussian noise in the ring). Relation: sanity check only; it is a warning threshold and blocks nothing. It is arithmetic on the aperture shape, and one simulation recovers a known noise within 2%. <!-- impl: astrometricslib.pipelines.stacking.post_processing.expected_noise.effective_aperture_area_px -->
- **Status:** Partly measured. A simulated stack of known gain, read noise, sky and weights is recovered to within 2%. On the real M 57 stack the model reproduces the stack's sky level. The difference of two half stacks, which cancels what the halves share, is 1.2 times the prediction (about 12% error), and the difference of two neighboring single frames is 1.1 times it. With the first aperture placement the measured noise of a stack was 2.6 to 3.9 times the prediction. Placing the apertures away from faint sources ([STK-36](#stk-36)) lowered it to 1.5 to 2.5 times (library stack 3.9 to 2.5), so sources the mask can find were a large part of that structure, but not all of it: the halves' sums still correlate at 0.76, and the difference of the halves is 1.32 times the prediction. Four separating tests (below) do not point to one cause. The difference of the halves is now a stored measurement with its own entry ([STK-42](#stk-42)): the library stack's random noise it implies is 1.32 times the prediction and the empty-aperture noise is 1.88 times that.
- **Data you need:** A target with a stack of at least 20 light frames of one setting, the frame measurement job run on those frames (it stores the sky of each frame), and the camera profile entry for the setting (gain and read noise).
- **Procedure:**
  1. Run the frame measurement job, then stack the target. The stacking stage stores the expected noise next to the measured noise, and the sky level the frames predict next to the stack's own median.
  2. Read both for the stack and for the subsets of the growth job.
  3. Divide the measured noise by the expected noise, and look at how the ratio changes with the frame count.

  ```python
  from astrometricslib import Astrometrics

  astro = Astrometrics()
  astro.quality.frames.record(astro.targets.get("M 57", required=True))
  astro.processing.stacking.run(astro.targets.get("M 57"), force=True)
  astro.quality.stacks.record_noise_growth(astro.targets.get("M 57"), include=["odd_even_difference"])
  for name in (
      "stacking.empty_aperture_noise_stack_unit",
      "stacking.expected_sky_noise_stack_unit",
      "stacking.expected_read_noise_stack_unit",
      "stacking.expected_empty_aperture_noise_stack_unit",
      "stacking.expected_sky_level_stack_unit",
      "stacking.stack_sky_level_stack_unit",
  ):
      for row in astro.quality.records.query(metric=name, target=astro.targets.get("M 57")):
          print(name, row.subject.subject_id, row.value, row.status)
  ```

  `expected_stack_noise` <!-- impl: astrometricslib.pipelines.stacking.post_processing.expected_noise.expected_stack_noise --> combines the frames; `compute_expected_noise` <!-- impl: astrometricslib.pipelines.stacking.post_processing.record_science.compute_expected_noise --> reads each frame's stored sky and the camera profile.

  To repeat the two tests of the gap, use the scripts of the run (scratch copies only): `make_halves.py` stacks the odd and even frames with the library stack's registration reference frame in both halves, without trimming, using `run_stack` <!-- impl: astrometricslib.pipelines.stacking.stack_runner.run_stack -->, and `analyse_halves.py` puts the target's stored apertures on the halves and on their difference with `stack_noise._sums_at` and compares them with `compute_expected_noise` of each half. `single_frame_noise.py` applies `signed_aperture_sum` <!-- impl: astrometricslib.pipelines.stacking.post_processing.stack_image.signed_aperture_sum --> to raw frames at the stored aperture positions, moved by Siril's registration shift of the frame.
- **Acceptance criterion:** Not recorded (set after the causes of the gap are separated).
- **What to look at:** The sky part and the read part of the expected noise (the read part is about a fifth of the sky part here), and the ratio of the measured noise to the expected total. A ratio near 1 means the model explains the stack. A ratio far above 1 that stays when frames are added means structure that repeats from frame to frame. The row for a stack made with a measured gain and sky is a model prediction from measured inputs, not a measurement of the stack.
- **Our result:** M 57, night of 2026-10-03, ZWO ASI 533MM Pro (gain 0.783 e-/ADU, read noise 3.8 e-, both measured), 60 s frames, 61 frames in the library stack. Run on 2026-10-23 on scratch copies; the light frames were not changed. Noise values are in the stack's units (one ADU is 1/65535). The tables below were measured with the first aperture placement (away from bright stars only), which left faint stars in the apertures; the update after them gives the ratios with the current placement.

  | Stack | Frames | Effective frames | Measured noise | Expected sky part | Expected read part | Expected total | Measured / expected |
  | --- | --- | --- | --- | --- | --- | --- | --- |
  | Subset | 15 | 8.4 | 2.44e-3 (2.8e-4) | 9.26e-4 | 1.97e-4 | 9.47e-4 | 2.6 |
  | Subset | 30 | 18.6 | 1.78e-3 (2.1e-4) | 6.22e-4 | 1.32e-4 | 6.36e-4 | 2.8 |
  | Subset | 45 | 29.3 | 1.85e-3 (2.2e-4) | 4.96e-4 | 1.05e-4 | 5.07e-4 | 3.6 |
  | Library stack | 61 | 40.8 | 1.66e-3 (1.9e-4) | 4.21e-4 | 8.9e-5 | 4.30e-4 | 3.9 |

  The unit check: the weighted mean of the frames' sky above the bias is 411.8 ADU; the median of the stack is 0.006278, which is 411.4 ADU at 1/65535. Every stack now stores both skies, so the check repeats on the subsets: the sky the frames predict against the stack's median is 0.006239 against 0.006253 (15 frames), 0.006273 against 0.006279 (30) and 0.006289 against 0.006277 (45), within 0.2%, and 0.006284 against 0.006278 for the library stack. The expected noise falls as one over the square root of the effective frame count (a factor 2.2 from 15 to 61 frames).

  The table cannot be read as a growth curve. The raw measured noises are not on one flux scale: the subsets' reference stars have zero points of 0.81, 0.90 and 1.02 against the library stack ([STK-36](#stk-36)). STK-36 divides by the reference flux, and that normalized noise follows one over the square root of the frame count to within 5% (one point 15% high, within one combined sigma). Divided by the zero points, the raw noises are 3.0e-3, 2.0e-3, 1.8e-3 and 1.7e-3, which fall by a factor 1.8 from 15 to 61 frames, against 2.0 for the frame count and 2.2 for the effective frame count. That is no clear floor. The subsets are also nested (the 15 frames are in every later subset), so the four points are not independent, and a fit of a floor and a scale to them (an earlier version found 1.4e-3 and 2.1) is an indication of nothing. The raw subset ratios above carry up to 20% from the flux scale.

  A fixed pattern from the calibration frames cannot make a floor of that size. A floor of 91 ADU in an aperture sum, if it came from independent pixels, needs about 12 ADU per pixel (3% of the 411 ADU sky). The master flat adds 0.5 ADU per pixel (0.119% of the sky, [STK-39](#stk-39)), and the master bias or dark of N frames adds about 4.8 / sqrt(N) ADU per pixel (the read noise of one frame in ADU). Faint stars and nebulosity in the apertures are the likelier cause of any floor. The M 57 night was dithered every 10 exposures by about 1.7 px or more and otherwise drifted about 13 px an hour ([STK-44](#stk-44)); this argument rests on the size of the pattern and not on the pointing being fixed, so it still holds. The dither and drift would, if anything, smear a calibration pattern a little.

  The half-stack difference. The 61 frames, in time order, went alternately to two halves, and the frame the library stack was registered to (`M_57_Light_Luminance_050.fits`) went into both, so both halves were registered to the same frame and their pixels line up without resampling (no trim; a phase correlation of the two stacks finds a shift of 0.00 px in both axes at 1/100 px resolution). The halves share that one frame. It is the sharpest frame, so it has the largest star-width weight in both halves, and its common part takes 22% from the sum of the two expected variances; the model removes it (if it did not, the measured difference would be 1.06 times the prediction). Half A had the 31 frames of even place and the shared frame (32 stacked) and half B the 30 of odd place, which include it (30 stacked); each was weighted by Siril's star-width weights, rebuilt for the model. The target's 100 stored apertures were put on the halves as a normal stack is measured, and on the difference A minus B.

  | | Measured noise (error 12%) | Expected | Measured / expected |
  | --- | --- | --- | --- |
  | Half A | 2.31e-3 | 6.38e-4 | 3.6 |
  | Half B | 1.78e-3 | 6.36e-4 | 2.8 |
  | Difference A - B | 9.53e-4 | 7.98e-4 (root sum of squares, less the shared frame) | 1.19 |

  The sums of the two halves over the same apertures are strongly alike: the rank correlation is 0.88, and over the 82 apertures within 5 robust sigma of the median the correlation is 0.90, with a shared part of 146 ADU against 155 and 151 ADU in the halves. The distribution of the halves' sums has a long upper tail (skewness 8; 18 of the 100 apertures lie more than 5 robust sigma from the median in at least one half; the largest sum is 26,000 ADU, a star too faint to be left out when the apertures were chosen), which a symmetric pattern from a flat or a dark would not give and faint stars or nebulosity would. The difference has a tail too (skewness 3.9), so some of that structure changes between the halves (seeing, the dither). With only 100 apertures the measured ratio is 1.19 plus or minus 0.14.

  The single-frame test. Five raw frames spread through the night (time order 0, 15, 30, 45 and 60) were measured in the same apertures, moved by Siril's registration shift of each frame. Raw, dark-subtracted (the median of the library's 30 darks of 60 s) and dark-subtracted and flat-fielded (the mean of the library's 30 L flats less the median of 20 bias frames): the first leaves in everything (bias level, dark current, hot pixels, the flat pattern), the second leaves in the flat pattern and the third leaves in what dividing by this master flat does not remove. The noise of the pixels themselves, from differences of neighbors, is 1.08 times the model's (25.2 against 23.3 ADU on a typical frame). The empty-aperture noise of a single frame is 1.2 to 1.9 times the model (median 1.7 over all 61 frames dark-subtracted, 16th to 84th percentile 1.4 to 1.9), and the three versions agree within 20%. The same measurement on the difference of two neighboring frames that lie within 0.1 px of each other (four pairs, each root-two larger by the model) gives 1.38, 1.14, 1.07 and 0.79 times the model, median 1.11. A single frame's gap to the model is therefore the same structure that the halves share, not noise of the individual frame. The number of pairs is small and each has an error of 12%.
  Update with the faint-source placement ([STK-36](#stk-36), 2026-10-23, branch `94-noise-aperture-fix`, re-run after the board's fixes). The apertures were placed again on the library stack with the faint-source mask and applied to the same stacks. The measured noise over the expected total is now 1.5 (15 frames), 1.8 (30), 2.2 (45) and 2.5 (61 frames), against 2.7, 2.9, 3.8 and 3.8 with the first placement; the halves are 2.1 (A) and 1.8 (B), against 3.6 and 2.9. The halves' correlation fell from 0.9996 to 0.76. The difference of the halves was 1.03e-3 (first placement) and 1.05e-3 (current), 1.29 and 1.32 times the model with a 12% error, against 1.19 in the run above, which used a slightly different shift for the stored apertures. So the sources the mask can find explained part of the gap in the stack noise, the difference still sits about 1.3 times above the model, and about 2 times of the stack noise is shared structure the mask did not find. The ratio rises with the frame count (1.5 to 2.5), which fits a part of the noise that does not average away, but with nested subsets and a 12% error on each point this is a hint, not a fit.

  Separating tests on the stored data (2026-10-23; the M 57 library stack and the two half stacks, with the 100 apertures chosen in [STK-36](#stk-36); the call is `science/aperture/real_v3.py` in the session's scratch folder, which uses the stacking functions named in STK-36). They ask what the structure left in the apertures is. They were not run on a second target.

  - Sign of the flagged structure. A faint star is one-signed (positive) and random noise is symmetric; a flat-field residual or a sky mottling has both signs. Run on the negated stack, the mask flags 16.2% of the pixels, against 9.1% for the stack itself. The negated side is larger because the 12 px background subtraction leaves negative rings around bright stars and the nebula. Away from the 400 brightest stars (more than 36 px from any of them, 84% of the image) the two signs flag 8.0% and 6.7%, a ratio of 1.2 to 1. White noise of the same size flags 0.06% on each side. The mask's noise scale is 9.8, 18.5 and 30 times the scale a white-noise model gives at 1.5, 3 and 6 px (the model's per-pixel noise from the expected aperture noise), so the effective threshold on this stack is 34, 65 and 105 times the smoothed white-noise sigma. For the difference of the halves, which holds no shared sky structure, the scale is 1.5, 1.5 and 1.3 times the model and the two signs flag 2.2% and 1.8%. So the structure near the mask's scale has both signs in about equal share, which a population of faint stars alone does not give; it fits structure of several pixels with both signs, such as a flat or background residual, extended nebulosity or correlated noise. The test does not separate those. It does show that the mask finds sources far above the noise, not those near it, because sky structure sets its scale.
  - Skewness of the sums. The library stack's 100 sums have a skewness of 1.75, half A's 1.34 and half B's 1.57, against 0.41 for A minus B (the error of a skewness from 100 normal values is 0.24). With the first placement it was 8. A positive tail shared by both halves remains, which is what sources or nebulosity would give and a symmetric pattern would not, but its size is now modest and the sums are only 100.
  - Spread against aperture radius (2 to 6 px, same positions and ring). For white noise the spread grows as the square root of the effective area, a factor 1.00, 1.61, 2.29, 3.06, 3.93 from radius 2 to 6 px (a log-log slope of 1.24). The measured spread of the library stack grows 1.00, 1.80, 2.96, 4.05, 4.85 (slope 1.47), that of half A 1.00, 2.09, 3.22, 4.42, 6.07 (slope 1.62) and that of A minus B 1.00, 2.15, 3.21, 4.47, 5.98 (slope 1.60). The difference, which cancels shared sky, grows as steeply as the stack, and the ratio of the difference's spread to the library stack's is 0.91, 1.08, 0.99, 1.00 and 1.12 across the radii. So the pixel noise is correlated over a few pixels (the aperture sums add up faster than for independent pixels), which raises the sums above the white-noise model without any shared structure. This test does not separate structure from correlated noise. Faint stars (2 px wide) would add a part that stops growing beyond about 3 px; none is seen between 4 and 6 px.
  - The flat. The master flat's random noise adds 5.1e-5 to an aperture sum ([STK-39](#stk-39)): 4.8% of the measured noise (1.07e-3) and 12% of the expected (4.3e-4). The excess variance of the stack over the model is 9.6e-7, and the flat's variance (2.6e-9) is 0.27% of it. The flat's random noise is therefore not the cause. A systematic mismatch of the flat (dust, illumination) is not part of that budget and was not tested.
  - What the numbers support: the master flat's random noise is excluded (0.3% of the excess variance); correlated pixel noise accounts for at most a factor of about 1.3 over the white-noise model (A minus B is 1.32 times it, and it may hold other changes between the halves too) and is not enough for the stack, which is 2.5 times; the structure left is two-signed at the mask's scale and a modest positive tail remains in the sums. A single cause is not identified, and no test here separates a flat or background residual from extended nebulosity.
  - The difference as a stored measurement (2026-10-23, [STK-42](#stk-42)). The odd–even difference job measures the noise of the difference in the same apertures, with the shared frame's effect on the variance included (variance factor 0.0845 instead of 0.108). The random noise it implies for the library stack is 5.68e-4, 1.32 times the 4.30e-4 expected, and the library stack's empty-aperture noise is 1.88 times that. Letting each frame have its own modeled noise (the variance ratio R of STK-42, 3.442 against 3.445 for equal frames) gives the same 5.68e-4, so the frames' unequal sky does not explain the excess. An injection test with known noise on shared structure recovers the noise within 12% on average where the plain noise reads up to 8.5 times too high. So the part of the stack's noise that more frames remove sits 1.32 times above the white-noise model, and about half of the measured empty-aperture noise is shared structure.

  - Siril's normalization scale (2026-10-26, issue #134; library copy, code of branch `134-group-weights-nikon` after commit cbd4229e, in-sample). Siril's `-norm=addscale` multiplies each registered frame by an unsaved scale that matches its pixel spread to the reference frame's; resampling lowers a frame's spread, so the scale is above 1 for every frame but the reference. The library now measures the stack's scale as the median, over 10 unsaturated reference stars, of their flux in the stack over their flux in the registration reference frame, divided by the ratio with no scaling, and multiplies the expected noise by it (`stacking.normalization_scale`). <!-- impl: astrometricslib.pipelines.stacking.post_processing.normalization_scale.measure_normalization_scale --> On the 60 s stacks the scale was 1.193 ± 0.006 (M 27, 33 frames), 1.385 ± 0.007 (M 57, 61 frames) and 1.339 ± 0.005 (M 81, 30 frames). The odd–even difference job's random part over the unscaled frame prediction gave 1.14 ± 0.13, 1.37 ± 0.16 and 1.34 ± 0.16 (error from the aperture error 1.17 / sqrt(100) per value): agreement within 0.4, 0.1 and 0.0 combined errors. The scaled prediction over the odd–even difference random part is 1.01, 1.05 and 1.02. The scale's error is star scatter only; frames dimmed by cloud or haze bias it low. A group stack is corrected with its reference group's scale, checked on synthetic stacks only and on the M 27 stack below. Each frame's own scale is not recorded, so `stacking.frame_weight` stays the star-width share; that biases noise ratios by under about 3% (design estimate). This check compares whole-stack scales. It does not test each frame's contribution, which failed in [STK-60](#stk-60).

  - Folded exposure groups (2026-10-26, issue #134; library copy `134-validation`, code of branch `134-group-weights-nikon` after commit 30f53f77, uncommitted; one run each, in-sample; uncertainties of the unit-noise numbers not recomputed). A group that holds frames folded in from a short length is stacked like any group, but Siril matches each of its frames to the group's registration reference frame, so frame `i` of length `t_i` is multiplied by about `k_i = t_ref / t_i` and its noise grows by `k_i`. The expected noise multiplies that frame's variance term by `k_i` squared; `k_i` is 1 for every frame of an unfolded group, so older results do not change. The `k_i` from exposure ratios are a design estimate: Siril fits the scale from the frame's stars, which also absorbs the frame's transparency, and the fitted scale was not read back. The reference frame is the group's one zero-shift kept frame, read from Siril's registration lines (`group_registration_reference`), not assumed to have the group's main length. Its exposure is stored as `stacking.group_reference_exposure_s` (version 1, unit s) on the group's own subject; a stack of one group stores it on the stack file, as the reference frame's exposure when the frames differ in length, else the common length. <!-- impl: astrometricslib.pipelines.stacking.post_processing.stack_membership.group_references --> The normalization scale (above) now decides whether the reference frame belongs to the reference group by the frame's path, and divides its expected ratio by the group's exposure `t_g`, which the combine divides by, not by the reference frame's exposure (the group's mean exposure, 127.8 s for 22 frames of 120 s and one of 300 s, differs from any frame's). M 27 (82 imaging frames in groups of 30 s x 26, 60 s x 33 and 120 s x 23 with one 300 s frame; 20 of the 120 s group stacked): 79 of 79 frame weights measured, group reference exposures 30, 60 and 120 s, normalization scale 1.117 ± 0.004 (star scatter only), predicted empty-aperture noise 0.477e-3 stack units after that scale, measured 1.972e-3, effective frame count 27.9. The restack before D10 stored no weights, no prediction and no scale. The measured noise is 4.1 times the prediction, as for a stack with fixed-pattern noise (the part of the noise that more frames do not remove, [WAY-D70](wayfinding.md#design-estimates)); this run does not separate the fixed-pattern noise from an error in `k_i`. M 42 (21 x 30 s and one 300 s; Siril stacked 21) had weights 21 of 21, predicted 0.723e-3 against measured 1.017e-3, scale 1.334 ± 0.010. M 81 (60 s x 30 with one 30 s folded in; 300 s x 12 with two 600 s folded in) had weights 42 of 42; Siril did not stack the three folded frames, and the prediction is not measured because four 300 s frames have no stored sky measurement on the copy. So the folded path ran on M 27 only. Open: compare the M 27 floor across stacks in normalized noise (noise over the stars' flux) before trusting the fixed-pattern noise from the three-group stack; the 60 s single stack earlier gave 3.097e-3 measured against 1.048e-3 scaled predicted, a different stack and scale, so the stack-unit numbers are not comparable. To repeat: run `astro.processing.stacking.run(astro.targets.get("M 27"), force=True)` on a copy and read `stacking.group_reference_exposure_s`, `stacking.frame_weight`, `stacking.normalization_scale` and `stacking.expected_empty_aperture_noise_stack_unit` with `astro.quality.records.query`.
- **Verdict:** Not judged.
- **Limits:** One target, one night, one camera, one Galactic field. The model leaves out Siril's normalization of each frame, debayering of color stacks, the noise of the master dark, bias and flat, fixed patterns, the data that pixel rejection removes and faint stars in the apertures. It treats the pixels of an aperture as independent and assumes the stack is the weighted mean with the reported weights. A stack combined from several exposure groups gets the group formula (2026-10-25, issue #134: each frame counts W_g w_i / (sum W x G_g) in counts per second, the noise is scaled by the mean exposure per frame, the predicted sky is the heaviest group's sky per second times that mean). It is computed, not yet validated against a held-out stack: status unchanged. A group with folded frames is predicted with the design-estimate `k_i` above. The half-stack and leave-one-night-out subset jobs predict with `k_i = 1`, so their predictions for mixed-length subsets are slightly off. A stack with a group clipped at zero gets none, and a clipped single-group stack too, on purpose. A spectral stack gets none, and a stack whose member list is uncertain gets an assumed one. A stack whose weights Siril does not report (noise or star-count weighting) has none. The expected rows are assumed when the gain in the camera profile or the sky is not measured. No uncertainty is reported, because the errors of the gain and the sky are not propagated. The unit scale is checked by the stored pair of sky levels on every stack, but was compared on this one stack only. **Rows of a subset stack (#134 decision D11, design estimate; code uncommitted on `134-group-weights-nikon` after dacb635a, 2026-10-26).** `stack_subset(pipelines, target, frames, label=EARLIER_NIGHTS_VARIANT, record_forecast_rows=True)` (an internal function that `scripts/run_all_target_processing.py` calls) stores what a library stack stores for the forecast check: one frame weight per frame on the subject `<frame id>#<label>` (so it never hides the library stack's weight of that frame), the exposure-group rows under `_subsets/<label>/groups/`, the predicted noise (with each frame's folding scale `k_i` and the normalization scale), the aperture-set row in the library stack's apertures, and a calibration record. Copy evidence on M 13 (two nights), one run, in-sample, no uncertainty recorded: the earlier-nights subset has 4 frames (effective 2.13), normalized noise 0.778e-3, measured over predicted 0.98 and normalization scale 1.234; the library stack has 44 frames (effective 35.9), normalized noise 0.206e-3, measured over predicted 1.40 and scale 1.472. The difference between the two scales is not explained. To repeat: `astro.processing.stack_subset(target, frames, label="earlier-nights", record_forecast_rows=True)` with the frames of all nights but the last, then read the rows with `astro.quality.records.query(variant="earlier-nights")`.
- **To tune for your setup:** Run the frame measurement job first. Add your camera's gain and read noise at your setting with `CalibrationCatalog.measure_sensor_noise`. To see how much of your stack's noise is shared structure, stack two disjoint halves of your frames on one registration reference and compare their difference with the prediction.
- **Regenerate with:** The call in the procedure.
- **Guarded by tests:** `astrometricslib/pipelines/stacking/test/post_processing/test_expected_noise.py` recovers a known noise from a simulated stack within 8% (it came out 2% low) and checks every missing-input path; `test_group_frame_weights.py` and `test_normalization_scale.py` cover folded groups (reference named by path, `k_i`, refusals); `test_record_science.py` checks the join with the stored sky rows and the camera profile with a fake store, the group, clipped, spectral and uncertain-member cases (the group formula against an independent sum, and its reduction to the single-group result) and the failure paths.
- **Raw record:** None kept; the rows were stored in the quality store of the run. The scripts and their output are in the session's scratch folder (`science/half_stack/` and `science/single_frame/`).

### STK-39

**The noise the master flat adds to a stack**

- **Claim:** The master flat's noise, blurred by the width the stage applies, adds a fixed pattern to an aperture sum that this module can work out from the flat's frame count, its noise before the blur, the blur width and the stack's sky level, in the same units as the stack's measured noise.
- **Settings it supports:** None. The figures are derived and the blur width limits are the design estimates STK-D06.
- **Status:** Partly measured. The blur factor matches the Gaussian formula and a simulated field. The aperture figure matches a simulation to within 11% (the sky ring, which the figure leaves out). On the real stack the figure is small, but the master flat itself was not measured; its noise is derived from the flat assessment.
- **Data you need:** A stack calibrated with flats, with its flat assessment stored (the frame count, the noise and the blur width), and the stack file for its sky level.
- **Procedure:**
  1. Stack the target (the stage stores the flat's noise next to the stack's noise).
  2. Read the flat's noise in the aperture, and the stack's noise.

  ```python
  from astrometricslib import Astrometrics

  astro = Astrometrics()
  for name in (
      "stacking.flat_frame_count",
      "stacking.flat_noise_fraction",
      "stacking.flat_smoothing_sigma_px",
      "stacking.flat_noise_after_smoothing_fraction",
      "stacking.stack_sky_level_stack_unit",
      "stacking.flat_noise_in_aperture_stack_unit",
      "stacking.empty_aperture_noise_stack_unit",
  ):
      for row in astro.quality.records.query(metric=name, target=astro.targets.get("M 57"), library_only=True):
          print(name, row.value)
  ```

  `flat_noise_contribution` <!-- impl: astrometricslib.pipelines.stacking.post_processing.flat_noise_contribution.flat_noise_contribution --> turns the stored facts into the two noise values. `assess_flats` <!-- impl: astrometricslib.pipelines.stacking.pre_processing.flat_calibration.assess_flats --> gives the facts.
- **Acceptance criterion:** Not recorded.
- **What to look at:** The flat's noise in the aperture next to the stack's measured noise and next to the expected noise ([STK-38](#stk-38)). A flat whose figure is a large share of the stack's noise is limiting the stack, and more flat frames or a wider blur would help.
- **Our result:** M 57 library stack, 2026-10-23: 30 flat frames, noise of the average 0.119% of the flat's level before any blur (below the 0.5% limit, so no blur: the figure after the blur is the same, 0.119%), stack sky level 0.006278 (411 ADU). The flat adds 5.1e-5 to an aperture sum. The stack's measured noise is 1.66e-3 and the expected noise 4.3e-4. So the flat is 3.1% of the measured noise and 12% of the expected noise, and adds about 0.1% to the measured variance. In simulation, the blur factor for a blur width of 2 px is 0.141, which equals 1 / (2 × width × sqrt(pi)) to 0.003%; the aperture figure for a flat noise of 2% on a sky of 0.006 is 8.1e-4 against 9.1e-4 simulated without a blur and 6.5e-4 against 6.9e-4 simulated with a 1.5 px blur.
  The master dark's noise (#134, 2026-10-26; code uncommitted on `134-group-weights-nikon` after 817c7da4; design estimate, unit tests only, no real stack measured): `stacking.expected_master_dark_noise_stack_unit` is the read noise of one dark frame at the stack's gain, divided by the square root of the number of dark frames, summed over the aperture's pixels as for independent pixels and scaled to the stack's units. It enters every light alike, so it is fixed-pattern noise the library can predict. The dark current's shot noise is not included (the camera profile holds no dark-current rate), so the value is a lower bound for a warm sensor, and a stack of several exposure groups gets no value. <!-- impl: astrometricslib.pipelines.stacking.post_processing.expected_noise.expected_master_dark_noise -->
- **Verdict:** Not judged.
- **Limits:** The master flat is not kept by the stacking step, so its noise after the blur is derived (the assessment's noise times the blur factor), not measured on the master. The figure takes the whole pattern to stay (no dithering) and leaves out the sky ring, which in simulation put the sum 7% to 11% above it. The flat assessment's noise rests on the first two flat frames and on a cap of 32 frames averaged. One stack and one flat set were run.
- **To tune for your setup:** Take more flat frames if the figure is more than a few percent of your stack's noise.
- **Regenerate with:** The call in the procedure.
- **Guarded by tests:** `astrometricslib/pipelines/stacking/test/post_processing/test_flat_noise_contribution.py`.
- **Raw record:** None kept.

### STK-40

**The brightest star's peak against the ceiling, for each exposure group**

- **Claim:** At the exposure that was used, the brightest star's peak above the sky, divided by the room between the sky and the ceiling, says how close the exposure came to clipping. A value below 1 is a measured peak. A clipped star's peak is estimated from the pixels around its core: it says that the star clipped, and its size is stated only inside the range that [STK-41](#stk-41) checked.
- **Settings it supports:**
  - code constants `CHECKED_ESTIMATE_RANGE_ROOM_MULTIPLES`, `CHECKED_ESTIMATE_ERROR_FRACTION`, `CHECKED_ESTIMATE_SHARE_WITHIN_ERROR` and `CHECKED_ESTIMATE_AGAINST_MEASURED_RATIOS` in `pipelines/stacking/post_processing/exposure_saturation.py`. Relation: derived from [STK-41](#stk-41). <!-- impl: astrometricslib.pipelines.stacking.post_processing.exposure_saturation.CHECKED_ESTIMATE_RANGE_ROOM_MULTIPLES --> <!-- impl: astrometricslib.pipelines.stacking.post_processing.exposure_saturation.CHECKED_ESTIMATE_ERROR_FRACTION --> <!-- impl: astrometricslib.pipelines.stacking.post_processing.exposure_saturation.CHECKED_ESTIMATE_SHARE_WITHIN_ERROR --> <!-- impl: astrometricslib.pipelines.stacking.post_processing.exposure_saturation.CHECKED_ESTIMATE_AGAINST_MEASURED_RATIOS -->
  - code constant `MAXIMUM_RELIABLE_PEAK_TO_ROOM_RATIO` = 100 in the same file, which stops a frame's estimate from being used at all beyond 100 times the room. Relation: sanity check only; it is a warning threshold and blocks nothing. [STK-41](#stk-41) finds the proportionality of estimates holding to 80 times the room on the ASI533MM Pro, so 100 is a little lenient, and it holds nowhere on the D5300. It is not changed here. <!-- impl: astrometricslib.pipelines.stacking.post_processing.exposure_saturation.MAXIMUM_RELIABLE_PEAK_TO_ROOM_RATIO -->
- **Status:** Partly measured. An unclipped frame gives a measured peak. A clipped frame gives an estimate. Inside the range checked for the camera it is stored as assumed, with the error of the check in the reason. Beyond that range (and for any camera with no range) the fraction and the peak are stored as not measured, with the size of the estimate, and only the count of clipped frames is stored.
- **Data you need:** A stack with the raw frames still on disk, and a camera profile that gives the clip ceiling.
- **Procedure:**
  1. Stack the target. The stage reads up to three raw frames of each exposure group and stores the peak values on the group's entry of the summary, and the rows from it on the group's stack.
  2. Read the fraction and its parts.

  ```python
  from astrometricslib import Astrometrics

  astro = Astrometrics()
  for name in (
      "stacking.group_brightest_star_peak_fraction",
      "stacking.group_brightest_star_peak_above_sky_adu",
      "stacking.group_raw_sky_level_adu",
      "stacking.group_clip_ceiling_adu",
      "stacking.group_linearity_limit_adu",
      "stacking.group_peak_estimated_frame_count",
      "stacking.group_clipped_frame_count",
  ):
      for row in astro.quality.records.query(metric=name, target=astro.targets.get("M 57"), library_only=True):
          print(name, row.value, row.status, row.sample_count, row.reason)
  ```

  `summarize_group_peak` <!-- impl: astrometricslib.pipelines.stacking.post_processing.exposure_group_report.summarize_group_peak --> takes the median over the sampled frames of what `measure_frame_saturation` <!-- impl: astrometricslib.pipelines.stacking.post_processing.exposure_saturation.measure_frame_saturation --> finds.
- **Acceptance criterion:** Not recorded.
- **What to look at:** The count of clipped frames first (it is stored whatever the estimate), then the fraction, whether it is assumed or not measured, the number of frames behind it, and the ceiling. The photometric linearity limit (60,000 ADU for the ASI533MM Pro) is stored beside the clip ceiling (65,532 ADU), so a reader can see that a peak between them is not clipped but is no longer linear. A ceiling or limit from a datasheet or a generic profile is stored as assumed.
- **Our result:** M 57 library stack, 2026-10-23, the 60 s group (61 frames). Three frames were read; the brightest star was clipped in all three. The sky was 800 to 840 ADU, the ceiling 65,532 ADU (the frames' own highest value), and the estimated peaks above the sky were 4.5e6, 5.3e6 and 6.5e6 ADU, which is 70, 82 and 100 times the room. The group's fraction is the median, 82. That is beyond the 80 times that [STK-41](#stk-41) checked on the ASI533MM Pro, so the fraction and the peak are stored as not measured, and only "clipped in 3 of 3 frames" is firm. The estimate depends strongly on the star width it is given. These frames carry no measured star width (`measured_fwhm_px` is empty), so the default of 3.0 px was used. The registration width of the same frames has a median of 2.47 px (x direction), and at that width the estimate is above 100 times the room and is refused; at 3.5 px it is 33 to 47 times. The old recommended exposure is not computed or stored here.
- **Verdict:** Not judged.
- **Limits:** The estimate assumes a Moffat profile of the frame's star width with beta 3, and the width is the measured one when the frame has it, otherwise the default 3.0 px, which is wider than the 1.9 to 2.3 px of good nights. The unclipped peak of a star that is sampled by about two pixels depends on where the star falls on the pixel grid: the same star's unclipped peak at two exposures differs by a median of 14% and a 90th percentile of 38% ([STK-41](#stk-41)), so a measured peak is good to about that. Three frames per group are sampled, so a star that clips in one frame only is seen through the median. The ceiling of a clipped frame is its own highest value, which equals the profile's ceiling only when the sensor clips there. A frame that gave no peak is left out of the median, and the count says how many remain. The raw frames of the D5300 are a Bayer mosaic read as one image.
- **To tune for your setup:** Check that your camera profile has the right clip ceiling and linearity limit, and the measured star width. To check the estimate on your camera, take the same field at two exposure lengths and compare the peaks as [STK-41](#stk-41) does.
- **Regenerate with:** The call in the procedure.
- **Guarded by tests:** `astrometricslib/pipelines/stacking/test/post_processing/test_group_peak.py` and `test_record_science.py`.
- **Raw record:** None kept.

### STK-41

**Does an estimated peak of a clipped star grow with the exposure?**

- **Claim:** The peak of a clipped star, estimated from the pixels around its clipped core, grows in proportion to the exposure within 66% of the exposure ratio in at least 90% of the cases, on the ASI533MM Pro up to 80 times the room between the sky and the ceiling. It does not hold on the D5300. Proportional growth does not make the estimate right: against an unclipped star of the same field at a shorter exposure, the ASI533MM Pro's estimates are typically half the true peak and off by a factor of 2 to 5 either way, and larger ones are several times too high.
- **Settings it supports:**
  - camera-profile value `CHECKED_ESTIMATE_RANGE_ROOM_MULTIPLES` (config key `stacking.checked_estimate_range_room_multiples`): 80 for the ASI533MM Pro, 0 (no checked range) for any camera without it, in `pipelines/stacking/post_processing/exposure_saturation.py`. Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.stacking.post_processing.exposure_saturation.CHECKED_ESTIMATE_RANGE_ROOM_MULTIPLES -->
  - code constants `CHECKED_ESTIMATE_ERROR_FRACTION` = 0.66, `CHECKED_ESTIMATE_SHARE_WITHIN_ERROR` = 0.97 and `CHECKED_ESTIMATE_AGAINST_MEASURED_RATIOS` = (0.22, 0.48, 2.7) in the same file. Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.stacking.post_processing.exposure_saturation.CHECKED_ESTIMATE_ERROR_FRACTION --> <!-- impl: astrometricslib.pipelines.stacking.post_processing.exposure_saturation.CHECKED_ESTIMATE_SHARE_WITHIN_ERROR --> <!-- impl: astrometricslib.pipelines.stacking.post_processing.exposure_saturation.CHECKED_ESTIMATE_AGAINST_MEASURED_RATIOS -->
  - code constant `MAXIMUM_RELIABLE_PEAK_TO_ROOM_RATIO` = 100 in the same file. Relation: sanity check only; it is a warning threshold and blocks nothing. It was set from nine comparisons that were recorded only in a code comment; this entry replaces them. The new data put the limit of proportional growth on the ASI533MM Pro near 80, and show no limit on the D5300. The constant is not changed. <!-- impl: astrometricslib.pipelines.stacking.post_processing.exposure_saturation.MAXIMUM_RELIABLE_PEAK_TO_ROOM_RATIO -->
- **Status:** Partly measured. 35 target and camera groups with two or more exposure lengths were read, and 27 gave star pairs. The ASI533MM Pro result rests on 13 targets (10 below 80 times the room), the D5300 result on 14. Nothing is held out by night or field; the nights differ, but the same fields enter every bin.
- **Data you need:** Light frames of one field at two or more exposure lengths (the same camera and optic), with the raw files on disk.
- **Procedure:**
  1. For every target and camera, read up to three frames at each exposure length (spread through the group, as `measure_group_saturation` does).
  2. In each frame list the 25 brightest stars: a clipped star (4 or more connected pixels at the frame's highest value) gets the library's wing estimate of its peak (`_estimated_peak_from_wings`), an unclipped star its measured peak (the highest pixel whose four neighbors are 20% of the way up). A peak at the ceiling or above the linearity limit is not used as a measured peak.
  3. Match the stars of a shorter and a longer frame by the pixel shift (or a 180 degree flip) that most of them agree on, and keep a star only if it lies within 2 px of where that transform puts it and its peak in the shorter frame is at least 300 ADU.
  4. For each matched star compute the error ``E = (peak_long / peak_short) / (t_long / t_short) - 1``. Bin it by the size of the longer frame's estimate in room multiples.

  The scripts are in the session's scratch folder (`science/peak_recheck/`): `survey.py`, `recheck.py` and `analyse.py`. Repeat with `python recheck.py` (about 25 minutes), then `python analyse.py --markdown`. The library calls are `exposure_saturation.measure_frame_saturation` <!-- impl: astrometricslib.pipelines.stacking.post_processing.exposure_saturation.measure_frame_saturation --> and its helpers.
- **Acceptance criterion:** A bin of estimate sizes is supported when at least 90% of its cases (and its 90th percentile error) are within 66% of the exposure ratio, for every bin up to it, with at least 4 targets in the top bin. The 66% is the criterion of the earlier nine comparisons.
- **What to look at:** The estimated-to-estimated table (proportionality) and the measured-to-estimated table (the estimate against a measured peak). The first can hide a bias that is the same at both exposures (a wrong star width, a wrong profile); only the second shows it.
- **Our result:** 2026-10-23, frames on disk, read only; 121 exposure pairs (ratio of at least 1.4) in 35 groups gave 879 frame combinations, of which 457 found no consistent shift (the field moved between nights, or too few stars). 71 exposure pairs gave 3,368 usable star pairs (2,688 estimated to estimated, 212 measured to estimated, 467 measured to measured). The star width given to the estimate was the default 3.0 px for every frame, because no frame carries a measured width.

  Proportionality, estimated to estimated (cases / targets, median error, share within 66%):

  | Estimate size (x room) | ASI533MM Pro | D5300 |
  | --- | --- | --- |
  | 1 to 2 | 94 / 5, -0.41, 95% | 1 / 1 |
  | 2 to 5 | 263 / 7, -0.18, 98% | 51 / 5, -0.63, 57% |
  | 5 to 10 | 252 / 9, -0.18, 98% | 219 / 8, -0.35, 74% |
  | 10 to 20 | 235 / 9, -0.09, 97% | 347 / 9, -0.11, 76% |
  | 20 to 40 | 92 / 7, -0.07, 90% | 290 / 10, +0.20, 70% |
  | 40 to 63 | 50 / 5, -0.05, 100% | 130 / 10, +0.22, 65% |
  | 63 to 80 | 23 / 4, +0.07, 96% | 81 / 9, +0.25, 79% |
  | 80 to 100 | 30 / 5, +0.14, 83% (90th percentile 1.5) | 61 / 10, +0.34, 62% |
  | 100 to 200 | 62 / 5, +0.45, 61% | 139 / 10, +0.07, 80% |
  | 200 to 1,000 | 58 / 3, +0.64, 53% | 124 / 11, +0.06, 65% |
  | over 1,000 | 44 / 2, +0.96, 30% | 42 / 6, +0.15, 95% |

  On the ASI533MM Pro every bin up to 80 times the room passes (1,009 cases, 10 targets, 97% within 66%, 90th percentile error 0.50), and 80 to 100 does not, so the range is 80. On the D5300 the first bin with cases already fails and no bin from 2 to 1,000 times passes, so it has no range. The earlier statement of 63 times and "nothing between 63 and 100" is replaced: 63 to 80 passes on 23 cases.

  The estimate against a measured peak, measured to estimated (cases / targets, median error, share within 66%):

  | Estimate size (x room) | ASI533MM Pro | D5300 |
  | --- | --- | --- |
  | 0 to 2 | 64 / 5, -0.60, 58% | 1 / 1 |
  | 2 to 5 | 67 / 5, -0.52, 67% | 12 / 2, +1.40, 33% |
  | 5 to 10 | 6 / 1, +1.21, 33% | 20 / 2, +3.09, 0% |
  | 10 to 20 | 10 / 2, -0.03, 0% | 1 / 1, +5.2 |
  | 20 to 63 | 3 / 2, +2.6 to +4.9 | 11 / 2, +8.60, 0% |
  | 63 to 200 | 17 / 2, +10.5 to +18, 0% | none |

  Below 80 times the room on the ASI533MM Pro (156 cases, 7 targets: Albireo, Alnath, M 27, M 42, M 81, NGC 2403, NGC 2903, mostly 1 to 5 times) the estimate divided by the measured peak scaled to the longer exposure has a median of 0.48 and a 10th to 90th percentile range of 0.22 to 2.7; the extremes are 0.09 and 13. The cases above 5 times the room are few and come from three targets, so the cases are examples, not an average. The large overestimates are M 42 (the saturated region is the nebula around the Trapezium, not a star on a flat sky) and M 81 from 30 s to 300 s; the Albireo A star from 0.05 s to 30 s is a 5-fold underestimate. They say that the estimate can be wrong by a factor of 2 to 13 at any size. Two unclipped peaks of the same star at two exposures, with nothing clipped (measured to measured, 467 cases), differ by a median of 14% and a 90th percentile of 38%, because the star falls on a different part of the pixel (the seeing of 1.9 to 2.3 px is near the sampling limit), the transparency changes and the focus drifts; that is the noise floor of the whole test.

  Every exposure pair that gave a usable star (71) is in the table below: its brightest star in the longer frames, the median error over the frame pairs and the size of the longer frame's estimate. Fifty pairs gave none: the D5300's NGC 7023 (30 to 300 s) and M 31 (10 to 300 s) pairs, M 42, M 51 and M 81 pairs, IC 1805 (300 to 600 s), the ASI533MM Pro's Albireo pairs from 0.02 s, the Navi pairs from 0.01 s, M 101, M 13 (3.2e-5 s to 30 s) and M 81 pairs 30 s to 60 s and 30 s to 600 s.

| Target | Camera | Short / long (s) | Ratio | Frame pairs | Kind | Median error | Range of error | Long estimate (x room) | Same night |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Albireo | ASI533MM Pro | 0.05 / 0.1 | 2.0 | 5 | M->M 5 | -0.15 | -0.44 to +0.30 | nan | yes |
| Albireo | ASI533MM Pro | 0.05 / 0.25 | 5.0 | 4 | M->E 3, M->M 1 | -0.86 | -0.91 to -0.13 | 0.6 | yes |
| Albireo | ASI533MM Pro | 0.05 / 30 | 600.0 | 3 | M->E 3 | -0.82 | -0.86 to -0.77 | 13.0 | yes |
| Albireo | ASI533MM Pro | 0.1 / 0.25 | 2.5 | 9 | M->M 9 | +0.41 | +0.25 to +0.79 | nan | yes |
| Albireo | ASI533MM Pro | 0.1 / 30 | 300.0 | 3 | M->E 3 | -0.74 | -0.80 to -0.73 | 13.0 | yes |
| Albireo | ASI533MM Pro | 0.25 / 30 | 120.0 | 3 | E->E 3 | +0.07 | +0.00 to +0.55 | 77.1 | yes |
| Alnath | ASI533MM Pro | 2 / 10 | 5.0 | 1 | E->E 1 | +0.42 | +0.42 to +0.42 | 273.9 | yes |
| Altair | D5300 | 300 / 600 | 2.0 | 1 | E->E 1 | +0.34 | +0.34 to +0.34 | 72295.2 | yes |
| IC 1396 | D5300 | 120 / 180 | 1.5 | 5 | E->E 5 | -0.24 | -0.54 to +0.50 | 34.8 | yes |
| M 101 | D5300 | 180 / 300 | 1.7 | 6 | E->E 6 | +0.55 | -0.51 to +2.17 | 255.1 | no |
| M 106 | D5300 | 120 / 180 | 1.5 | 3 | E->E 3 | +0.19 | +0.01 to +2.40 | 40.8 | yes |
| M 106 | D5300 | 120 / 300 | 2.5 | 3 | E->E 3 | +0.16 | -0.05 to +0.25 | 179.3 | yes |
| M 106 | D5300 | 180 / 300 | 1.7 | 1 | E->E 1 | +0.14 | +0.14 to +0.14 | 1060.9 | yes |
| M 27 | ASI533MM Pro | 30 / 60 | 2.0 | 8 | E->E 8 | +0.96 | +0.45 to +1.64 | 10.1 | no |
| M 27 | ASI533MM Pro | 30 / 120 | 4.0 | 9 | E->E 9 | +1.04 | -0.26 to +2.03 | 22.6 | yes |
| M 27 | ASI533MM Pro | 30 / 300 | 10.0 | 3 | E->E 3 | +2.12 | +1.36 to +2.29 | 85.1 | no |
| M 27 | ASI533MM Pro | 60 / 120 | 2.0 | 8 | E->E 8 | +0.10 | -0.49 to +0.52 | 22.6 | no |
| M 27 | ASI533MM Pro | 60 / 300 | 5.0 | 3 | E->E 3 | +0.18 | -0.10 to +0.65 | 35.2 | no |
| M 27 | ASI533MM Pro | 120 / 300 | 2.5 | 3 | E->E 3 | +0.35 | +0.09 to +2.19 | 85.1 | no |
| M 31 | D5300 | 10 / 20 | 2.0 | 3 | E->E 3 | +0.11 | +0.07 to +0.25 | 14.1 | yes |
| M 31 | D5300 | 30 / 120 | 4.0 | 2 | M->E 1, E->E 1 | +7.12 | -0.07 to +14.30 | 121.1 | no |
| M 31 | D5300 | 30 / 180 | 6.0 | 1 | E->E 1 | +0.27 | +0.27 to +0.27 | 425.2 | no |
| M 31 | D5300 | 30 / 300 | 10.0 | 1 | M->E 1 | -0.33 | -0.33 to -0.33 | 3.7 | no |
| M 31 | D5300 | 40 / 60 | 1.5 | 9 | E->E 9 | +0.08 | -0.10 to +0.16 | 475.8 | yes |
| M 31 | D5300 | 40 / 120 | 3.0 | 8 | E->E 8 | -0.37 | -0.68 to +0.71 | 22.4 | no |
| M 31 | D5300 | 40 / 180 | 4.5 | 3 | E->E 3 | -0.38 | -0.68 to +0.94 | 23.0 | no |
| M 31 | D5300 | 40 / 300 | 7.5 | 3 | E->E 3 | -0.89 | -0.90 to -0.89 | 220.3 | no |
| M 31 | D5300 | 60 / 120 | 2.0 | 9 | E->E 9 | -0.64 | -0.77 to -0.35 | 208.3 | no |
| M 31 | D5300 | 60 / 180 | 3.0 | 3 | E->E 3 | -0.69 | -0.69 to -0.68 | 425.2 | no |
| M 31 | D5300 | 60 / 300 | 5.0 | 3 | E->E 3 | -0.90 | -0.90 to -0.89 | 220.3 | no |
| M 31 | D5300 | 120 / 180 | 1.5 | 3 | E->E 3 | +0.05 | -0.27 to +0.36 | 425.2 | yes |
| M 31 | D5300 | 120 / 300 | 2.5 | 3 | E->E 3 | -0.67 | -0.77 to -0.58 | 220.3 | yes |
| M 31 | D5300 | 180 / 300 | 1.7 | 1 | E->E 1 | -0.69 | -0.69 to -0.69 | 220.3 | yes |
| M 42 | D5300 | 30 / 60 | 2.0 | 3 | E->E 3 | +0.10 | +0.06 to +0.27 | 1358.2 | yes |
| M 42 | D5300 | 30 / 120 | 4.0 | 3 | E->E 3 | +0.55 | +0.52 to +0.60 | 7472.6 | yes |
| M 42 | ASI533MM Pro | 30 / 300 | 10.0 | 3 | E->E 3 | +0.09 | +0.03 to +0.66 | 14357.4 | yes |
| M 45 | ASI533MM Pro | 30 / 60 | 2.0 | 1 | E->E 1 | +0.24 | +0.24 to +0.24 | 763.3 | yes |
| M 45 | ASI533MM Pro | 30 / 300 | 10.0 | 3 | E->E 3 | +1.47 | +1.23 to +2.13 | 7782.6 | yes |
| M 45 | ASI533MM Pro | 60 / 300 | 5.0 | 3 | E->E 3 | +0.99 | +0.80 to +1.51 | 7782.6 | yes |
| M 51 | D5300 | 60 / 180 | 3.0 | 8 | E->E 7, E->M 1 | +0.21 | -0.97 to +1.37 | 286.7 | yes |
| M 57 | ASI533MM Pro | 30 / 60 | 2.0 | 7 | E->E 7 | -0.06 | -0.13 to +0.16 | 80.5 | no |
| M 81 | ASI533MM Pro | 30 / 300 | 10.0 | 2 | M->E 2 | +4.25 | +3.65 to +4.85 | 41.6 | yes |
| M 81 | ASI533MM Pro | 60 / 300 | 5.0 | 3 | E->E 3 | -0.28 | -0.37 to -0.20 | 9.3 | no |
| M 81 | ASI533MM Pro | 60 / 600 | 10.0 | 6 | M->E 2, E->E 4 | -0.30 | -0.50 to -0.17 | 20.0 | no |
| M 81 | ASI533MM Pro | 300 / 600 | 2.0 | 2 | E->E 2 | +0.10 | +0.04 to +0.16 | 20.1 | yes |
| NGC 1893 | ASI533MM Pro | 60 / 300 | 5.0 | 9 | E->E 9 | +0.07 | -0.63 to +0.68 | 58.7 | yes |
| NGC 1893 | ASI533MM Pro | 60 / 600 | 10.0 | 3 | E->E 3 | +0.23 | -0.29 to +0.61 | 139.7 | yes |
| NGC 1893 | ASI533MM Pro | 300 / 600 | 2.0 | 3 | E->E 3 | +0.15 | -0.04 to +0.43 | 139.7 | yes |
| NGC 2024 | D5300 | 180 / 300 | 1.7 | 3 | E->E 3 | +0.18 | +0.13 to +0.42 | 7198.0 | yes |
| NGC 2244 | ASI533MM Pro | 300 / 600 | 2.0 | 6 | E->E 6 | +0.10 | -0.06 to +0.29 | 165.4 | yes |
| NGC 2403 | ASI533MM Pro | 30 / 60 | 2.0 | 3 | E->E 3 | -0.00 | -0.01 to +0.26 | 4.5 | yes |
| NGC 2403 | ASI533MM Pro | 30 / 300 | 10.0 | 3 | E->E 3 | +0.44 | +0.09 to +0.45 | 20.9 | yes |
| NGC 2403 | ASI533MM Pro | 60 / 300 | 5.0 | 9 | E->E 9 | -0.04 | -0.35 to +0.46 | 20.9 | yes |
| NGC 2903 | ASI533MM Pro | 300 / 600 | 2.0 | 9 | E->E 9 | -0.16 | -0.27 to +0.24 | 55.3 | yes |
| NGC 4438 | D5300 | 120 / 180 | 1.5 | 6 | E->E 6 | +0.13 | -0.19 to +0.24 | 69.7 | yes |
| NGC 4438 | D5300 | 120 / 300 | 2.5 | 4 | E->E 4 | +0.14 | -0.05 to +0.35 | 146.8 | no |
| NGC 4438 | D5300 | 180 / 300 | 1.7 | 6 | E->E 6 | +0.13 | -0.21 to +0.95 | 123.0 | no |
| NGC 4438 | ASI533MM Pro | 300 / 600 | 2.0 | 3 | E->E 3 | -0.10 | -0.24 to +0.24 | 11.1 | yes |
| NGC 6823 | D5300 | 300 / 600 | 2.0 | 2 | E->E 2 | +0.19 | -0.12 to +0.49 | 2336.5 | yes |
| NGC 6888 | D5300 | 60 / 120 | 2.0 | 3 | E->E 3 | -0.42 | -0.46 to +0.55 | 276.7 | yes |
| NGC 6888 | D5300 | 60 / 180 | 3.0 | 3 | E->E 3 | +0.43 | +0.34 to +2.83 | 1029.4 | yes |
| NGC 6888 | D5300 | 120 / 180 | 1.5 | 5 | E->E 5 | +0.08 | -0.36 to +1.47 | 1792.4 | yes |
| NGC 7000 | D5300 | 180 / 300 | 1.7 | 2 | E->E 2 | -0.04 | -0.14 to +0.06 | 623.2 | yes |
| NGC 7023 | D5300 | 60 / 120 | 2.0 | 3 | E->E 3 | +0.40 | -0.14 to +0.53 | 34.5 | yes |
| NGC 7023 | D5300 | 60 / 180 | 3.0 | 1 | E->E 1 | +2.40 | +2.40 to +2.40 | 129.9 | yes |
| NGC 7023 | D5300 | 60 / 300 | 5.0 | 1 | E->E 1 | -0.35 | -0.35 to -0.35 | 40.0 | yes |
| NGC 7023 | D5300 | 120 / 180 | 1.5 | 3 | E->E 3 | +1.43 | +1.22 to +2.44 | 129.9 | yes |
| NGC 7023 | D5300 | 120 / 300 | 2.5 | 3 | E->E 3 | -0.54 | -0.58 to -0.35 | 40.0 | yes |
| NGC 7023 | D5300 | 180 / 300 | 1.7 | 1 | E->E 1 | -0.81 | -0.81 to -0.81 | 40.0 | yes |
| Navi | ASI533MM Pro | 2 / 3 | 1.5 | 9 | E->E 9 | -0.17 | -0.33 to +0.01 | 180.2 | yes |
| Vega | D5300 | 1 / 2 | 2.0 | 9 | M->M 8, E->E 1 | +0.10 | -0.16 to +0.34 | 3.0 | yes |

- **Verdict:** Not judged. The numbers set the range of the quality rows (80 times the room on the ASI533MM Pro, none elsewhere); they do not make the estimate accurate.
- **Limits:** The stars in a pair are the same star only if the match is right; a wrong match shows as a large error, and the 2 px limit removed the worst. Faint companions, nebulosity under a clipped star (M 42, NGC 2024 with estimates of 242,000 times the room) and the Bayer mosaic of the D5300 make the estimate worse in ways this test cannot separate. Nights differ in transparency and focus (28% of the 71 exposure pairs are on different nights; they are marked), and the baseline of 14% is for unclipped stars. The measured-to-estimated cases at more than 5 times the room are few. Every frame used the default star width of 3.0 px; the estimate grows steeply as the assumed width falls (see [STK-40](#stk-40)), and a measured width would change the sizes and probably the range. The check does not test the sample of three frames per group that the quality rows use. It does not check whether the Moffat index of 3 is right.
- **To tune for your setup:** Run the scripts on your own pairs of exposure lengths. Give the estimate the star width measured in each frame, and re-run to see whether the range moves. A camera that is not listed has no range, so its estimated peaks are stored as not measured.
- **Regenerate with:** The scripts in the procedure.
- **Guarded by tests:** `test_group_peak.py` (the range by camera) and `test_record_science.py` (assumed inside the range, not measured beyond it, with its reason). The real-data run has no test.
- **Raw record:** `science/peak_recheck/pairs.jsonl` in the session's scratch folder holds every matched star pair (5,604 lines); not kept in the repository.

### STK-42

**The noise of the difference of two half stacks (the odd–even difference)**

- **Claim:** The difference of two stacks made from disjoint halves of the library stack's frames, registered to one reference frame, cancels what the frames share (sky structure, faint stars, nebula) and keeps their random noise. Measured in the target's empty apertures, it recovers a known injected noise within 12% on average (single fields 17% low to 20% high) where the plain empty-aperture noise of one half reads up to 8.5 times too high. On the M 57 library stack the random noise it implies is 1.32 times the noise the frames' light predicts ([STK-38](#stk-38)), where the empty-aperture noise is 2.48 times.
- **Settings it supports:** None. The fewest frames in a half is the design estimate STK-D25.
- **Status:** Partly measured. One synthetic grid (ten cases, six stacks each), one injection of the implied-noise formulas on frames of unequal noise and weight, and one real target, one night, one camera. The real stack has no independent truth, so only its agreement with the model is known; the injections show the difference and the formulas follow the injected noise, not that the M 57 value is right.
- **Data you need:** A target with a library stack of at least 16 light frames of one setting, stacked by the current code (so the stack's apertures, noise sums, frame weights and registration reference frame are recorded), and the raw frames on disk.
- **Procedure:**
  1. Run the job (or `record_noise_growth` with `include=["odd_even_difference"]`, which runs it in the same job). Nothing starts it after a stack; a caller does. It splits the library stack's frames by capture time into the odd and the even places, puts the registration reference frame into both halves and hands it to the stacker as the frame to line up with (a half cannot choose its own; the job still refuses when a half reports another one), stacks each half (normal settings, no edge trim, no set-aside check), subtracts them and measures the noise of the difference in the stack's stored apertures. Pixels that either half does not cover are left out. The halves are deleted afterwards.
  2. Read the nine rows it stores on the library stack and the result it returns.
  3. Compare the library stack's random noise that the difference implies with the model's expected noise and with the empty-aperture noise.

  ```python
  from astrometricslib import Astrometrics

  astro = Astrometrics()
  astro.quality.stacks.record_odd_even_noise(astro.targets.get("M 57"))
  for name in (
      "stacking.odd_even_difference_noise_stack_unit",
      "stacking.odd_even_difference_noise_normalized",
      "stacking.odd_even_difference_reference_flux_stack_unit",
      "stacking.odd_even_difference_odd_effective_frame_count",
      "stacking.odd_even_difference_even_effective_frame_count",
      "stacking.odd_even_difference_shared_frame_odd_weight_fraction",
      "stacking.odd_even_difference_shared_frame_even_weight_fraction",
      "stacking.odd_even_difference_variance_factor",
      "stacking.odd_even_difference_model_variance_ratio",
      "stacking.effective_frame_count",
      "stacking.empty_aperture_noise_stack_unit",
      "stacking.expected_empty_aperture_noise_stack_unit",
  ):
      for row in astro.quality.records.query(metric=name, target=astro.targets.get("M 57"), library_only=True):
          print(name, row.value, row.status, row.reason)
  ```

  `QualityStacks.record_odd_even_noise` <!-- impl: astrometricslib.pipelines.stacking.noise_records.record_odd_even_noise --> calls `run_odd_even_difference_noise` <!-- impl: astrometricslib.pipelines.stacking.odd_even_difference_run.run_odd_even_difference_noise -->. The split is `split_into_halves` <!-- impl: astrometricslib.pipelines.stacking.odd_even_difference_run.split_into_halves -->, each half is stacked by `stack_frame_subset` <!-- impl: astrometricslib.pipelines.stacking.subset_stack.stack_frame_subset --> without the edge trim, and the difference is measured by `measure_difference_noise` <!-- impl: astrometricslib.pipelines.stacking.post_processing.difference_noise.measure_difference_noise -->, which puts the stored apertures on the first half's stars and sums the difference image. The library stack's random noise that the difference implies is `full_stack_noise_equivalent` <!-- impl: astrometricslib.pipelines.stacking.odd_even_difference_run.full_stack_noise_equivalent --> from `difference_variance_factor` <!-- impl: astrometricslib.pipelines.stacking.odd_even_difference_run.difference_variance_factor -->. It is returned in the result and not stored; every part of it is. The version with each frame's own noise is `model_variance_ratio` <!-- impl: astrometricslib.pipelines.stacking.odd_even_difference_run.model_variance_ratio --> and `full_stack_noise_equivalent_from_model` <!-- impl: astrometricslib.pipelines.stacking.odd_even_difference_run.full_stack_noise_equivalent_from_model -->. The grid injection is `injection.py`, the injection of the implied-noise formulas is `implied_noise.py` and the real run `real_m57.py` in the session's scratch folder (`science/halfdiff/`).

  The formula. If every frame had the same noise sigma, a half with weight shares a (adding up to 1) has the variance sigma^2 x sum(a^2) = sigma^2 / N_eff, and the difference of the odd half (shares a) and the even half (shares b) has sigma^2 x F, with F = sum((a - b)^2) over all frames (a frame in one half only has 0 in the other). The library stack has sigma^2 / N_eff,library. So its random noise is the difference divided by sqrt(N_eff,library x F). For two disjoint halves of N equal frames F = 2 / N and N_eff,library = 2N, so the factor is 1 / 2. A frame in both halves lowers F by twice the product of its two shares. Frames differ in noise and the star-width weights are not noise weights, so this is an estimate. The second version lets frames differ: with the frame's variance v = (sky electrons + read noise squared) / gain squared in ADU squared, from its stored sky rate, exposure and camera profile (the model of [STK-38](#stk-38)), R = sum((a - b)^2 v) / sum(s^2 v), where s is the frame's share in the library stack, and the library stack's random noise is the difference divided by sqrt(R). With equal v, R = N_eff,library x F. Both are stored as parts: the two shares of the shared frame (so F = 1 / N_eff,odd + 1 / N_eff,even - 2 a b can be rebuilt from the counts), F, R, and the reference flux that the normalized difference divides by.
  The job also stores `stacking.odd_even_difference_aperture_set_number` (definition version 1) on the difference rows, in the same encoding as `stacking.aperture_set_number` in [STK-36](#stk-36). It records which aperture set measured the difference, so that the forecast check can compare it only with a stack that used the same set. When the apertures cannot be read, the row is stored as missing with the reason. It is a tenth row beside the nine listed above. Status: design estimate; unit tests only.

- **Acceptance criterion:** Derived from the errors stated here, before the numbers are read against it. The grid injection reads each case as the ratio of the mean difference to sqrt(2) times a truth. Each estimate of a spread from n apertures has a relative error of 1.1664 / sqrt(n) (the factor in `MAD_SIGMA_ERROR_FACTOR`). A field has 100 apertures and three realizations, so its mean difference has an error of 1.1664 / sqrt(300) = 6.7%; the truth pools 300 sums, also 6.7%; the ratio of a field has 9.5%, and the mean of the two fields of a case 6.7%. The criterion is two standard errors: the mean of each case within 13.5% of 1, and a single field within 19%. Two runs on the same frames agree within 1%. For the implied noise of the formulas (the second injection, below), a spread of M pixels has a relative error of 1 / sqrt(2 M), so the ratio of two such spreads from the same noise images has an error of at most 2 / sqrt(2 M); the criterion is three times that (0.67% for 400,000 pixels). The earlier version of this entry used 15%, "set at the first run", which is not a derived bound; this one replaces it.
- **What to look at:** The difference noise next to the empty-aperture noise and the expected noise, all in stack units or all normalized. The empty-aperture noise holds what the frames share; the difference does not. The difference keeps the noise that registration adds: each frame is resampled on its own, so the correlation between neighboring pixels is in both halves and does not cancel, and the model leaves it out. What cancels is everything the halves hold in common, including the calibration frames' noise (the master dark, bias and flat are the same in both; the master flat's random noise is 4.8% of the measured noise on M 57, [STK-39](#stk-39)). A gap between the model and the difference is random noise the model leaves out (correlated pixel noise from registration); a larger gap between the difference and the empty-aperture noise is structure the frames share.
- **Our result:** Injection, 2026-10-23: 900 by 900 pixel stacks with bright stars to place the apertures, shared structure (300 faint stars and a smooth texture of 3 px scale, with an amplitude of 0 to 1.6 times one half's pixel noise) and noise fresh for each half, white or correlated over 0.8 px. For each of ten cases, two structure seeds, the apertures were chosen on a library stack by the current code (faint-source mask on), and three realizations of two halves were measured. The truth is the empty-aperture noise of structure-free stacks with the same noise in the same apertures (pooled over three realizations, about 300 sums). Ratios to the truth, as mean (lowest to highest of the two fields):

  | Noise | Structure amplitude | One half's empty-aperture noise / truth | Difference / (sqrt(2) x truth) |
  | --- | --- | --- | --- |
  | white | 0 | 1.09 (1.05 to 1.12) | 1.03 (1.00 to 1.05) |
  | white | 0.2 | 1.44 (1.43 to 1.45) | 0.96 (0.95 to 0.96) |
  | white | 0.4 | 2.30 (2.10 to 2.51) | 0.95 (0.94 to 0.96) |
  | white | 0.8 | 3.65 (3.30 to 3.99) | 0.90 (0.87 to 0.93) |
  | white | 1.6 | 8.48 (7.57 to 9.39) | 1.07 (1.06 to 1.08) |
  | correlated | 0 | 1.00 (0.92 to 1.09) | 0.99 (0.95 to 1.04) |
  | correlated | 0.2 | 0.93 (0.91 to 0.95) | 0.89 (0.83 to 0.95) |
  | correlated | 0.4 | 1.42 (1.42 to 1.43) | 1.12 (1.04 to 1.20) |
  | correlated | 0.8 | 1.94 (1.92 to 1.97) | 1.03 (1.00 to 1.07) |
  | correlated | 1.6 | 3.48 (3.14 to 3.83) | 0.97 (0.94 to 1.01) |

  The difference follows the injected noise (0.89 to 1.12 on the mean, 0.83 to 1.20 for one field) at every structure amplitude, and the correlated noise is kept, while the plain noise rises with the structure to 8.5 times the truth. The spread of the difference's ratios (a few percent) is the sampling error of 100 apertures and of the truth, not a bias that grows with the structure.

  The grid above was read against two bounds that were not derived. Against the derived bound (above), the case means of 0.89 (correlated, amplitude 0.2) and 1.12 (correlated, 0.4) are 11% and 12% from 1, inside the 13.5% limit, but only just (1.6 and 1.8 standard errors); every other case mean is inside by more. One single field is outside its 19%: 1.20 (correlated, 0.4, +20%). Ten cases of two fields give 20 field values, of which one outside a two-standard-error limit is expected by chance (about one in twenty). The grid was not rerun for the derived bound.

  The implied-noise formulas, tested on their own (2026-10-23, `implied_noise.py` and the test `test_the_implied_noise_follows_the_formulas_on_unequal_frames`): 40 frames of independent white noise, 400,000 pixels each, a sky from 80 to 400 electrons through the night (so the frames' variances differ by a factor of 4.4, with 3.8 electrons of read noise and a gain of 0.783), weights from 0.1 to 1 that do not follow the noise, one frame (number 17) in both halves, the odd and the even places as the halves. The truth is the standard deviation of the weighted mean of all frames. Over five seeds the equal-noise value D / sqrt(N_eff,library x F) was 0.998 of the truth on average (0.989 to 1.005) and the value with each frame's variance, D / sqrt(R), was 1.001 (0.999 to 1.005). With weights that rise with the frame's noise (the worst case for the equal-noise formula) they were 1.004 (1.000 to 1.008) and 1.001 (0.998 to 1.005). One standard deviation of 400,000 pixels has an error of 0.11%, so the derived bound for the ratio is 0.67%. The model value is inside it in all ten runs (largest deviation 0.5%). The equal-noise value is outside it in two (0.989 in the first set, 1.008 in the stress set), so the model version is the better one, though both are within 1.1% of the truth. The committed test asserts the model value inside the derived bound and the equal-noise value within 2% (a looser limit chosen for the test, not derived). The alternating split puts frames of every sky in both halves, so the two formulas agree to about 1% here. Halves that differ systematically in noise would separate them; this was not tested.

  Real data, 2026-10-23 (rerun after the board's fixes), the M 57 library stack (night of 2026-10-03, 61 frames of 60 s, ZWO ASI 533MM Pro, effective frame count 40.78), on scratch copies; the copy's own aperture file predates the current version, so the apertures were chosen again on a private copy of the library stack (100 apertures, identity `v3-63ea724613d2`) and the job ran on that copy. The odd half held 32 frames and the even half 30, both with `M_57_Light_Luminance_050.fits`, the frame the library stack was registered to. The reference was handed to the stacker for both halves (`setref`), and Siril reported it as the reference of both. The values, in the stack's units (one ADU is 1/65535):

  | Quantity | Value | Against the model's expected 4.30e-4 |
  | --- | --- | --- |
  | Empty-aperture noise of the library stack | 1.068e-3 (+-1.2e-4) | 2.48 |
  | Noise of the difference of the halves | 1.054e-3 (+-1.2e-4) | not comparable (it holds two halves) |
  | Library stack's random noise implied, equal-noise F | 5.68e-4 | 1.32 |
  | Library stack's random noise implied, per-frame model R | 5.68e-4 | 1.32 |
  | Empty-aperture noise / the implied random noise | 1.88 | |

  The halves' effective frame counts were 18.49 and 18.63. The variance factor F was 0.08449, against 0.1082 (1 / 18.49 + 1 / 18.63) without the shared frame, whose weight shares in the two halves were 0.1075 and 0.1083 (1 / 18.49 + 1 / 18.63 - 2 x 0.1075 x 0.1083 = 0.08449, so the stored parts rebuild F). The variance ratio with each frame's own modeled noise, R, was 3.442, against N_eff,library x F = 3.445 (the frames' modeled variances, from their stored sky rates, differ little through this night, so the two implied noises agree to 0.05%: 9.131e-5 and 9.136e-5 normalized). The normalized difference was 1.695e-4 (+-2.0e-5), against 1.714e-4 (+-2.0e-5) for the library stack's empty-aperture noise. The reference flux it divides by, stored as `stacking.odd_even_difference_reference_flux_stack_unit`, was 6.216, against 6.231 for the library stack (the ratio 0.998 shows that Siril put the half on the library stack's flux scale). Two runs on the same frames gave identical values (a ratio of 1.000000 for the noise and for the implied noise; the second stored no new rows because they were the same). The halves were deleted afterwards (the first run kept them, the second removed them).

  So about half of the empty-aperture noise of the M 57 stack (1.88 times the implied random noise) is structure the frames share, which the mask for faint sources ([STK-36](#stk-36)) did not find, and the random noise itself sits 1.32 times above the white-noise model. That excess is consistent with correlated pixel noise from the registration (at most a factor of about 1.3 in the separating tests of [STK-38](#stk-38)), but the model and the difference share the assumption that frames are equally noisy, so this is agreement, not proof.

  Cost, on the copy: 55 s for the first run and 67 s for the second, for the two half stacks (32 and 30 frames), the difference and the measurement, against 69 s for the library stack of 61 frames. Siril's temporary disk use was not measured; the M 106 run noted in `drivers/siril/stacking/imaging_stacker.py` measured 65 GB for 238 frames (0.27 GB a frame), so a half of 30 frames needs about 8 GB, which Siril frees after each half. The halves are deleted afterwards, so the job leaves nothing in the library.

  Use by the fixed-pattern noise test and the loss account (2026-10-26, #134, code uncommitted on `134-group-weights-nikon` after 9ed5af01; design estimate). When the library stack has these rows (made after its noise row, in the same aperture set, both noises measured), the fixed-pattern noise's random part and the loss account's "cause unknown" comparison both read them instead of the model: `stacking.odd_even_difference_noise_normalized`, `stacking.odd_even_difference_aperture_set_number`, `stacking.odd_even_difference_variance_factor`, `stacking.odd_even_difference_model_variance_ratio` and `stacking.effective_frame_count`, version 1. The random noise is the difference over `sqrt(N_eff x F)` in normalized noise, or the model ratio when either is missing. On M 13 it agrees with the model to 0.02% and the stack shows a fixed-pattern noise of about half its variance ([WAY-76](wayfinding.md#way-76)). The restack runs the job for every target (decision D19; an earlier window of 1.1 to 2.0 times the predicted noise is retired).
  Records added on 2026-10-26 (#134 decisions D16, D19 to D22; code uncommitted on `134-group-weights-nikon` after 817c7da4; unit tests only, not run on the real library; design estimates, STK-D31 and STK-D33). The job also writes `<stack>_odd_even_apertures.json` beside the library stack: for each usable aperture its position, its distance from the image center and from the target, its sum value (on A + B) and its difference value (on A - B), and stores the count as `stacking.odd_even_difference_aperture_record_count`. <!-- impl: astrometricslib.pipelines.stacking.post_processing.odd_even_apertures.save_odd_even_aperture_record --> <!-- impl: astrometricslib.pipelines.stacking.post_processing.odd_even_apertures.load_odd_even_aperture_record --> Four more rows hold the scatter of the row averages and of the column averages of the empty sky in the difference image and in the sum image, with a running mean taken off, so that wayfindinglib can test for banding ([WAY-76](wayfinding.md#way-76)). <!-- impl: astrometricslib.pipelines.stacking.post_processing.odd_even_apertures.measure_line_pattern --> The injection test of the bias is `scripts/measure_odd_even_bias.py` (STK-D31, STK-D35): every frame of a library stack is replaced by a simulated frame with the real stars and calibration and Gaussian noise of the frame's predicted size, and the ratio of the difference's implied noise to the whole simulated stack's true noise is the bias. It has not been run, so the bias divisor stays 1.0. <!-- impl: astrometricslib.pipelines.stacking.odd_even_bias.measure_odd_even_bias -->
- **Verdict:** Not judged.
- **Limits:** One target and one night; the injection is one synthetic field of 900 by 900 pixels. The difference cancels only structure that is the same in both halves. A change that differs between them (a sky gradient that moves, seeing that changes, a moving object) stays in it; the alternating split puts a slow change in both halves, and the mask keeps the apertures 13 px from the stars, so the stars' own residuals are mostly out. The shared frame is in both halves, so the halves are not fully independent, which F accounts for under equal frame noise. The implied noise from the variance factor F assumes equal noise in every frame; the version with R lets the frames differ in sky and read noise but uses the model of [STK-38](#stk-38), so it is only as good as that model, and it was tested on synthetic frames of unequal sky only, not on frames of different length. The weights of a half are Siril's star-width weights rebuilt, and are not stored as measurements when they cannot be rebuilt (then the counts, the factor and the implied noise are missing, and the noise rows remain). It does not include noise that the frames share (the noise of the master dark, bias and flat is the same in both halves and cancels). A target with a library stack of an older code version, or without the recorded reference frame or noise sums, is not measured, with the reason; no other number takes the place. The model ratio applies each frame's folding scale `k_i` squared (#134, design estimate; unit tests only, no real folded target measured); the scale is read from the half stack that holds the frame.
- **To tune for your setup:** Run the job on a target with a deep or crowded field and read the difference next to the empty-aperture noise. If the difference is close to the model and the empty-aperture noise is far above it, the excess is shared structure. If they are close to each other and both above the model, the excess is random noise the model leaves out.
- **Regenerate with:** The call in the procedure.
- **Guarded by tests:** `astrometricslib/pipelines/stacking/test/test_odd_even_difference_noise.py` checks the split (disjoint, alternating in time, only the reference frame shared, odd counts), the formulas (half the difference for equal halves, the shared frame's effect, the variance ratio R, no value from a missing weight), a synthetic field in which the difference recovers the injected noise where the plain noise does not, the injection of the implied-noise formulas on frames of unequal noise and weight, the nine rows on the library stack's subject (with the reference flux and the shared frame's two shares, from which F is rebuilt), that the library stack's reference is handed to both halves (a stacker that would pick its own first frame is told which one to use, and a stacker that ignores it is refused), the deletion of the halves after success and after a stacker failure, that a running library stack of the target stops the job with a `ConflictError`, the zero-edge mask (an aperture or ring holding an uncovered pixel gives no sum, in either half), and each refusal (spectral, too few frames, no recorded reference, no noise sums or apertures, other apertures, halves on different references, a stacker failure) storing not-measured rows with a reason. `astrometricslib/api/test/test_subset_stack_api.py` checks the job through `ProcessingPipelines` (with and without a job record, and inside the growth job), `astrometricslib/_internal/drivers/siril/test/test_siril_frame_filter_placement.py` checks the `setref` command, and `backend/tests/test_quality_measurement_service.py` the RPCs. The real-data run has no test.
- **Raw record:** None kept in the repository. The scripts and their output are in the session's scratch folder (`science/halfdiff/`); the rows were stored in the quality store of the copy.

### STK-43

**Rotation of each frame about the registration reference**

- **Claim:** The rotation angle of the polar decomposition of the transform Siril fits for each frame, read from its registration table, agrees with an angle fitted independently from the matched stars to 0.0005 degrees (rms), and the angle drifts steadily through a night. Whether the drift tracks the polar-alignment error is not known.
- **Settings it supports:** None. This entry sets no tuned value.
- **Status:** Partly measured. One night, 61 frames; the one known polar-alignment error is that same night, which is not enough to check a conversion.
- **Data you need:** A stacking run in which Siril registered the frames with its transform (not a sequence already registered), and for the conversion, nights with a known polar-alignment error and the direction of the error.
- **Procedure:**
  1. Stack the frames. The record step stores a row for each frame: `stacking.frame_registration_rotation_deg`, in the frame's own subject.
  2. Read the rows with the frame times (the `timestamp` of each frame record, joined by the subject id), fit a straight line, and compare the angle with the one fitted from the stars.

  ```python
  from astrometricslib import Astrometrics

  astro = Astrometrics()
  rows = astro.quality.records.query(
      metric="stacking.frame_registration_rotation_deg", target=astro.targets.get("M 57")
  )
  for row in rows:
      print(row.subject.subject_id, row.subject.observing_night_id, row.value, row.status.value)
  ```

  `field_rotation_measurements` <!-- impl: astrometricslib.pipelines.stacking.post_processing.field_rotation.field_rotation_measurements --> builds the rows from the registration table that `parse_seq_file` <!-- impl: astrometricslib._internal.drivers.siril.core.output_parsing.parse_seq_file --> reads, and `rotation_from_homography` <!-- impl: astrometricslib.pipelines.stacking.post_processing.field_rotation.rotation_from_homography --> takes the angle out of each transform. `record_stacking_quality` stores the rows in their own call, after the stack's rows, so a failure while building or storing them cannot undo the stack's rows.
- **Acceptance criterion:** Not recorded. A conversion to a polar-alignment error needs several nights with known errors and directions.
- **What to look at:** The rows against time within a night: a steady slope is a drift of the field. A jump is a meridian flip or a re-centering. The reference frame reads 0 by construction.
- **Our result:** 2026-10-23, M 57, night of 2026-10-03 to 04, 61 frames over 1.20 hours (ASI533MM Pro), registered by Siril to frame 39 of the sequence. The angle ran from -0.0075 to +0.0092 degrees. A straight line against the frame times (DATE-OBS) gave +0.01221 degrees per hour (residual rms 0.00122 degrees); the angle rose from the first frame to the last without a jump. The scale ran from 0.99996 to 1.00017.

  Which angle: the first version of this entry used `atan2(h10, h00)`; the stored angle is now the rotation of the polar decomposition of the 2 x 2 part, `atan2(h10 - h01, h00 + h11)`, which a small shear in the fit does not move. On these frames the two differ by a mean of -0.00015 degrees, an rms of 0.00057 degrees and at most 0.0018 degrees (the transforms' off-diagonal sum is under 3e-5). The slope was +0.01153 degrees per hour with `atan2(h10, h00)`.

  An independent angle: the reference frame's 60 brightest stars were moved onto each frame by Siril's transform, matched to the detected stars (all 60 matched in the frames tested), and the rotation that best turns the frame's stars into the reference's was fitted. Against the polar angle the difference had a mean of -0.00001 degrees, an rms of 0.00050 degrees and a largest size of 0.0018 degrees (the `atan2(h10, h00)` angle gave 0.00067 and 0.0021); the formal error of the star-based angle had a median of 0.00054 degrees. Its straight-line slope was +0.01191 degrees per hour. The drift (0.017 degrees over the night) is therefore about 30 times the precision of one angle.

  Sign: the angle is `atan2(h10, h00)` of the transform that moves the frame onto the reference, in Siril's coordinates (x along the columns, y counted up from the last row of the array: y = height - 1 - row). It was confirmed on these frames: with that axis and the inverse transform, all 60 reference stars land within 2.5 px of a detected star in every frame tested. A positive angle turns the frame's x axis toward +y, which is counterclockwise when the array is drawn with its first row at the top. The frame's orientation relative to the reference is the opposite sign.

  The one polar-alignment error the observatory holds is 34 arcminutes 25 arcseconds, from the Ekos log of 2026-10-03, the same night. The data point is recorded here beside the drift: +0.0115 degrees per hour at the declination of M 57 (33 degrees), against a polar-alignment error of 0.574 degrees. No conversion is made (it belongs to `wayfindinglib`), and one night with no direction for the error is insufficient evidence.

  The sign and the wrap. The angle lies in (-180, 180] degrees. A meridian flip turns the field by about 180 degrees, so the stored series jumps by about 360 degrees at the wrap; a reader unwraps it before fitting a drift. The night above has no flip.

  What a row says about itself. The reason of a measured row names the registration reference frame and the image parity (the sign of the determinant of the CD matrix of the stack's plate solution, or unknown when the stack header has none; the scratch stack's is unknown). The angle depends on which frame is the reference, so values compare only within one run (`run_id`): a restack that picks another reference changes them. The frame's time is the frame header's DATE-OBS (DATE when there is none), the start of the exposure by the FITS convention; the row holds no time and the reader joins it by the subject id.

  To repeat: `science/s3/evidence_rotation_polar.py` and `science/s3/real_rotation_polar.py` in the session's scratch folder, or the call in the procedure.
- **Verdict:** Not judged.
- **Limits:** One night and one camera. The row holds no uncertainty (Siril saves none); the precision above is from this night only. A sequence already registered, a spectral stack (shift only), a frame Siril dropped or never read, and a transform that mirrors the image give not-measured rows with the reason. A restack with the same frames gives a new row, so a reader takes the latest run, and compares angles only within one run.  The frame's time is not in the row.
- **To tune for your setup:** None.
- **Regenerate with:** The call in the procedure.
- **Guarded by tests:** `astrometricslib/pipelines/stacking/test/post_processing/test_frame_rotation.py` checks the rows, the polar angle against a stretch, the wrap, the parity, the not-measured cases (including a frame missing from Siril's table), the shared frame subject and that `record_stacking_quality` stores the rows in their own call.
- **Raw record:** None kept.

### STK-44

**Registration step and pointing drift of a run**

- **Claim:** The distance between the pointings of two exposures taken one after the other, read from the transform Siril fits for each frame (the transform's shift at the middle of the image), separates the ZWO runs with a median step of 1.2 to 2.5 px (M 27, NGC 2244 on 2026-01-17, NGC 2903, NGC 4438, Mirach), consistent with a dither at nearly every exposure, from the rest (0.25 to 0.71 px). A small median does not mean a run was not dithered. Three runs with medians of 0.31 to 0.50 px (M 57, M 52 and NGC 7331) were dithered once every 10 exposures: the median step is the drift step, and the dither shows only in the jump count (`stacking.registration_step_jump_count`) and, independently, in the capture times, where each jump comes with an exposure gap about 40 s longer than usual. A median step below one pixel is a slow drift plus the pointing jitter between exposures and the noise of Siril's fit. Whether a given step is enough to average a sensor pattern out is not known.
- **Settings it supports:** None. The 50 px limit above which a step is left out as degenerate (`MAXIMUM_PLAUSIBLE_STEP_PX`), the 10% share of degenerate pairs and the 50% share of identity transforms above which the step rows are not measured (`MAXIMUM_DEGENERATE_SHARE`, `MAXIMUM_IDENTITY_SHARE`), and the 5 robust deviations that make a step a jump (`STEP_JUMP_SIGMAS`) are reasoned choices with the survey below behind them, not tuned values that change a result.
- **Status:** Partly measured. The stored shifts of 40 targets (those with five or more frames of one camera) were read with the production code, and the production code was run on the registration of the M 57 half stacks. A dither every 10 exposures was checked against the capture times in three runs. No second, independent measure of the pointing exists (the Ekos logs that exist on disk, 17 analyze files from 2023 and 2024, are from the Nikon era, hold no dither event and cover none of the ZWO nights), and no field has a dithered and an undithered night on the same night.
- **Data you need:** Frames registered by Siril with its transform (not a sequence already registered, and not a stack that joins several exposure groups), with capture times in the frame records. For the comparison of dithered with undithered runs: two runs of one field on one night, one with dithering and one without. The observatory holds none (see the result).
- **Procedure:**
  1. Stack the frames. The record step reads Siril's registration once into a registration record (`registration_record.py`) and stores eight rows on the stack: `stacking.registration_step_median_px`, `stacking.registration_step_mad_px`, `stacking.registration_step_jump_count`, `stacking.registration_step_degenerate_count`, `stacking.registration_step_after_drift_median_px`, `stacking.registration_drift_rate_px_per_hour`, `stacking.registration_drift_direction_deg` and `stacking.registration_drift_extent_px`. The number of pairs used is the sample count of the median row. Each measured row names, in its reason, whether the pointing was taken at the middle of the image or at the corner (the image size was unknown), the number of frames, and the pairs used and left out. A spectral stack is registered by shift only; its rows are made the same way and say so.
  2. Read the rows.

  ```python
  from astrometricslib import Astrometrics

  astro = Astrometrics()
  for name in (
      "stacking.registration_step_median_px",
      "stacking.registration_step_mad_px",
      "stacking.registration_step_jump_count",
      "stacking.registration_step_degenerate_count",
      "stacking.registration_step_after_drift_median_px",
      "stacking.registration_drift_rate_px_per_hour",
      "stacking.registration_drift_direction_deg",
      "stacking.registration_drift_extent_px",
  ):
      for row in astro.quality.records.query(metric=name, target=astro.targets.get("M 57")):
          print(name, row.value, row.uncertainty, row.sample_count, row.status.value, row.reason)
  ```

  `pointing_measurements` <!-- impl: astrometricslib.pipelines.stacking.post_processing.registration_shifts.pointing_measurements --> builds the rows from the registration record of the run. `shifts_from_registration` <!-- impl: astrometricslib.pipelines.stacking.post_processing.registration_shifts.shifts_from_registration --> takes each frame's pointing from its transform, `fit_nights` <!-- impl: astrometricslib.pipelines.stacking.post_processing.registration_shifts.fit_nights --> fits each night once, `step_summary` <!-- impl: astrometricslib.pipelines.stacking.post_processing.registration_shifts.step_summary --> gives the steps, and `drift_summary` <!-- impl: astrometricslib.pipelines.stacking.post_processing.registration_shifts.drift_summary --> the drift. `frame_geometry_measurements` <!-- impl: astrometricslib.pipelines.stacking.post_processing.record_quality.frame_geometry_measurements --> reads the registration once and builds both the frames' rotation and these rows from it; `record_stacking_quality` stores the rotation rows and the pointing rows in a call each, after the stack's rows, so a failure in one leaves the others. The stored shifts of every run in the library database are listed by `evidence_steps_v2.py` in the session's scratch folder (`science/s4/`).

  Definitions. The pointing of a frame is where its transform puts the middle of the image, in pixels, compared with the registration reference frame. (Siril's matrix writes the shift of the image corner; with a turn of 0.01 degree the corner moves 0.26 px more than the middle, and that part is no pointing change.) The step is the distance between the pointings of neighboring exposures of one observing night. A step across two nights, and a step longer than 50 px, are left out and counted. The step after the drift is taken out uses a straight line fitted to each night's pointings (the Theil-Sen line decides which frames are more than 50 px off it, then a least-squares line is fitted to the rest; a night of more than 448 frames uses a fixed random sample of 100,000 pairs for the slope). The drift rate is the length of that line's slope; the axis is its direction (0 to 180 degrees from the column axis toward the row axis, rows counted downward), found only on nights whose drift is at least 3 times the error of its slope, and only when the nights' axes agree (the length of the mean at twice the angle is at least 0.5). The length of a slope is never below zero, so a rate within 3 errors of zero is biased upward (about 1.25 errors for no drift); its row says so.

  The jump count. A step is a jump when it is larger than the median step plus 5 robust deviations of the steps (1.4826 times the median absolute deviation, but at least 0.1 px, so a pure drift with a spread near zero does not count every step above its median). The 90th percentile of the steps was tried first and does not see a dither every 10 exposures: one step in ten is at its edge. A simulation of 200 runs of 60 frames of independent jitter of 0.3 px plus a drift gave 2 false jumps in 11,800 steps (about one run in a hundred, because the spread is taken from the run's own steps). The number of used pairs divided by the jump count is about the dither interval N.

  When the steps are refused. The step rows (all but the count of degenerate pairs, which stays as the evidence) are not measured when more than 10% of the pairs of one night have a step longer than 50 px, or when more than half of the frames have exactly the identity transform. A stack that joins several exposure groups has no one list of transforms (each group has its own reference) and all its rotation and pointing rows say so.
- **Acceptance criterion:** Not recorded. A threshold that calls a run dithered would need runs whose dithering is known from the capture log, and the observatory has none.
- **What to look at:** The jump count next to the median step. A median below one pixel with no jumps is pointing jitter and drift without a dither. A median below one pixel with jumps every N frames is a dither every N frames, and the capture times (a gap longer than the exposure cadence at each jump) confirm it. A median above one pixel was dithered at nearly every frame or was disturbed (a re-center, a flip, a guiding upset); the spread (`mad`) and the count of left-out pairs show which. A single jump is an upset, not a dither.
- **Our result:** 2026-10-23 and 24, the library database copy, every run with stored registration shifts and capture times (one stack per target and camera, and each observing night alone; `science/s4/evidence_steps_v2.py`). `Jumps` is the jump count over the pairs used. `After` is the median step after each night's drift line is taken out.

  | Run (ZWO ASI 533MM Pro) | Frames | Median step (px) | MAD (px) | Jumps / pairs | After drift (px) | Drift (px per hour) | Axis (deg) |
  | --- | --- | --- | --- | --- | --- | --- | --- |
  | M 57 2026-10-03 (stored shifts) | 61 | 0.45 | 0.22 | 8 / 60 | 0.44 | 5.7 | 43.4 |
  | M 52 | 52 | 0.31 | 0.15 | 5 / 50 | 0.34 | 4.4 | 89.5 |
  | NGC 7331 | 123 | 0.50 | 0.27 | 14 / 120 | 0.47 | 5.5 | 27.1 |
  | NGC 1893 | 49 | 0.35 | 0.19 | 4 / 48 | 0.26 | 7.8 | 151.0 |
  | M 81 2026-01-16 | 30 | 0.25 | 0.07 | 2 / 29 | 0.20 | 6.6 | 90.4 |
  | M 81 2026-01-14 | 9 | 0.33 | 0.05 | 0 / 8 | 0.20 | 3.4 | 149.8 |
  | M 101 2026-05-01 | 9 | 0.29 | 0.09 | 0 / 8 | 0.28 | 1.8 | 114.5 |
  | M 45 2026-01-14 | 14 | 0.65 | 0.14 | 0 / 13 | 0.32 | 7.1 | 163.7 |
  | NGC 2244 2026-01-14 | 6 | 0.38 | 0.08 | 0 / 5 | 0.41 | 4.9 | 144.4 |
  | NGC 2244 2026-01-17 | 18 | 1.28 | 0.48 | 2 / 17 | 0.77 | 12.7 | 145.9 |
  | M 27 2026-09-23 | 30 | 1.48 | 0.62 | 4 / 28 | 1.20 | 64.8 | 132.3 |
  | M 27 2026-09-24 | 33 | 2.47 | 0.96 | 2 / 32 | 1.79 | 120.6 | 134.9 |
  | NGC 2903 | 17 | 1.26 | 0.39 | 1 / 16 | 0.81 | 10.6 | 134.7 |
  | NGC 4438 | 11 | 1.27 | 0.10 | 1 / 10 | 0.64 | 11.0 | 139.6 |
  | Mirach | 40 | 1.23 | 0.70 | 0 / 39 | 1.30 | 48.5 | 90.4 |
  | NGC 2403 | 35 | 0.60 | 0.40 | 2 / 34 | 0.52 | 8.6 | 5.0 |
  | Deneb, Schedar, Mirfak, Albireo, Vega, M 13 2026-05-23 | 20 to 46 | 0.42 to 0.71 | 0.16 to 0.35 | 0 to 2 | 0.40 to 0.67 | 6 to 70 | |
  | M 42, Navi, M 101 (all nights) | 13 to 80 | 0.34 to 0.36 | 0.15 to 0.20 | 0 to 1 | 0.28 to 0.36 | 2 to 18 | |

  The median step separates the runs with a median of 1.2 px or more (consistent with a dither at nearly every exposure) from the others. It does not separate the others into dithered and undithered. In three runs the jump count and the capture times agree on a dither every 10 exposures: in NGC 7331 (frames 11, 21, 31 and 41, with exposure gaps of 158 to 173 s against the cadence of 123 s), M 52 (frames 16, 26, 36 and 46, gaps of 159 to 163 s against 123 s) and M 57 (below). In the other runs the jumps are single (a re-center, a flip or a guiding upset: NGC 1893, whose five jumps include an out-and-back excursion of 12.8 px at frames 25 and 26, and the several jumps of NGC 7331 away from its 10-frame pattern) or absent. Whether the dither is Ekos's own setting could not be checked: no Ekos log of a ZWO night is on disk.

  The Moon (median 1.34 px) is moving on the sky and is not a dither. The Nikon DSLR groups are not comparable. Of the 19 groups with enough frames, 5 are refused over all their nights: NGC 1499 (60 of its 81 frames have exactly the identity transform) and four with a large share of degenerate pairs (M 31 25%, IC 1805 18%, NGC 6823 18% and Algol 44%). Single nights are refused too: six of M 31's, all three of IC 1805's, NGC 7000 on 2023-12-13 and NGC 7023 on 2023-10-14. The other groups keep their step rows (for example NGC 7000 with 6% degenerate pairs over its two nights and NGC 7023 with 2%), with medians from 0.3 to 9 px that for most follow the drift of an unguided mount. The limit of 10% is a coin toss near itself: NGC 7000 on 2023-12-13 has 5 degenerate pairs of 49 (10.2%) and is refused, and the Moon's 9.6% passes. Among the ZWO nights only M 27 on 2026-10-02 (3 of 18 pairs, a night for which Siril named no single reference) and the six-frame M 13 night of 2026-01-10 (1 of 5) are refused. The first survey found shifts of 5,000 to 7,400 px in some DSLR groups.

  Across-night candidates of one field (they are confounded by every other difference between the nights, and none has both nights long enough for the half-stack pattern measurement of [STK-45](#stk-45), which needs eight frames in a half): M 81 (0.25 and 0.33 px on 2026-01-14 and 16, 1.32 px on 2026-01-17, 6 frames), NGC 2244 (0.38 px, 6 frames, against 1.28 px, 18 frames) and M 101 (0.29 px on 2026-05-01; the night of 2026-01-10 has 4 frames, too few for a step). **There is no pair of a dithered and an undithered run of one field on one night.**

  M 57 on the night of 2026-10-03, with the production code on the registration of its two half stacks (the run behind STK-45; the reference frame is M_57_Light_Luminance_050, the frame of the heaviest weight): 61 frames over 1.20 hours; the median step 0.455 px (spread 0.168, none left out), 5 jumps in 60 pairs (the threshold is 1.70 px), the step after the drift 0.452 px, and the drift 12.9 +- 0.6 px per hour along 37.6 degrees with the pointings ranging over 12.7 px along that axis. The jumps are frames 11, 21, 31, 41 and 51 (steps of 3.8, 4.3, 5.8, 2.7 and 3.1 px, each after an exposure gap of 99 to 174 s against the cadence of 63 s) and a 1.08 px step at frame 22: this night was dithered every 10 exposures, which its median step cannot show. The frame-to-frame jitter (0.45 px, about 0.27 px in each coordinate) is as large as the median step. The stored shifts of the library stack's own registration give a different picture of the same night: the same median (0.45 px) but 8 jumps in 60 pairs (single-frame excursions at frames 3 and 4 and a jump at frame 16 that the half-stack registration does not have), a drift of 5.7 px per hour along 43.4 degrees, and a range of 11.9 px; the registration of the library stack and of the half stacks (a different reference frame, and halves registered apart) differ by more than the fit noise in the slope, which is not understood. The pattern measurement of STK-45 uses the half stacks' registration.

  The stored shifts the survey used (`registrationDxPx`, `registrationDyPx` in the frame records) are the corner shifts. For the steps this makes no difference (the turn changes by about 1e-4 degree between neighboring frames, 2e-4 px at the corner), and the table above agrees with the first survey to two decimals where the two overlap.

  To repeat: `science/s4/evidence_steps_v2.py` (the stored shifts of every run), `science/s4/step_sequence.py` (the step and the exposure gap of each pair of one run, for example `"M 57" 2026-10-03 ZWO`) and `science/s4/real_m57_job_v2.py` (M 57 from the half stacks' registration, with the production rows) in the session's scratch folder, or the call in the procedure.
- **Verdict:** Not judged.
- **Limits:** The pointing comes from Siril's fit; it has no stated error, and the jitter and the fit noise cannot be told apart. A step measures a distance, not a cause: a dither, a re-center and a guiding upset look alike, and the capture-time gap is the only second cue. A single jump is not told from an upset; a dither is recognized by three or more jumps at regular intervals. The drift line is straight; a curved drift, or dithers that walk the pointing (M 57 moves in steps of 3 to 6 px that do not average out), leave their steps in the line's residuals and widen the rate's error; the rate and the extent of a dithered run therefore include the dither. The rate is the length of a slope and is biased upward when it is not several times its error. The axis needs one night with a drift of 3 errors; runs dithered at nearly every frame have no axis, by design. A sequence already registered, a frame Siril dropped or never read, a transform that does not map the image to the plane, a stack of several exposure groups and a run whose transforms are not pointings give not-measured rows with the reason. The rules that refuse a run are a reasoned limit near which a decision is a coin toss. The pointing rows of a spectral stack (registered by shift only) are tested on synthetic records and have not been run on a real spectral stack. A stack made before the registration record existed has none and its rows are made at the next stacking run: the backfill script does not fill them (a stored summary holds no registration and a backfill invents no run).
- **To tune for your setup:** None. Tuner `stacking.registration_step_limit` sets the step limit at 5 times the longest stored jump threshold; `build/config/tune_parameters.py` runs it.
- **Regenerate with:** The call in the procedure.
- **Guarded by tests:** `astrometricslib/pipelines/stacking/test/post_processing/test_registration_shifts.py` checks the pointing at the middle of the image (a turn does not move it), the sign of the row shift, the dropped and untimed frames, the step of a drift and of a dither, a dither every 5 and every 12 frames in the jump count (and that the 90th percentile misses the second), no jumps for jitter and drift, the step after the drift, a degenerate step, the refusal of a run with many degenerate pairs and of one with mostly identity transforms (with the count kept), a step across two nights, the axis of a drift (and its independence of sign), a drift lost in noise and its warning, two nights along different axes and along one axis, a bad transform that must not tilt the line, the fits made once, the bounded sample of pairs for a long night, the eight rows with their reasons, the rows of a spectral stack, and a missing transform. `astrometricslib/pipelines/stacking/test/post_processing/test_frame_rotation.py` checks that the registration is read once for both row groups, that a failure in one group leaves the other, and the reason of a multi-group stack.
- **Raw record:** None kept in the repository. The scripts and their output are in the session's scratch folder (`science/s4/`).

### STK-45

**What two half stacks share at a few pixels, and whether a drift smears it**

- **Claim:** The covariance of the two half stacks' fine-scale residuals (Gaussian high-pass, sigma 3 px) in sky clear of flagged sources, less the registration reference frame's own random noise, is the variance of what the halves share at that scale. It is the part of any fixed pattern that stays coherent in both halves, plus faint sky structure that the mask does not flag; it is not a measurement of the sensor pattern, and it is not an upper limit of it either (a dither that gives every exposure its own pointing takes pattern out of the shared part). A sensor pattern is smeared along the pointing drift and sky structure is not, so the halves' correlation at a lag of 6 px along the drift minus the same across it separates the two. On a real stack (M 57) an injected white pixel-scale pattern, moved by each frame's real pointing, is recovered in variance within 13% (up to a variance equal to the stack's random variance) and is seen at 5 standard errors when it is that large. The M 57 halves show no white, pixel-scale pattern that moves with the pointing (excess -0.0006 +- 0.0015), at a sensitivity of about half the stack's random variance (3 standard errors). That is all the data support.
- **Settings it supports:** None. The filter width (3 px), the lag (6 px), the 10 px clearance and the tile size (64 px) are chosen in the code with their reasons and were not tuned.
- **Status:** Partly measured. One injection on one real pair of halves, and four real half-stack pairs of three fields (one night dithered every 10 exposures, one nearly undithered night too short in drift, two nights of a crowded field dithered at nearly every exposure; see [STK-44](#stk-44)). The reference-frame correction is a model (below). No field has both a dithered and an undithered night, so the effect of dithering is not measured.
- **Data you need:** A library stack of at least 16 light frames of one setting for the job; for the walking-noise rows, a drift of at least 12 px along one axis within a night. For the effect of dithering, a dithered and an undithered run of one field on one night, which the observatory does not hold (see [STK-44](#stk-44)).
- **Procedure:**
  1. Run the half-stack difference job ([STK-42](#stk-42)). It stacks the two halves and, from the same two files, stores eight more rows on the library stack: `stacking.half_shared_fine_scale_rms_stack_unit`, `stacking.half_shared_fine_scale_variance_ratio`, the three parts of the ratio (`stacking.half_shared_fine_scale_covariance_stack_unit_squared`, `stacking.half_fine_scale_difference_variance_stack_unit_squared` and `stacking.half_shared_fine_scale_reference_correction_stack_unit_squared`), `stacking.walking_noise_along_drift_correlation`, `stacking.walking_noise_across_drift_correlation` and `stacking.walking_noise_correlation_excess`.
  2. Read the rows and their errors.

  ```python
  from astrometricslib import Astrometrics

  astro = Astrometrics()
  result = astro.quality.stacks.record_odd_even_noise(astro.targets.get("M 57"))
  print(
      result.shared_fine_scale_variance_ratio,
      result.walking_noise_correlation_excess,
      result.walking_noise_correlation_excess_error,
  )
  for name in (
      "stacking.half_shared_fine_scale_rms_stack_unit",
      "stacking.half_shared_fine_scale_variance_ratio",
      "stacking.half_shared_fine_scale_covariance_stack_unit_squared",
      "stacking.half_fine_scale_difference_variance_stack_unit_squared",
      "stacking.half_shared_fine_scale_reference_correction_stack_unit_squared",
      "stacking.walking_noise_along_drift_correlation",
      "stacking.walking_noise_across_drift_correlation",
      "stacking.walking_noise_correlation_excess",
  ):
      for row in astro.quality.records.query(metric=name, target=astro.targets.get("M 57"), library_only=True):
          print(name, row.value, row.uncertainty, row.status.value, row.reason)
  ```

  `measure_half_pattern` <!-- impl: astrometricslib.pipelines.stacking.post_processing.half_pattern.measure_half_pattern --> does the measurement and `half_pattern_measurements` <!-- impl: astrometricslib.pipelines.stacking.post_processing.half_pattern.half_pattern_measurements --> builds the rows. The job reads each half stack once, as 32-bit (`read_stack_plane` <!-- impl: astrometricslib.pipelines.stacking.post_processing.stack_image.read_stack_plane -->), and gives the two planes to both the difference noise and the pattern. It takes the drift axis from the two half runs' registration records (`drift_of_runs` <!-- impl: astrometricslib.pipelines.stacking.post_processing.registration_shifts.drift_of_runs -->). A failure of the pattern step is logged and stored as a reason, and a failure while building its rows leaves the nine rows of the difference; neither loses the difference noise.

  The estimator. Both halves are high-pass filtered (the image minus its 3 px Gaussian smoothing; the empty edge is filled with the median first). The sample is the pixels at least 10 px from every faint source that the stack's faint-source mask flags ([STK-36](#stk-36)) and at least 9 px from the empty edge. The covariance of the two residuals over the sample is c. The registration reference frame is in both halves; its random noise is shared and is taken out as sigma_f^2 a b, where a and b are its weight shares and sigma_f^2 = D / F is one frame's variance: D is the variance of the difference of the residuals and F is the variance factor of [STK-42](#stk-42). The shared variance is c - sigma_f^2 a b. The random variance of the whole library stack at the same scale is D / (F N), with N the library stack's effective frame count. The ratio of the two is stored, and the root of the shared variance when it is above zero. All three parts (c, D and sigma_f^2 a b) are stored with their errors, so the ratio can be rebuilt from them, F, N, a and b (rows of [STK-42](#stk-42) and the stack's own effective frame count). The sums are taken in tiles of 64 by 64 px, and 400 bootstrap resamples of the tiles (a fixed seed) give the errors. The ratio's error leaves out the uncertainty of F and of N, and so does every row's.

  The reference-frame correction is a model. It assumes that every frame has the noise of the average frame (that is what F and sigma_f^2 = D / F mean), and the reference is the frame with the heaviest weight in Siril's star-width weighting, so equal noise is the least likely to hold for it. On M 57 it is large: 0.47 in ratio units (it is N a b, whatever F is), 20% of the uncorrected ratio of 2.32. It would have to be wrong by 70% to move the ratio by its error of 0.33, and with the correction doubled the ratio would still be 1.37.

  The walking-noise rows. The second half is moved by a lag of 6 px along the drift axis and by the same across it (bilinear interpolation, both signs averaged); the product with the first half, summed over the sample pairs whose four interpolation neighbors are all in the sample, divided by the geometric mean of the halves' variances, is the correlation. The drift axis is the one of [STK-44](#stk-44), found from the two half runs' transforms; it needs a drift of three errors of its slope, and the pointings must cover at least 12 px along it (twice the lag), or the rows are not measured with the reason. A pattern fixed on the sensor and smeared by the drift is correlated along it to a lag of about its length, and the signal at the lag falls as about (1 - lag / extent) of the pointing range along the axis (0.53 for M 57's 12.7 px). Faint sky structure is not smeared and is correlated alike in both directions. Stars that are elongated along the drift (a trail from field rotation or a guiding drift) are also correlated more along it than across it, and add to the excess.
- **Acceptance criterion:** Not recorded. The injection below gives the strength at which the excess is seen, which is the only criterion the data support.
- **What to look at:** The excess with its error. An excess above 3 errors on a drifting run says a smeared pattern is present, or stars are elongated along the drift (look at the stack); the variance ratio next to it says how large. A ratio above zero with an excess near zero says the halves share structure that does not move with the drift (sky, or a pattern that does not move with the pointing). The correlations on their own are not a result; both are small and negative at 6 px because of the filter's side lobes. A ratio is read together with its correction: a ratio below its correction (here 0.47) is not distinguished from the reference frame's noise being mis-modeled.
- **Our result:** 2026-10-23 and 24, on scratch copies. The production job on the M 57 library stack (night of 2026-10-03, 61 frames of 60 s, dithered every 10 exposures by 2.7 to 5.8 px, ZWO ASI 533MM Pro, the private copy of [STK-42](#stk-42), 58 s for the whole job, peak memory of the process 800 MB) stored 17 rows; the eight of this entry are:

  | Quantity | M 57 value |
  | --- | --- |
  | Pixels in the sample | 3.20 million of 9.05 million (2,209 tiles) |
  | Covariance c of the halves | 7.38e-9 (+- 1.05e-9) stack units squared |
  | Variance of the difference D | 1.098e-8 (+- 1.3e-11); variance factor F 0.0845, library effective frame count N 40.78 |
  | Reference-frame correction D / F a b | 1.512e-9 (+- 1.8e-12), with a = 0.1075 and b = 0.1083 |
  | Shared variance of the halves c - D / F a b | 5.87e-9 (+- 1.05e-9) |
  | Random variance of the whole stack, D / (F N) | 3.19e-9 |
  | Ratio of the two | 1.84 (+- 0.33) |
  | Root of the shared variance | 7.7e-5 (+- 0.7e-5), 1.2% of the sky level 6.3e-3 |
  | Correlation along the drift (axis 37.6 degrees, pointings range over 12.7 px) | -0.0165 (+- 0.0014) |
  | Correlation across the drift | -0.0160 (+- 0.0018) |
  | Excess | -0.0006 (+- 0.0015) |

  The shared variance, the ratio and the correlations equal those of the earlier run of the same job (before the three parts were stored and the halves were read as 32-bit) to the digits shown, and the difference noise (1.0535756660888078e-3 stack units) is the same to the last digit: two 32-bit numbers this close subtract exactly. So the halves share a variance 1.8 times the library stack's own random variance at the scale of a few pixels, and none of it moves with the drift to within the error. The error of c (1.05e-9) is mostly the scatter of the sky structure over the tiles.

  Injection on the same two real halves. A white pattern (one value per detector pixel) was moved by each frame's real pointing shift (the 10-frame dithers and the drift of this night) and averaged over the frames of each half, then added to the half, with its size set as a multiple s of the library stack's random rms at this scale (5.6e-5). The recovered ratio is the real ratio plus the injected variance (s squared), and the excess rises with it:

  | Injected s | Injected variance ratio | Measured ratio | Excess (+- error) |
  | --- | --- | --- | --- |
  | 0 | 0 | 1.84 (+- 0.33) | -0.0006 (+- 0.0015) |
  | 0.1 | 0.01 | 1.85 | -0.0004 (+- 0.0015) |
  | 0.2 | 0.04 | 1.87 | -0.0001 (+- 0.0015) |
  | 0.5 | 0.25 | 2.06 | +0.0019 (+- 0.0015) |
  | 1.0 | 1.0 | 2.71 | +0.0078 (+- 0.0014) |
  | 2.0 | 4.0 | 5.12 | +0.0203 (+- 0.0013) |

  The measured ratio gains 0.22, 0.87 and 3.28 for injected variances of 0.25, 1 and 4 (12%, 13% and 18% low, the last inside the error of 0.3). The excess rises by 0.0083 to 0.0100 for each unit of injected variance ratio, and is seen at 5 errors at s = 1 and not at s = 0.5. So the walking test sees a white, pixel-scale pattern from an injected variance ratio of about 0.5 (3 errors, an excess of 0.0046). It calibrates the geometry of this one night (a 12.7 px range of dithers and drift, and a lag of 6 px); a different range or lag gives a different slope.

  What the null result means. The grain that the master flat is expected to leave is far below this sensitivity: the flat's noise is 0.119% of its level ([STK-39](#stk-39)), which is 7.5e-6 of M 57's sky level 6.28e-3, a variance of 5.6e-11, a ratio of 0.018 to the stack's random variance of 3.19e-9. That is about 25 times below the 0.5 that the walking test sees (the review board's rough estimate was 10 times). The null excess was therefore expected, and it does not show that the flat leaves no pattern. The supported statement is that the M 57 halves hold no white, pixel-scale pattern moving with the pointing at a variance of about half the stack's random variance or more. It is not "80% of the shared variance is sky": an earlier reading of this entry gave that figure, from an excess at 2 errors above its value read as a pattern of 0.3 to 0.4 of the random variance, and the injection does not support so exact a split. Not ruled out: a pattern wider than the 6 px lag (flat errors correlated over 10 px or more are correlated alike along and across at this lag), a pattern that does not move with the pointing (optics, a fixed ghost), and the reference-frame correction being wrong. The ratio of 1.84 therefore stays a measure of what the halves share, with sky structure as the likely main part (the other pairs below range from 0.2 to 4.3 with the field) and not an inference about the sensor.

  Other real pairs (stacked by `science/s4/pattern_run.py`: the whole night's frames first, to find Siril's own reference and the whole stack's effective frame count, then the two halves with that frame in both; the stacks were not written to the copy's stacks folder; the numbers were made before the three parts were stored and the halves were read as 32-bit, and the code is otherwise the same):

  | Night | Frames in halves | Median step (STK-44) | Drift axis range (px) | Shared variance / random variance | Excess (+- error) |
  | --- | --- | --- | --- | --- | --- |
  | M 81 2026-01-16, 60 s | 15, 16 | 0.20 px | 2.8 | 0.21 (+- 0.006) | not measured: the drift is shorter than 12 px |
  | M 27 2026-09-24, 60 s | 17, 17 | 2.43 px | 83.7 | 1.14 (+- 0.026) | -0.0002 (+- 0.0011) |
  | M 27 2026-09-23, 30 s | 24, 25 | 2.23 px | 93.5 | 4.30 (+- 0.22) | -0.0018 (+- 0.0013) |

  The shared variance of the halves ranges from 0.21 to 4.3 times the random variance with the field (a sparse field, a crowded Milky Way field) and not with the dithering: the two dithered M 27 nights differ by a factor of 4 from each other, and the dithered M 27 night with 33 frames has less than the M 57 night dithered every 10 exposures. The excess of both M 27 nights is zero within 1.4 errors. M 27 2026-10-02 (18 frames of 120 s) stacked as a whole night but Siril left no single reference frame, so no halves; NGC 2244 2026-01-17 has 11 frames of one exposure, too few for halves of 8. **There is no pair of a dithered and an undithered run of one field on one night, so this entry does not measure the effect of dithering.** The alternating split gives each pointing held for several exposures to both halves, so a dither every 10 exposures (M 57) leaves both halves the same set of pointings and does not reduce what they share; only a dither with a new pointing at every exposure (M 27) could.

  Memory and time of the pattern step. On synthetic stacks (shared sky structure and about 750 to 6,000 stars, independent noise; `science/s4/memory_time.py`, each size in its own process through the real-run script, with the library's imports counted: the process starts at 184 MB):

  | Stack | Planes | Peak after reading | Peak after the measurement | Read | Measurement |
  | --- | --- | --- | --- | --- | --- |
  | 3008 x 3008, one channel | 32-bit, 36 MB each | 288 MB | 608 MB | 0.0 s | 5.4 s |
  | 6000 x 4000, three channels (averaged) | 32-bit, 96 MB each | 917 MB | 1,307 MB | 0.4 s | 13.9 s |
  | 3008 x 3008, one channel | 64-bit, 72 MB each | 357 MB | 746 MB | 0.0 s | 5.4 s |
  | 6000 x 4000, three channels | 64-bit, 192 MB each | 1,374 MB | 1,673 MB | 0.6 s | 14.0 s |

  The measurement adds about ten copies of one plane's 32-bit size above the two planes (the faint-source mask and its distance map, the two filtered residuals, the lagged copy and the products), for example 608 MB = 184 MB for the process, 72 MB for the planes and about 350 MB of working arrays. The job on the M 57 library stack ran in 58 s with a peak of 800 MB for the process (without Siril, which runs apart). The half stacks of the job are read once as 32-bit, as the job passes them on; the figures are for the pattern step and the reads only, and an earlier version (64-bit planes read twice, an array of ones for each count) was not measured.

  To repeat: `science/s4/injection.py`, `science/s4/pattern_run.py` (arguments: target, night), `science/s4/real_m57_job_v2.py` and `science/s4/memory_time.py` (arguments: width, height, channels, precision) in the session's scratch folder, or the call in the procedure.
- **Verdict:** Not judged.
- **Limits:** The shared variance is the part of any fixed pattern that stays coherent in both halves plus faint sky, and it is dominated by sky structure on every field tried; it is not an upper limit of the sensor pattern. The excess is the only part that points to the sensor, and it needs a drift of 12 px or more along one axis within a night. Its sensitivity (a variance ratio of about 0.5 for a white pattern, on M 57's geometry) is 25 times above the grain a flat is expected to leave, so a null excess is expected and says little about the flat. Stars elongated along the drift add a positive excess, so a positive excess is not alone a sensor pattern. A pattern that does not move with the pointing (a fixed ghost, a pattern in the optics) is not smeared and would be counted with the sky. A pattern correlated over more than the 6 px lag is not told from sky. The equal-frame-noise model for the shared reference frame's noise is the one of [STK-42](#stk-42); the correction is not small (0.47 in ratio units, 20% of the uncorrected ratio on M 57), and the reference has the heaviest weight, so the model is weakest for it. The errors treat the 64 px tiles as independent; a smear 84 px long is longer than a tile, so the errors of a long drift are somewhat too small, and they leave out the uncertainty of F and N. Interpolating the second half at a non-integer lag smooths its residuals a little, the same for the two directions only on average. Nothing was tuned: the filter width, the lag and the clearance were chosen once, with reasons in the code. Spectral stacks are not measured (the job refuses them).
- **To tune for your setup:** None.
- **Regenerate with:** The call in the procedure.
- **Guarded by tests:** `astrometricslib/pipelines/stacking/test/post_processing/test_half_pattern.py` checks that noise alone shares nothing, that a shared pixel pattern is recovered in size, that a smeared pattern is more correlated along the drift than across for three drift directions (0, 90 and 37 degrees), that the wrong axis gives a negative excess, that smooth sky structure leaves the excess at zero, the removal of the shared frame's noise, that the stored parts rebuild the ratio, that pixels are counted from the mask, every not-measured case and the eight rows. `astrometricslib/pipelines/stacking/test/test_odd_even_difference_noise.py` checks that the job stores them, that each half is read once as 32-bit and shared, and that a failure while building the pattern rows leaves the nine difference rows.
- **Raw record:** None kept in the repository. The scripts and their output are in the session's scratch folder (`science/s4/`); the rows were stored in the quality store of the copy.

### STK-46

**Flat-to-light match: do the flats still show the lights' dust**

- **Claim:** The dust shadows of the mean of the raw flats can be compared with the dust in the raw lights, which the stacking step does not keep. The question is whether the flats' dust shadows still match the lights (dust moved, added or cleaned since the flats), not whether the camera turned: shadows about 300 pixels across at f/5.4 come from dust about 6 mm from the sensor, on the camera window, which turns with the sensor, so the metric cannot see the camera's rotation relative to the optics. On synthetic frames with shadows at the real depth (0.15 to 0.4%) and real noise, the search recovers a shift with a root-mean-square error of 1.1 pixel and a rotation of the shadow pattern with 0.19 degree, in all 64 trials. The placement is given only when the best score stands 3.1 null spreads above the same search at displaced placements, the 99th percentile of that statistic on 101 pairs with unrelated dust (false-alarm rate 1 in 101). Whether a low correlation means the flats should be retaken is not known.
- **Settings it supports:** None. The map scales and limits (cell of 8 pixels, band pass of 2 and 30 cells, 16 flats, 24 lights, a target disc of 25 cells, a sky of 10 times the read noise, shadow limits of 5 noise deviations, 0.15% and 25 cells, a placement limit of 3.1 null spreads, a method error of 1.1 pixel and 0.2 degree) are exploratory choices made on the M 57 night and are listed here only as what the numbers below used.
- **Status:** Partly measured. The method is checked on synthetic frames with a known answer at real depth and run on 15 real groups of one telescope with two cameras. No real group has a known displacement, so the real shifts and rotations are not checked.
- **Data you need:** A stack with its flat and bias frames in the calibration library, at least 8 raw light frames of the stack's size on disk, and a camera profile with the gain and read noise at the frames' gain, offset and binning (the bias level of the lights comes from the bias frames, because the profile holds none). Better, flats and lights taken on nights with a known change of the dust between them (a cleaning of the sensor window).
- **Procedure:**
  1. Stack the target. The staging step records the library files of the flats and biases it linked (`flat_frame_paths` and `bias_frame_paths` in the run's diagnostics). The record step stores ten rows on the stack, in a call of their own after the stack's rows and the frame geometry rows: `stacking.flat_dust_shadow_count` (a diagnostic), `stacking.flat_light_dust_correlation_at_zero_offset`, `stacking.flat_light_correlation_outside_shadows`, `stacking.flat_light_best_correlation`, `stacking.flat_light_best_shift_x_px`, `stacking.flat_light_best_shift_y_px`, `stacking.flat_light_best_rotation_deg`, `stacking.flat_light_displaced_correlation_std`, `stacking.flat_light_search_excess_sigmas` and `stacking.light_dust_split_half_correlation`. It samples only the frames that went into the stack. The progress report says the step reads up to 16 flat, 24 light and 5 bias frames again, and the log says how many.
  2. Read the rows and compare the best correlation with the search excess, the control correlation and the split-half value.
  3. To measure without a stack, give the flat, light and bias file paths and a `SkyRequirement` to `measure_flat_match`.

  ```python
  from astrometricslib import Astrometrics

  astro = Astrometrics()
  for name in ("stacking.flat_light_best_correlation", "stacking.flat_light_search_excess_sigmas"):
      for row in astro.quality.records.query(metric=name, target=astro.targets.get("M 57")):
          print(name, row.value, row.status.value)
  ```

  `measure_flat_match` <!-- impl: astrometricslib.pipelines.stacking.post_processing.flat_match.measure_flat_match --> builds both maps from the raw frames, `band_pass_dust_map` <!-- impl: astrometricslib.pipelines.stacking.post_processing.flat_match.band_pass_dust_map --> keeps the scale of a dust shadow, `count_dust_shadows` <!-- impl: astrometricslib.pipelines.stacking.post_processing.flat_match.count_dust_shadows --> counts the shadows in the flat map, `correlation_outside_shadows` <!-- impl: astrometricslib.pipelines.stacking.post_processing.flat_match.correlation_outside_shadows --> is the control, and `match_dust_maps` <!-- impl: astrometricslib.pipelines.stacking.post_processing.flat_match.match_dust_maps --> searches the shift and rotation and the displaced null. The staging step lists the flat and bias frames it used in its diagnostics, and `flat_match_rows` <!-- impl: astrometricslib.pipelines.stacking.post_processing.flat_match.flat_match_rows --> makes the rows. A time limit from the configuration (`flat_match_time_limit_seconds`, default 300) is checked before each frame is read; when it is reached the rows are not measured and the reason says how many frames were read.
- **Acceptance criterion:** Not recorded. A limit on the correlation that says "take or retake the flats" needs lights and flats from nights with a known change of the dust, and the observatory has none.
- **What to look at:** The best correlation against the search excess (a placement is given only above 3.1 null spreads); the control correlation with the shadows masked out, which shows whether the correlation comes from the shadows' cores; the split-half correlation, which is the highest repeatability the lights' map has; the shift and rotation together with their uncertainty; and the shadow count, which is a diagnostic and gates nothing.
- **Our result:** 2026-10-24, frames read from the library copy (local disk). The maps are built from raw frames, 8 x 8 pixel cells, with the bias level taken off the lights, a disc of 25 cells around the frame center set aside, a polynomial of degree 4 for the vignetting divided out and a band pass of 2 and 30 cells (16 and 240 pixels). On the M 57 flat the shadows are discs about 300 pixels across and 0.15 to 0.4% deep in the band-passed map; the flat map's noise is 0.003% and the light map's noise 0.03%.

  Injection at the real depth (a synthetic sensor of 2400 x 2400 pixels, soft discs of radius 100 to 170 pixels and depth 0.15 to 0.4%, a sky of 600 ADU above a bias of 100 ADU with 25 ADU of pixel noise, flats with 0.2% pixel noise, eight stars that jitter by 3 pixels between frames, 24 lights; eight random dust sets and eight displacements each, shifts to 130 pixels, rotations of the shadow pattern from -2 to +2.5 degrees). All 64 trials gave a placement (the smallest search excess was 6.1). The error of the shift along x had a median of 0.73 pixel, a 90th percentile of 1.65, a largest of 2.66 and a root-mean-square value of 1.06; along y, 0.50, 1.73, 2.94 and 0.98; the rotation, 0.18, 0.25, 0.39 and 0.19 degree. These are the errors the placement rows carry as the method error (1.1 pixel, 0.2 degree). The odd/even half-difference is one split pair that sees noise only (up to about 1.3 pixel); the stored uncertainty is the square root of the sum of its square and the square of the method error, and it is a bound, not a statistical 1σ. The earlier injection used shadows 10 times too deep (1.2 to 2.5%): it gave a median shift error of 0.8 pixel, but its uncertainty (0.01 to 0.34 pixel) was far below the error.

  The null of the placement. The search takes the best of 25 angles and 41 x 41 shifts, so a high score happens by chance. The same search is run with the lights' map moved by 60 cells in 8 directions, and the real best score is read as `stacking.flat_light_search_excess_sigmas`: its excess over the mean of those 8 best scores in units of their sample standard deviation. Unrelated dust gave this statistic on 101 pairs: 56 synthetic pairs (the lights of one dust set against the flats of each of the other seven, at the real depth: mean -0.01, standard deviation 1.13, 95th percentile 1.8, 99th percentile 3.2, largest 3.29) and 45 real ones (each real group's lights against its flat map flipped up-down, left-right and turned a half turn: same shadows in other places; largest 2.76). The pooled 99th percentile is 3.05 (the second-largest value; the largest is 3.29), rounded up to 3.1, which is the placement limit (it replaces a limit of 5 chance spreads of another statistic, with no measurement behind it). At 3.1, 1 of the 101 unrelated pairs is above the limit, a measured false-alarm rate of 1.0% (a 95% interval from 0.03 to 5%). The 64 true pairs were all above 6.1. Scripts: `science/s6/injection2.py` (output `injection2.out`) and `science/s6/real_flat_match2.py` (output `real_flat_match3.out`) in the session's scratch folder.

  Real data (the ASI 533MM Pro on the Apertura 75Q, flats of 2026-10-03, and the Nikon D5300 on the Apertura, flats of 2024-02-01). "r0" is the correlation with no shift or rotation, "outside" the same with the flat's shadows masked, "best" the correlation at the best placement, "excess" the search excess in null spreads, "split" the split-half correlation. A dash means the placement rows were not measured. The profile of the ASI 533MM holds a gain and read noise only for gain 0, offset 10, so the sky requirement was applied to the first two rows; for all the others the run used no requirement (the library would store these as not measured: see Limits). All 24 sampled lights passed in every group. The bias level came from the library's bias frames.

  | Lights | Flats | r0 | outside | best | excess | split | Placement (x px, y px, deg) |
  | --- | --- | --- | --- | --- | --- | --- | --- |
  | M 57 2026-10-03 (ASI) | same afternoon | 0.321 | 0.306 | 0.355 | 6.9 | 0.81 | -1.7, 2.3, -0.17 |
  | NGC 7331 2026-10-03 (ASI) | same afternoon | 0.606 | 0.528 | 0.627 | 9.5 | 0.37 | 0.6, -0.7, -0.10 |
  | M 81 2026-01-16 (ASI) | 8.5 months later | 0.434 | 0.412 | 0.479 | 7.0 | 0.86 | 0.1, 1.3, -0.30 |
  | NGC 2403 2026-02-22 (ASI) | 7.5 months later | 0.421 | 0.407 | 0.461 | 10.2 | 0.68 | 0.9, -0.2, -0.25 |
  | Mirach 2026-09-24 (ASI) | 9 days earlier | 0.538 | 0.470 | 0.557 | 6.5 | 0.48 | 1.7, 0.6, -0.17 |
  | Navi 2026-09-24 (ASI) | 9 days earlier | 0.124 | 0.097 | 0.172 | 2.6 | 0.22 | - |
  | M 81 2024-01-31 (Nikon) | next day | 0.832 | 0.806 | 0.839 | 2.7 | 0.96 | - |
  | NGC 2024 2024-01-31 (Nikon) | next day | 0.521 | 0.488 | 0.545 | 2.9 | 0.95 | - |
  | NGC 4438 2024-03-17 (Nikon) | 6 weeks later | 0.058 | 0.065 | 0.064 | 0.7 | 0.80 | - |
  | NGC 6888 2024-08-04 (Nikon) | 6 months later | 0.030 | 0.035 | 0.067 | 0.5 | 0.85 | - |
  | NGC 6992 2024-09-06 (Nikon) | 7 months later | 0.045 | 0.020 | 0.068 | 0.8 | 0.86 | - |
  | M 81 2023-05-13 (Nikon) | 9 months earlier | -0.040 | -0.008 | 0.041 | -0.4 | 0.66 | - |
  | NGC 7000 2023-12-13 (Nikkor) | 12 months later | 0.212 | 0.207 | 0.230 | 1.1 | 0.96 | - |
  | NGC 1499 2023-12-15 (Nikkor) | 12 months later | 0.367 | 0.359 | 0.367 | 2.4 | 0.41 | - |
  | NGC 7023 2023-10-08 (Nikkor) | 11 months later | 0.405 | 0.396 | 0.415 | 3.2 | 0.65 | -2.0, -6.4, 0.13 |

  The flat shadow count was 9 for every ASI group (14 for the Nikon, 6 for the Nikkor). Where a placement was given, its uncertainty (the half-difference of the odd and even placements combined with the method error) was 1.1 to 2.6 pixels along each axis and 0.20 to 0.33 degree. The five ASI groups with a placement lie within 2.3 pixels and 0.30 degree of zero, which is within about twice the method error (1.1 pixel, 0.2 degree), so they show no movement of the shadow pattern between the flats of 2026-10-03 and the nights from 2026-01 to 2026-10. Navi (2026-09-24) is the group to look at: its correlation with the flats is low (0.12, excess 2.6) and its light map is less repeatable (split-half 0.22). Before the changes of this review (no bias subtraction, no target disc, a limit of 5 chance spreads of the zero-rotation search) it read r0 0.14, best 0.19 and split-half 0.46; the bias level, the disc around the star at the field's center and the new null changed its light map, and the cause of the low value is not established (the star is bright and sits where the disc now sets cells aside). Mirach, which had no placement (4.5 chance spreads of a limit of 5), now has one (6.5 null spreads, 1.7 and 0.6 pixel) because the bias subtraction deepens its shadows (r0 0.36 before, 0.54 now). The M 81 and NGC 2403 correlations rose by 0.04 to 0.07 for the same reason.

  The Nikon: a high correlation is not a dust match. M 81 and NGC 2024 of 2024-01-31 (the day after the flats) have r0 0.83 and 0.52, but their control with the shadows masked is 0.81 and 0.49, the flat map flipped up-down scores 0.81 and 0.55 in the search with the same lights, and their search excess (2.7 and 2.9) is under the limit. The correlation is carried by large structure shared by the flat and the lights (probably a vignetting leftover that is nearly symmetric), not by the shadows' cores; the cause was not examined further. This is the case the control was added for. The Nikon lights of six weeks later or after give -0.04 to 0.06 with no placement and the Nikkor lights 0.2 to 0.4. NGC 7023 (Nikkor, 3.2 null spreads, 11 months after the flats) is the one real group not on the ASI above the limit, and it gives a placement of -2.0 and -6.4 pixels. With 15 groups the chance of at least one false alarm at a rate of 1% is 14%, so this is not evidence of a match.

  Cost: on the local disk, reading 16 flats, 24 lights and 5 bias frames and measuring took 10 to 18 seconds for the ASI frames of 3008 x 3008 pixels and 30 to 34 seconds for 6000 x 4000 Nikon frames (64 seconds with a cold disk cache), which includes the 8 displaced searches and the odd/even searches. The process peaked at 520 MB (ASI) and 980 MB (Nikon). These frames are in the library copy on the local disk, not on the rclone mount (the mount at `/home/michael/drive` holds only a folder of deleted library files), so the time on the real storage tier is not measured. The reading is the part that depends on storage, and the time limit (300 s by default) bounds it.

  To repeat: `science/s6/real_flat_match2.py` and `science/s6/injection2.py` in the session's scratch folder, or the call in the procedure.
- **Verdict:** Not judged. Insufficient evidence: no group has a known displacement, so the real shifts and rotations are not checked, and no group has a known case of flats that should be retaken. The review date of the exploratory metrics is 2027-04-30.
- **Limits:** The shadow count depends on its limits (0.15%, 25 cells, 5 noise deviations): at 0.1% and 9 cells the M 57 flat gives 71. It gates nothing. The camera does not enter: the shadows sit on the camera window, so the shift and rotation are those of the shadow pattern on the sensor and say nothing about the camera's rotation relative to the optics. The placement limit comes from 101 unrelated pairs, so its own uncertainty is large (one pair more or less above it moves the false-alarm rate by 1 point); the 8 displaced searches give a sample standard deviation from 8 values. The control correlation leaves a faint halo around each shadow that the mask does not cover, so with deep dust it stays positive: read it against the value with the shadows. The bias level of the lights is subtracted and the flats' is not. A bias offset makes a shadow shallower by the fraction bias / (bias + signal): 0.4% of its depth in a flat of 28,000 ADU with a bias of 100 ADU (negligible), but 14% in lights of 600 ADU of sky with the same bias, which is probably why the earlier numbers without the subtraction were lower (not checked by a separate run). The bias level comes from the stack's bias frames; with none the rows are not measured (the camera profile holds no bias level). The sky requirement (10 times the read noise above the bias) needs the profile's gain and read noise at the frames' gain, offset and binning; the ASI 533MM's profile has them only for gain 0, offset 10, so for the other settings, and for the Nikon, which has none, the rows are stored as not measured. A disc of 25 cells (200 pixels, 6.4 arcminutes) around the frame center is set aside as the target; a larger target, or one off the center, can still reach the light map. Cell-level masks (this disc, the star masks) cannot reuse the stacking step's empty-aperture mask, which is made on the stack in stack pixels. The flats are read twice per stack (once for the flat assessment, once here). The chance spread of the zero-offset correlation is large for a few broad shadows (up to 0.25 on the Nikon). The rotation is least certain for shadows near the sensor center. The light map holds whatever repeats from frame to frame besides dust (the sensor's fixed pattern, stars too faint to find), so the correlation is below the split-half value even for a perfect flat. A spectral stack is not measured. Lights of a different size than the flat's, fewer than 8 usable lights, and a time limit reached give not-measured rows with the reason. Only the first usable frame's size is used. The placement search covers 160 pixels and 3 degrees (no half turn); a larger displacement puts the peak at the edge and the rows are not measured.
- **To tune for your setup:** None. If your dust shadows are much smaller or larger than 300 pixels, change the cell size and the band pass widths in `pipelines/stacking/post_processing/flat_match.py` and repeat the injection.
- **Regenerate with:** The call in the procedure.
- **Guarded by tests:** `astrometricslib/pipelines/stacking/test/post_processing/test_flat_match.py` checks the recovery of a known shift and rotation (both signs, a color mosaic), the unrelated-dust, half-turn and no-dust cases, the control correlation, the uncertainty in quadrature, the bias subtraction, the sky requirement and the frames it leaves out, the target disc, the time limit with a fake clock, the member list and its order, every not-measured case, the band pass against a vignetting that is not a polynomial, and that the record step stores the rows in their own call and stores no match row when the step fails. `astrometricslib/_internal/drivers/test/test_calibration_matching.py` checks that the staging step records the flat and bias files it linked.
- **Raw record:** None kept.

### STK-47

**Dark and bias frames cut off at zero**

- **Claim:** A dark or bias frame with 0.1% or more of its pixels at exactly zero has lost its noise, and the mean of a master built from such frames is biased. In the library the frames fall into two groups with nothing between: none have a zero pixel, or at least 72% do. Any limit in that gap separates them.
- **Settings it supports:**
  - code constant `ZERO_PIXEL_FRACTION_LIMIT` = 0.001 in `pipelines/stacking/pre_processing/calibration_assessment.py` (changing it means editing the code). Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.stacking.pre_processing.calibration_assessment.ZERO_PIXEL_FRACTION_LIMIT -->
- **Status:** Measured. The separation is a direct pixel count on every frame; where 0.1% sits inside the gap is a design choice that follows the offset test of 2026-10-02.
- **Data you need:** Dark and bias frames at several camera offsets, including offset 0 if you use it.
- **Procedure:**
  1. Measure every dark and bias frame.
  2. List the share of exactly-zero pixels per setting group, and check that no group has a share between 0 and the limit.

  ```python
  from astrometricslib import Astrometrics, CaptureSetting

  astro = Astrometrics()
  astro.calibration.frames.record()
  for health in astro.calibration.assess("bias", CaptureSetting(camera="ZWO ASI 533MM Pro")):
      print(health.row_key, health.status, health.summary)
      for check in health.checks:
          print("   ", check.name, check.status.value, check.measured_value, check.limit)
  ```

  `CalibrationFrames.record` measures and stores the frames, and `CalibrationCatalog.assess` judges each set from the stored rows. <!-- impl: astrometricslib.api.calibration.CalibrationFrames.record --> <!-- impl: astrometricslib.api.calibration.CalibrationCatalog.assess -->
- **Acceptance criterion:** No frame has a zero share between 0 and the limit, so the limit does not decide any frame.
- **What to look at:** `frame.zero_pixel_fraction` per frame, and the `dark_zero_pixel_fraction` and `bias_zero_pixel_fraction` checks of each set.
- **Our result:** Code: commit 07894ef1 (tip of `134-integration`). Data: the validation copy of the library: 2,367 dark and bias frames in 73 setting groups (291 biases, 2,076 darks; ZWO ASI 533MM Pro and Nikon D5300), every frame measured, 0 read errors, 2026-10-31. 38 of the 73 groups are cut off at zero: the ASI 533 sets at offset 0 (1 bias set and 37 dark sets, 1,398 frames), with 72% to 97% of their pixels at zero. The other 969 frames have no zero pixel at all, so the two groups do not overlap. 2,170 of the 5,888 lights (37%) are at offset 0 and can only use the clipped sets; 802 of them have sky at exactly 0 as well. No frame was viewed: the flags are pixel counts.
- **Verdict:** Not judged. The limit was chosen after seeing this library, and no held-out data exists.
- **Limits:** One camera of the two has clipped frames. The cure for the clipped sets is new frames at a non-zero offset; they cannot be repaired.
- **To tune for your setup:** Raise the limit only if your library has a frame with a few stray zero pixels that you want to accept.
- **Regenerate with:** `CalibrationFrames.record(force=True)` then `CalibrationCatalog.assess`.
- **Guarded by tests:** `astrometricslib/pipelines/stacking/test/test_calibration_assessment.py` and `astrometricslib/pipelines/shared/quality/test/test_calibration_frame_measurement.py`.
- **Raw record:** Kept outside the repository, in the validation folder of issue 134 under `calibration_checks/`: `frames.jsonl` (one line per frame), `groups.jsonl` (per setting group), `match.jsonl` and `flats.jsonl`.

### STK-48

**The bias level of a camera setting**

- **Claim:** The bias level of the ASI 533MM Pro at gain 0 follows the camera offset at 40 ADU per offset unit, less about 5 ADU, and is the same in different sessions. A bias set whose level differs from the level stored in the camera profile by more than two value steps was taken at another offset or was already calibrated.
- **Settings it supports:**
  - code constant `VALUE_STEP_ALLOWANCE` = 2 value steps in `pipelines/stacking/pre_processing/calibration_assessment.py` (changing it means editing the code). Relation: confirmed by. <!-- impl: astrometricslib.pipelines.stacking.pre_processing.calibration_assessment.VALUE_STEP_ALLOWANCE -->
  - config key `[Observatory.Camera.<name>] bias_levels` (the camera profile; the example config holds the measured levels). Relation: derived from this entry. <!-- impl: astrometricslib.models.camera_profile.CameraProfile.bias_level_for -->
- **Status:** Partly measured. The levels are measured on 20 frames per setting for the ASI 533 and 22 and 89 frames for the Nikon, and agree across sessions; the limit of two steps is untested on new frames.
- **Data you need:** At least 20 bias frames at each gain and offset you use.
- **Procedure:**
  1. Measure the bias frames.
  2. Compare each set's level with the profile's `bias_levels` entry.

  ```python
  from astrometricslib import Astrometrics, CaptureSetting

  astro = Astrometrics()
  astro.calibration.frames.record()
  for health in astro.calibration.assess("bias", CaptureSetting(camera="ZWO ASI 533MM Pro")):
      print(health.row_key, health.status, health.summary)
      for check in health.checks:
          print("   ", check.name, check.status.value, check.measured_value, check.limit)
  ```

  `CalibrationFrames.record` measures and stores the frames, and `CalibrationCatalog.assess` judges each set from the stored rows. <!-- impl: astrometricslib.api.calibration.CalibrationFrames.record --> <!-- impl: astrometricslib.api.calibration.CalibrationCatalog.assess -->
- **Acceptance criterion:** The set's level is within two value steps of the profile's value.
- **What to look at:** The `bias_level` check (its value is the distance in value steps) and `measurements['mean_level_adu']`.
- **Our result:** Code: commit 07894ef1 (tip of `134-integration`). ASI 533MM Pro, gain 0, 20 biases per setting: level 394.85 ADU at offset 10 (frame-to-frame spread 0.33), 794.83 at 20, 1194.86 at 30 and 1994.83 at 50; the level follows temperature by 0.075 ADU per degree (r = 0.994, n = 20), 0.75 ADU over 9.8 C, so no temperature limit is needed for biases ([STK-56](#stk-56)). Nikon D5300 (value step 2): 597.93 ADU at ISO 100 (22 biases) and 599.08 at ISO 800 (89 biases); two sessions 5 months apart gave 599.01 and 599.15. No offset between 0 and 10 was measured. The limit was chosen after seeing this library, and no held-out data exists.
- **Verdict:** Not judged. The limit was chosen after seeing this library, and no held-out data exists.
- **Limits:** A setting with no entry in the profile reports `not_checked`; no default is used. The Nikon has no offset setting, so its entries use offset 0.
- **To tune for your setup:** Measure your own camera's levels and add them to its `bias_levels` list; the config needs no other change.
- **Regenerate with:** `CalibrationFrames.record(force=True)` then `CalibrationCatalog.assess`.
- **Guarded by tests:** `astrometricslib/pipelines/stacking/test/test_calibration_assessment.py` and `astrometricslib/_internal/drivers/test/test_camera_profile_store.py`.
- **Raw record:** Kept outside the repository, in the validation folder of issue 134 under `calibration_checks/`: `frames.jsonl` (one line per frame), `groups.jsonl` (per setting group), `match.jsonl` and `flats.jsonl`.

### STK-49

**Noise as a check on bias and dark frames**

- **Claim:** The noise of a bias frame lies within 0.9 to 1.1 times the camera profile's read noise. A lower value means the frame is cut off at zero; a higher one means another gain or a fault. A dark's noise grows with exposure from hot pixels, so only the lower limit applies to it.
- **Settings it supports:**
  - code constant `NOISE_RATIO_LOW` = 0.9 in `pipelines/stacking/pre_processing/calibration_assessment.py` (changing it means editing the code). Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.stacking.pre_processing.calibration_assessment.NOISE_RATIO_LOW -->
  - code constant `NOISE_RATIO_HIGH` = 1.1 in `pipelines/stacking/pre_processing/calibration_assessment.py` (changing it means editing the code). Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.stacking.pre_processing.calibration_assessment.NOISE_RATIO_HIGH -->
- **Status:** Partly measured. The ratio was 0.99 to 1.00 at ASI 533 offsets 10 to 50; the width of the band is a design choice. The per-frame estimator replaces the pair estimator of the first measurement and has been checked on synthetic frames only.
- **Data you need:** Bias frames at an offset that is not cut off, and a camera profile with a measured read noise for the setting.
- **Procedure:**
  1. Measure the bias frames.
  2. Compare the median frame noise with the profile's read noise in ADU (read noise divided by gain).

  ```python
  from astrometricslib import Astrometrics, CaptureSetting

  astro = Astrometrics()
  astro.calibration.frames.record()
  for health in astro.calibration.assess("bias", CaptureSetting(camera="ZWO ASI 533MM Pro")):
      print(health.row_key, health.status, health.summary)
      for check in health.checks:
          print("   ", check.name, check.status.value, check.measured_value, check.limit)
  ```

  `CalibrationFrames.record` measures and stores the frames, and `CalibrationCatalog.assess` judges each set from the stored rows. <!-- impl: astrometricslib.api.calibration.CalibrationFrames.record --> <!-- impl: astrometricslib.api.calibration.CalibrationCatalog.assess -->
- **Acceptance criterion:** The ratio lies within 0.9 to 1.1.
- **What to look at:** The `bias_noise` and `dark_noise` checks (the value is the ratio) and `measurements['noise_adu']`.
- **Our result:** Code: commit 07894ef1 (tip of `134-integration`). ASI 533MM Pro, 20 biases per setting, pair noise from up to 9 pairs: 4.84 to 4.86 ADU RMS at offsets 10 to 50 (within 1% of the profile's 4.88 ADU) and 1.58 ADU at offset 0, where clipping removes the noise. Nikon D5300: 1.51 ADU at ISO 100 and 7.19 at ISO 800 (the profile holds no read noise for the Nikon, so its noise checks report `not_checked`). A dark's pair noise grew to 9 ADU at 120 s from flickering hot pixels. The stored metric `frame.neighbor_noise_adu` is the standard deviation of the difference of pixels two columns apart, divided by the square root of 2; on the first measurement's frames it read 4.83 ADU on ASI biases (a median-based version read 4.19, 13% low, because the sensor writes steps of 4 ADU) and 7.65 on Nikon ISO 800 (6% above the pair value). The limit was chosen after seeing this library, and no held-out data exists.
- **Verdict:** Not judged. The limit was chosen after seeing this library, and no held-out data exists.
- **Limits:** The neighbor estimator includes fixed column patterns that a pair of frames cancels; they are small on the ASI 533 and larger on the Nikon, where the check is not run.
- **To tune for your setup:** Measure the read noise of each setting you use with `CalibrationCatalog.measure_sensor_noise` and save it to the profile.
- **Regenerate with:** `CalibrationFrames.record(force=True)` then `CalibrationCatalog.assess`.
- **Guarded by tests:** `astrometricslib/pipelines/stacking/test/test_calibration_assessment.py`.
- **Raw record:** Kept outside the repository, in the validation folder of issue 134 under `calibration_checks/`: `frames.jsonl` (one line per frame), `groups.jsonl` (per setting group), `match.jsonl` and `flats.jsonl`.

### STK-50

**Light striking a dark frame**

- **Claim:** A light leak adds a smooth pattern to a dark frame, and the master dark then subtracts that pattern from every light. A dark whose large-scale pattern exceeds the bias frames' at the same setting by more than two value steps was struck by light.
- **Settings it supports:**
  - code constant `VALUE_STEP_ALLOWANCE` = 2 value steps in `pipelines/stacking/pre_processing/calibration_assessment.py` (changing it means editing the code). Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.stacking.pre_processing.calibration_assessment.VALUE_STEP_ALLOWANCE -->
- **Status:** Partly measured. 13 of 13 flagged frames were real on inspection, but misses are known and the limit is untested on new frames.
- **Data you need:** Bias and dark frames at the same setting, and one dark you know is struck by light as a positive control.
- **Procedure:**
  1. Measure the bias and dark frames.
  2. Look at the dark frames the `dark_light_leak` check names, and at some just below the limit.

  ```python
  from astrometricslib import Astrometrics, CaptureSetting

  astro = Astrometrics()
  astro.calibration.frames.record()
  for health in astro.calibration.assess("dark", CaptureSetting(camera="ZWO ASI 533MM Pro")):
      print(health.row_key, health.status, health.summary)
      for check in health.checks:
          print("   ", check.name, check.status.value, check.measured_value, check.limit)
  ```

  `CalibrationFrames.record` measures and stores the frames, and `CalibrationCatalog.assess` judges each set from the stored rows. <!-- impl: astrometricslib.api.calibration.CalibrationFrames.record --> <!-- impl: astrometricslib.api.calibration.CalibrationCatalog.assess -->
- **Acceptance criterion:** Every flagged frame shows a pattern a light leak would make, and a deliberately struck frame is flagged.
- **What to look at:** The `dark_light_leak` check (the value is the excess over the bias range in value steps) and `measurements['block_range_adu']`.
- **Our result:** Code: commit 07894ef1 (tip of `134-integration`). The check flagged 13 of 438 Nikon darks and 0 of 1,929 ZWO frames (the ZWO's largest range is 4 ADU, one step). I looked at all 13: one is a picture of a star field, one is 35% saturated, and 11 show a bright band with a hard edge across the upper half. They sit in four sets: ISO 800 at 180 s (8 of 43), 120 s (1 of 1) and 600 s (2 of 2), and ISO 100 at 300 s (2 of 20). No header shows it; all 13 are labeled as darks. The Nikon ISO 800 120 s set is one struck frame used as its whole master, matched to 176 lights in 8 targets. Of the 11 frames at range 8, 2 are weak leaks (one flagged, one missed by the ISO 800 limit) and 9 are clean; the clean ones show a sensor glow at the bottom and right edges, which sets how low the limit can go. Precision is 13 of 13 by eye (exact one-sided 95% lower bound 79%); recall is not known, because most frames at range 6 or below were not viewed. With imitated 3σ rejection a master changes by +1.0 ADU in the top half with the 8 struck 180 s frames (median) against +128 ADU for a plain mean; this was done in NumPy on every 16th pixel and has not been confirmed in Siril. The limit was chosen after seeing this library, and no held-out data exists.
- **Verdict:** Not judged. The limit was chosen after seeing this library, and no held-out data exists.
- **Limits:** A shape test for the hard edge would find more but would be specific to one camera. Struck frames are reported and not left out of masters (the user decided so for issue #134). No ZWO frame was viewed.
- **To tune for your setup:** The limit is written in value steps and the reference is your own bias frames, so it follows the camera. Test it with one deliberately lit dark.
- **Regenerate with:** `CalibrationFrames.record(force=True)` then `CalibrationCatalog.assess`.
- **Guarded by tests:** `astrometricslib/pipelines/stacking/test/test_calibration_assessment.py`.
- **Raw record:** Kept outside the repository, in the validation folder of issue 134 under `calibration_checks/`: `frames.jsonl` (one line per frame), `groups.jsonl` (per setting group), `match.jsonl` and `flats.jsonl`.

### STK-51

**The level of a dark frame against its bias**

- **Claim:** A dark frame sits at the bias level of its own setting, plus the dark current. A dark whose mean differs from the bias mean by more than two value steps plus the dark current allowance has a wrong level, or was calibrated already (a calibrated master reads near zero), and the subtraction would be wrong.
- **Settings it supports:**
  - code constant `VALUE_STEP_ALLOWANCE` = 2 value steps in `pipelines/stacking/pre_processing/calibration_assessment.py` (changing it means editing the code). Relation: confirmed by. <!-- impl: astrometricslib.pipelines.stacking.pre_processing.calibration_assessment.VALUE_STEP_ALLOWANCE -->
- **Status:** Partly measured. The largest difference among the clean frames sits well inside the limit; the limit flags 10 of the 13 struck darks and no others.
- **Data you need:** Bias and dark frames at the same setting.
- **Procedure:**
  1. Measure the bias and dark frames.
  2. Read the `dark_level` check of each dark set.

  ```python
  from astrometricslib import Astrometrics, CaptureSetting

  astro = Astrometrics()
  astro.calibration.frames.record()
  for health in astro.calibration.assess("dark", CaptureSetting(camera="ZWO ASI 533MM Pro")):
      print(health.row_key, health.status, health.summary)
      for check in health.checks:
          print("   ", check.name, check.status.value, check.measured_value, check.limit)
  ```

  `CalibrationFrames.record` measures and stores the frames, and `CalibrationCatalog.assess` judges each set from the stored rows. <!-- impl: astrometricslib.api.calibration.CalibrationFrames.record --> <!-- impl: astrometricslib.api.calibration.CalibrationCatalog.assess -->
- **Acceptance criterion:** The clean darks all pass, and a dark that was calibrated already is flagged.
- **What to look at:** The `dark_level` check (the value is the excess in value steps) and `measurements['mean_level_adu']`.
- **Our result:** Code: commit 07894ef1 (tip of `134-integration`). The largest difference among the clean darks was 3.15 ADU on the Nikon (limit 4) and 0.57 ADU on the ASI 533 (limit 8). The check flagged 10 of the 13 struck Nikon darks and no clean ones. Darks pooled within 0.1 s of exposure differ by about 0.1 ADU or less (21 batches, 617 lights). The limit was chosen after seeing this library, and no held-out data exists.
- **Verdict:** Not judged. The limit was chosen after seeing this library, and no held-out data exists.
- **Limits:** A dark with no bias frames measured at its setting reports `not_checked`.
- **To tune for your setup:** Nothing to tune if the bias frames are measured.
- **Regenerate with:** `CalibrationFrames.record(force=True)` then `CalibrationCatalog.assess`.
- **Guarded by tests:** `astrometricslib/pipelines/stacking/test/test_calibration_assessment.py`.
- **Raw record:** Kept outside the repository, in the validation folder of issue 134 under `calibration_checks/`: `frames.jsonl` (one line per frame), `groups.jsonl` (per setting group), `match.jsonl` and `flats.jsonl`.

### STK-52

**Saturated pixels in a dark frame**

- **Claim:** A dark should have almost no pixel at the camera's saturation level. A frame with 0.1% or more of its pixels there was struck by light.
- **Settings it supports:**
  - code constant `CEILING_SHARE_LIMIT` = 0.001 in `pipelines/stacking/pre_processing/calibration_assessment.py` (changing it means editing the code). Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.stacking.pre_processing.calibration_assessment.CEILING_SHARE_LIMIT -->
- **Status:** Partly measured. The separation is large (35% against at most 8.3e-5) but only one frame is on the bad side.
- **Data you need:** Dark frames, and one deliberately lit dark as a positive control.
- **Procedure:**
  1. Measure the dark frames.
  2. Read the `dark_ceiling_share` check of each dark set.

  ```python
  from astrometricslib import Astrometrics, CaptureSetting

  astro = Astrometrics()
  astro.calibration.frames.record()
  for health in astro.calibration.assess("dark", CaptureSetting(camera="ZWO ASI 533MM Pro")):
      print(health.row_key, health.status, health.summary)
      for check in health.checks:
          print("   ", check.name, check.status.value, check.measured_value, check.limit)
  ```

  `CalibrationFrames.record` measures and stores the frames, and `CalibrationCatalog.assess` judges each set from the stored rows. <!-- impl: astrometricslib.api.calibration.CalibrationFrames.record --> <!-- impl: astrometricslib.api.calibration.CalibrationCatalog.assess -->
- **Acceptance criterion:** No clean dark reaches the limit and a lit one does.
- **What to look at:** The `dark_ceiling_share` check and `measurements['saturated_pixel_fraction_max']`.
- **Our result:** Code: commit 07894ef1 (tip of `134-integration`). One Nikon dark has 35% of its pixels saturated (mean 10,491 ADU); the largest share among all other frames was 8.3e-5. The limit was chosen after seeing this library, and no held-out data exists.
- **Verdict:** Not judged. The limit was chosen after seeing this library, and no held-out data exists.
- **Limits:** One positive case. The shared metric `frame.saturated_pixel_fraction` counts pixels at the profile's saturation level, which sits at or below the clip ceiling the first measurement used. This check is part of the set health; the stack has no gate of its own for it.
- **To tune for your setup:** None needed.
- **Regenerate with:** `CalibrationFrames.record(force=True)` then `CalibrationCatalog.assess`.
- **Guarded by tests:** `astrometricslib/pipelines/stacking/test/test_calibration_assessment.py`.
- **Raw record:** Kept outside the repository, in the validation folder of issue 134 under `calibration_checks/`: `frames.jsonl` (one line per frame), `groups.jsonl` (per setting group), `match.jsonl` and `flats.jsonl`.

### STK-53

**How many frames a master needs**

- **Claim:** A master built from N frames adds the noise of one frame divided by the square root of N to every light. When read noise dominates this is the worst case, a share 1/N of the noise variance: 33% at N = 3, 10% at N = 10, 3.3% at N = 30. For undithered frames the pattern does not average down. Copies of one file add no information, so a set counts a frame once however many files hold it.
- **Settings it supports:** None. The limit of 10 different frames is a design estimate ([STK-D36](#design-estimates)); the minimum of 3 is [STK-D01](#design-estimates).
- **Status:** Partly measured. The 1/N share is arithmetic and the copies were found by a checksum of the pixels; the limit of 10 is a design choice.
- **Data you need:** Dark and bias sets, and the stored pixel checksum of each frame.
- **Procedure:**
  1. Measure the frames.
  2. Read the `calibration_frame_count` check of each set.

  ```python
  from astrometricslib import Astrometrics, CaptureSetting

  astro = Astrometrics()
  astro.calibration.frames.record()
  for health in astro.calibration.assess("dark", CaptureSetting(camera="ZWO ASI 533MM Pro")):
      print(health.row_key, health.status, health.summary)
      for check in health.checks:
          print("   ", check.name, check.status.value, check.measured_value, check.limit)
  ```

  `CalibrationFrames.record` measures and stores the frames, and `CalibrationCatalog.assess` judges each set from the stored rows. <!-- impl: astrometricslib.api.calibration.CalibrationFrames.record --> <!-- impl: astrometricslib.api.calibration.CalibrationCatalog.assess -->
- **Acceptance criterion:** No set holds copies, and a set under 10 different frames is named.
- **What to look at:** `unique_frame_count` against `frame_count` of each set.
- **Our result:** Code: commit 07894ef1 (tip of `134-integration`). 49 copies found by a checksum of the pixels: the ASI 533 offset-0, -12 C, 30 s darks hold 98 files and 49 unique frames, because each file is in both a `0.0/30.0` and an `800/30.0` folder (that camera has no gain 800 frames in its headers; the index files them correctly by header). Sets under 3 frames: Nikon 800/120 s (1), 800/600 s (2), 1600/20 s (2) and ASI offset 10/300 s (1), covering 218 Nikon lights and 1 ZWO light. Thin sets (under 10): ASI offset 0, -3 C slot, 2 s (9 frames), 21 ZWO lights. The bias count that matters for flats depends on the flat level: master bias noise on a bright ASI flat at N = 20 is 1.08 ADU against about 29,000 ADU (0.004%), but the Nikon Apertura flats have only about 500 ADU above the pedestal, where N = 89 gives 0.15% (a design estimate that it stay under 0.16%).
- **Verdict:** Not judged. The limit was chosen after seeing this library, and no held-out data exists.
- **Limits:** A frame with no stored checksum counts as unique. The files are not moved or removed by the library; that is for you to do.
- **To tune for your setup:** Raise the limit to 33 frames for a 3% share, which is stricter than the data needs.
- **Regenerate with:** `CalibrationFrames.record(force=True)` then `CalibrationCatalog.assess`.
- **Guarded by tests:** `astrometricslib/pipelines/stacking/test/test_calibration_assessment.py` and `astrometricslib/pipelines/stacking/test/test_stack_calibration_health.py`.
- **Raw record:** Kept outside the repository, in the validation folder of issue 134 under `calibration_checks/`: `frames.jsonl` (one line per frame), `groups.jsonl` (per setting group), `match.jsonl` and `flats.jsonl`.

### STK-54

**Dark current of the ASI 533MM Pro**

- **Claim:** At about -10 C, gain 0 and offset 10, the dark current of the ASI 533MM Pro is 0.0020 ADU per second (0.0016 e-/s), far below read noise for any exposure up to several minutes.
- **Settings it supports:**
  - code constant `DARK_CURRENT_ALLOWANCE_ADU_PER_SECOND` = 0.002 in `pipelines/stacking/pre_processing/calibration_assessment.py` (changing it means editing the code). Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.stacking.pre_processing.calibration_assessment.DARK_CURRENT_ALLOWANCE_ADU_PER_SECOND -->
- **Status:** Partly measured. Eight exposure groups at one temperature and setting; no fit error was computed.
- **Data you need:** Dark frames at one temperature and setting over a range of exposures.
- **Procedure:**
  1. Measure the dark frames.
  2. Fit the mean level of each exposure group against the exposure.

  ```python
  from astrometricslib import Astrometrics, CaptureSetting

  astro = Astrometrics()
  astro.calibration.frames.record()
  for health in astro.calibration.assess("dark", CaptureSetting(camera="ZWO ASI 533MM Pro")):
      print(health.row_key, health.status, health.summary)
      for check in health.checks:
          print("   ", check.name, check.status.value, check.measured_value, check.limit)
  ```

  `CalibrationFrames.record` measures and stores the frames, and `CalibrationCatalog.assess` judges each set from the stored rows. <!-- impl: astrometricslib.api.calibration.CalibrationFrames.record --> <!-- impl: astrometricslib.api.calibration.CalibrationCatalog.assess -->
- **Acceptance criterion:** The fitted rate is far below the read noise over the exposures you use.
- **What to look at:** `measurements['mean_level_adu']` of each dark set against its exposure.
- **Our result:** Code: commit 07894ef1 (tip of `134-integration`). Offset 10, about -10 C, 2 to 120 s (8 groups of 30 frames; each group mean good to about 0.01 ADU): 0.0020 ADU/s, or 0.0016 e-/s. Adding the one 300 s frame gives 0.0014 ADU/s, so the range is 0.0011 to 0.0016 e-/s. In 120 s this is 0.24 ADU. A step of +0.40 ADU appears between 1 s and 2 s (394.34 to 394.74) and row banding falls from about 1.8 to 1.2 ADU there; it may be a readout mode change, the cause is not recorded, and the 0.1 s exposure match never pools across it. Persistent pixels above 25 ADU (offset 0, 10-frame sample, central crop) at about -10 C and about 0 C: 3.0e-5 and 2.7e-4 at 60 s, 1.9e-4 and 7.6e-4 at 120 s, 7.3e-4 and 1.4e-3 at 300 s.
- **Verdict:** Not judged. The limit was chosen after seeing this library, and no held-out data exists.
- **Limits:** One camera, one temperature at a non-clipped offset. The allowance is used for every camera because it is below one value step for exposures under about 2,000 s. Hot pixels and dark current are recorded and have no limit: no failing case was seen.
- **To tune for your setup:** Measure your own rate at the temperatures you use; the allowance matters only for exposures over about 2,000 s. Tuner `stacking.dark_current_allowance` takes the median slope of dark level against exposure over the stored dark groups; `build/config/tune_parameters.py` runs it.
- **Regenerate with:** `CalibrationFrames.record(force=True)` then `CalibrationCatalog.assess`.
- **Guarded by tests:** `astrometricslib/pipelines/stacking/test/test_calibration_assessment.py`.
- **Raw record:** Kept outside the repository, in the validation folder of issue 134 under `calibration_checks/`: `frames.jsonl` (one line per frame), `groups.jsonl` (per setting group), `match.jsonl` and `flats.jsonl`.

### STK-55

**Temperature of the dark against the lights**

- **Claim:** Hot pixels grow with temperature, so a dark has to be taken near the temperature of the lights. A batch of lights whose temperature moves by more than the dark's tolerance of 3 C is matched badly by any one dark, and the batch mean can hide the drift.
- **Settings it supports:**
  - code constant `DEFAULT_DARK_TEMPERATURE_TOLERANCE_C` = 3.0 in `drivers/calibration_library.py`, used here for the spread of the lights too (changing it means editing the code). Relation: sanity check only; it is a warning threshold and blocks nothing. <!-- impl: astrometricslib._internal.drivers.calibration_library.DEFAULT_DARK_TEMPERATURE_TOLERANCE_C -->
- **Status:** Design estimate. The growth of hot pixels with temperature supports having a limit, not the value 3 C; only two temperatures exist in the library.
- **Data you need:** Dark frames at several temperatures at one non-clipped setting, and lights whose temperature drifts.
- **Procedure:**
  1. Measure the frames.
  2. Read the `light_temperature_spread` gate of a stack, and the ratio of persistent pixels at two temperatures.

  ```python
  from astrometricslib import Astrometrics, CaptureSetting

  astro = Astrometrics()
  astro.calibration.frames.record()
  for health in astro.calibration.assess("dark", CaptureSetting(camera="ZWO ASI 533MM Pro")):
      print(health.row_key, health.status, health.summary)
      for check in health.checks:
          print("   ", check.name, check.status.value, check.measured_value, check.limit)
  ```

  `CalibrationFrames.record` measures and stores the frames, and `CalibrationCatalog.assess` judges each set from the stored rows. <!-- impl: astrometricslib.api.calibration.CalibrationFrames.record --> <!-- impl: astrometricslib.api.calibration.CalibrationCatalog.assess -->
- **Acceptance criterion:** The spread at which the stack's negative-pixel warning or noise worsens is known.
- **What to look at:** The `light_temperature_spread` gate (the value is the widest span in degrees C).
- **Our result:** Code: commit 07894ef1 (tip of `134-integration`). The ratio of persistent pixels above 25 ADU between about 0 C and about -10 C: 9 at 60 s, 4 at 120 s and 1.9 at 300 s (offset 0, 10-frame sample). 10 batches (146 lights) are more than 3 C from their dark by the batch mean; the largest gaps are Vega 5 s at 10.0 C and Arcturus 30 s at 8.0 C. Another 9 batches (227 lights) drift more than 3 C inside the batch, for example Arcturus 0.5 s (59 lights, -10.7 to -2.9 C). The cooler's -10 C is 0.5 C from the edge of a slot at -10.5 C, and 98 indexed frames (49 unique) fall past it.
- **Verdict:** Not judged. The limit was chosen after seeing this library, and no held-out data exists.
- **Limits:** Only two temperatures were measured, so 3 C cannot be derived from the data.
- **To tune for your setup:** Take offset-10 darks at two more temperatures and compare the stack noise; the limit is in `DEFAULT_DARK_TEMPERATURE_TOLERANCE_C`.
- **Regenerate with:** `CalibrationFrames.record(force=True)` then `CalibrationCatalog.assess`.
- **Guarded by tests:** `astrometricslib/pipelines/stacking/test/test_stack_calibration_health.py`.
- **Raw record:** Kept outside the repository, in the validation folder of issue 134 under `calibration_checks/`: `frames.jsonl` (one line per frame), `groups.jsonl` (per setting group), `match.jsonl` and `flats.jsonl`.

### STK-56

**Bias frames and temperature**

- **Claim:** On the ASI 533MM Pro the bias level depends on the sensor temperature by only 0.076 ADU per degree, so no temperature limit is needed for biases.
- **Settings it supports:** None.
- **Status:** Measured. One set of 20 biases taken while the camera cooled down.
- **Data you need:** Bias frames taken over a range of sensor temperatures at one setting.
- **Procedure:**
  1. Measure the biases.
  2. Fit the mean level against the sensor temperature.

  ```python
  from astrometricslib import Astrometrics, CaptureSetting

  astro = Astrometrics()
  astro.calibration.frames.record()
  for health in astro.calibration.assess("bias", CaptureSetting(camera="ZWO ASI 533MM Pro")):
      print(health.row_key, health.status, health.summary)
      for check in health.checks:
          print("   ", check.name, check.status.value, check.measured_value, check.limit)
  ```

  `CalibrationFrames.record` measures and stores the frames, and `CalibrationCatalog.assess` judges each set from the stored rows. <!-- impl: astrometricslib.api.calibration.CalibrationFrames.record --> <!-- impl: astrometricslib.api.calibration.CalibrationCatalog.assess -->
- **Acceptance criterion:** The slope over the temperatures you use is small against a value step.
- **What to look at:** `measurements['mean_level_adu']` against `frame.sensor_temperature_degc` of each frame.
- **Our result:** Code: commit 07894ef1 (tip of `134-integration`). 20 biases at gain 0, offset 10, from -10.3 to -0.5 C: the level follows temperature (r = 0.994) but changes by only 0.75 ADU over 9.8 C, or 0.076 ADU per degree. One set, one camera.
- **Verdict:** Not judged. The limit was chosen after seeing this library, and no held-out data exists.
- **Limits:** One set during a cooldown; the Nikon records no sensor temperature at all (438 frames).
- **To tune for your setup:** Repeat on your camera if you use a wide temperature range.
- **Regenerate with:** `CalibrationFrames.record(force=True)` then `CalibrationCatalog.assess`.
- **Guarded by tests:** None; the bias check has no temperature term.
- **Raw record:** Kept outside the repository, in the validation folder of issue 134 under `calibration_checks/`: `frames.jsonl` (one line per frame), `groups.jsonl` (per setting group), `match.jsonl` and `flats.jsonl`.

### STK-57

**Which bias calibrates the flats**

- **Claim:** A master flat keeps a pedestal when the bias subtracted from it was taken at another offset than the flats. On the ASI 533MM Pro an offset step of 10 is about 396 ADU. With a flat level of about 29,600 ADU that is 1.3% of the level, and a dust shadow d deep is under-corrected by about 1.3% of d. The stack now subtracts a bias taken at the flats' own gain and offset, and keys the master flat on that bias.
- **Settings it supports:** None. The rule has no tuned number.
- **Status:** Partly measured. The fault was measured on one cached master flat. The fix is guarded by tests only; the before-and-after run on real data has not been done.
- **Data you need:** Flats taken at one offset, lights at another, and bias sets at both offsets, for the same camera and gain.
- **Procedure:**
  1. Find a stack whose lights and flats were taken at different offsets.
  2. Compare the median of the first raw flat with the median of the cached master flat. The master is normalized to the first flat, so the difference is the bias that was removed.
  3. Stack the same target again and compare the two differences.

  ```python
  from astrometricslib import Astrometrics, CaptureSetting

  astro = Astrometrics()
  astro.calibration.frames.record()
  for health in astro.calibration.assess("bias", CaptureSetting(camera="ZWO ASI 533MM Pro")):
      print(health.row_key, health.status, health.summary)
      for check in health.checks:
          print("   ", check.name, check.status.value, check.measured_value, check.limit)
  ```

  `CalibrationFrames.record` measures and stores the frames, and `CalibrationCatalog.assess` judges each set from the stored rows; the bias level of each set at each offset is the quantity to compare. <!-- impl: astrometricslib.api.calibration.CalibrationFrames.record --> <!-- impl: astrometricslib.api.calibration.CalibrationCatalog.assess -->
- **Acceptance criterion:** The difference between the first raw flat and the master flat equals the level of the bias at the flats' offset, within the noise of the medians.
- **What to look at:** The difference in ADU, and the soft flag that names the bias used when no bias exists at the flats' offset.
- **Our result:** Code: this change (the commit that raised `FLAT_MASTER_RECIPE` to `flat-recipe-6`). On the copy of the library, the cached L master flat built 2026-10-25 had a median 21.7 ADU below the first raw flat, where a subtracted offset-10 bias would give about 396 and an offset-0 bias about 0. So the pedestal was left in. The same flat master was shared by an offset-0 run and an offset-10 run, which depended on run order. Corner to center ratio of the L master flat: 0.9711 now, 0.9707 with the pedestal removed, so the error at the corners is about 0.04% (about 0.07% for the spectral flat). Not measured: dust depth, and the effect on a stack.
- **Verdict:** Not judged. The fix was written after seeing this library, and no held-out data exists.
- **Limits:** One camera, one filter measured. When no bias exists at the flats' offset, the lights' bias is still used, with a flag, so the pedestal remains in that case.
- **To tune for your setup:** Take bias frames at the offset you use for flats.
- **Regenerate with:** `CalibrationFrames.record(force=True)` then `CalibrationCatalog.assess`.
- **Guarded by tests:** `astrometricslib/_internal/drivers/test/test_flat_bias_matching.py` and the golden case `imaging_flats_at_another_offset` in `astrometricslib/_internal/drivers/siril/test/test_siril_script_golden.py`.
- **Raw record:** Kept outside the repository, in the validation folder of issue 134 under `calibration_checks/`: see `CALIBRATION_SET_ASIDE_LIST.md`, section 5.

### STK-58

**Warnings of a job: notice rows and the time budget**

- **Claim:** Every warning a pipeline raises is a stored quality row whose check failed, and a job can list its warnings. A warning that is not a gate (frames moved to the excluded folder, a stack of one frame, an exposure group left out, a flat issue no gate reports, a camera with no profile, a preview step that failed and was skipped, a stack abandoned for taking too long) is stored as a notice row with a limit of zero, because it is raised on any occurrence. The stack time budget is the limit of the abandoned-stack row.
- **Settings it supports:** None. The notice rule has no tuned number. The time budget is listed as a design estimate (STK-D37).
- **Status:** Design estimate. The rows and the read were written and tested on made-up rows. No restack has stored them yet, so no stored stack on the library holds a notice row.
- **Data you need:** A stack that raised a warning of each kind (frames moved by the set-aside check, a camera with no profile, a group left out), or the run of a target with a camera that has no profile.
- **Procedure:**
  1. Stack or analyze the target as a job and note the job's id.
  2. Ask the job for its warnings.

  ```python
  from astrometricslib import Astrometrics

  astro = Astrometrics()
  answer = astro.jobs.get_warnings(astro.jobs.get("<job id>", required=True))
  print(answer.measurement_count, answer.checks_not_run_count)
  for warning in answer.warnings:
      print(
          warning.pipeline, warning.metric, warning.reason, warning.value, warning.limit, warning.register_entry
      )
  ```

  `Jobs.get_warnings` lists the stored rows of the job whose check failed. An empty list with a nonzero `measurement_count` means the job was checked and nothing failed; a zero count means the job stored no rows; an unknown id raises `NotFoundError`. <!-- impl: astrometricslib.api.jobs.Jobs.get_warnings -->
- **Acceptance criterion:** Each flag reason stored in a summary from before the field was removed appears as the reason of a warning row of the same pipeline. The comparison script `wayfindinglib/scripts/shadow_compare_verdicts.py` reads the reasons from the raw stored JSON, since the models no longer have the field, checks this word for word and counts the reasons that have no row.
- **What to look at:** The count of flag reasons with no warning row in the script's report, separated into old data (stored before the notice rows existed) and rows that should exist.
- **Our result:** Code: this change (issue 97, phase 1b). Unit tests on made-up rows show each notice is stored with the outcome `failed`, a limit of zero and the job id, and that the abandoned-stack row carries the time budget as its limit. The comparison on the data copy is reported in the pull request; stored summaries there predate the notice rows. Not measured: a restack that stores the rows.
- **Verdict:** Not judged. No limit was compared with data.
- **Limits:** A notice states that something happened, not how bad it is. Rows stored before this change have no notice rows and no job ids. A run called with no job, and a run with no time stamp, store no job id or no rows at all.
- **To tune for your setup:** Nothing to tune. Change the stack time budget by editing the constants named in STK-D37.
- **Regenerate with:** `wayfindinglib/scripts/shadow_compare_verdicts.py --report <file>` on a copy of the library, after a restack.
- **Guarded by tests:** `astrometricslib/pipelines/shared/quality/test/test_notices.py`, `astrometricslib/api/test/test_jobs_warnings.py`, `astrometricslib/pipelines/stacking/test/test_abandoned_stack.py` and `wayfindinglib/scripts/test/test_shadow_compare_verdicts.py`.
- **Raw record:** None kept.

### STK-59

**Siril's star-width weights, recovered from known tiles**

- **Claim:** With `-weight=wfwhm -nonorm`, Siril weights the frames as `wfwhm_weights` predicts. <!-- impl: astrometricslib.pipelines.stacking.post_processing.stack_membership.wfwhm_weights --> The widths it uses depend on the selection. Without `-filter-included`, Siril stacks the images marked excluded and takes the formula's widest and narrowest widths from all the images. With `-filter-included`, it stacks and computes from the included images only.
- **Settings it supports:** None. The formula has no tuned value.
- **Status:** Measured. Each frame's weight was recovered from its own tile on made-up frames, with normalization off. Real frames and normalization are outside this entry.
- **Data you need:** No telescope frames. Eight constant-valued frames made for the test, each with its own small tile, and a Siril sequence whose registration lines hold hand-set star widths.
- **Procedure:**
  1. Make the frames and convert them to a Siril sequence. Write identity registration lines with the widths 2.0, 2.3, 2.6, 3.0, 3.4, 4.0, 1.5 and 6.0 px, and mark the last two images excluded. These are the narrowest and the widest, so they would change the weights if Siril used them.
  2. Stack with `-nonorm` and no rejection, with and without `-weight=wfwhm` and with and without `-filter-included`.
  3. Read each tile's level in the stack, which is that frame's weight share, and compare it with the formula on all eight widths and on the six included widths.
- **Acceptance criterion:** The plan asked to confirm that Siril applies `wfwhm` with `-nonorm` and to include an excluded image. It set no number for the agreement.
- **What to look at:** The largest relative difference between a recovered share and the formula. A value near the rounding error of the stack's numbers means Siril uses the formula. A large value against one set of widths shows which set Siril did not use.
- **Our result:** Siril 1.4.4, 2026-10-26 UTC. Code version: branch `134-group-weights-nikon` after commit 73faef14; the exact tree was not recorded. Sample size: 8 made-up frames, one run of each option. Uncertainty: none estimated; the frames hold no noise. Data split: not applicable, because nothing was tuned on these frames.

  | Stack options | Images stacked | Largest difference from the formula |
  | --- | --- | --- |
  | `-weight=wfwhm`, no filter | 8 (the excluded image of width 1.5 px gets 0.380, the one of width 6.0 px gets 0) | 1.5e-6 on all eight widths; 0.49 on the six included widths |
  | `-weight=wfwhm -filter-included` | 6 (shares add up to 1.0000003) | 1.8e-6 on the six included widths; 1.0 on all eight widths |
  | No weight, no filter | 8 | Each share 0.125 |
  | No weight, `-filter-included` | 6 | Each share 0.1667 |

  A run with `-norm=addscale` stopped with Siril's "Normalization failed" message, so it gave no weights. The made-up frames have constant backgrounds.
- **Verdict:** Pass. Siril applies `wfwhm` with `-nonorm` as the formula says, and the excluded image behaves as stated in the claim.
- **Limits:** Made-up frames and one Siril version. Normalization was off, while the library's science stacks use `-norm=addscale`, so this entry does not show how weights and normalization act together on real frames ([STK-60](#stk-60)). The library drops frames at `seqapplyreg`, so its registered sequence does not hold the excluded frames that this test keeps.
- **To tune for your setup:** Nothing to tune. Repeat it after a Siril upgrade.
- **Regenerate with:** No script in the repository. The script was kept in the local validation folder, as `scripts/siril_weight_test.py`. It follows the procedure above.
- **Guarded by tests:** `astrometricslib/pipelines/stacking/test/test_stack_membership.py`
- **Raw record:** None kept in the repository. The results are in `siril_weight_test/result.json` in the local validation folder.

### STK-60

**The impulse test: each frame's contribution to an exposure-group stack**

- **Claim:** A small known tile added to one frame should reach the stack with the coefficient the group weighting rule predicts. On the one run so far it did not: the rule does not predict each frame's contribution within 2%. The recorded cause, Siril's unsaved per-frame normalization scale, is inferred and not yet shown. The per-group coefficients have not been shown to pass. The fix is tracked in issue #146.
- **Settings it supports:** None. `stacking.frame_weight` stays the star-width share and no tuned value rests on this entry.
- **Status:** Partly measured. The failure was measured on one target, but no per-frame scale has been measured to confirm its cause, and no fix has been tested.
- **Data you need:** A copy of the library holding a target with at least two exposure groups, whose frames may be changed on the copy. Never add tiles to the real frames.
- **Procedure:**
  1. Restack the copy unchanged and keep the result.
  2. Add a 48 by 48 pixel tile to chosen frames on the copy, including the brightest-sky and darkest-sky frame of each group. Use frames not sampled for the group frame noise, and places away from stars. Keep the amplitude well inside the rejection limit.
  3. Restack and subtract the first stack. Measure each tile's inner 32 by 32 pixels against a ring around it.
  4. Compare the result with the rule: amplitude x `W_g ŵ_i / (ΣW · G_g)` x `t̄ / t_g`, divided by the master flat's relative level at the tile. Then restore the frames.
- **Acceptance criterion:** Each recovered coefficient is within 2% of the rule, as set before the run (issue #134). Both runs must show the same `W_g` and `G_g`.
- **What to look at:** Recovered level over predicted level, with no units. A value of 1 means the rule is right for that frame. A spread between frames in one group means a per-frame factor is missing from the rule.
- **Our result:** M 57, ZWO ASI533MM, 2026-10-26 UTC. Code version: branch `134-group-weights-nikon` at about commit 73faef14; the exact tree was not recorded. Sample size: 10 frames of 30 s and 61 of 60 s, with 7 tiles of 12 ADU in one injected restack. Uncertainty: the scatter of the tile's pixels, which ignores the correlation that resampling adds, so the errors are too small. Data split: not applicable, because nothing was tuned on this run.

  | Frame | Group and role | Predicted (ADU) | Recovered (ADU) | Recovered / predicted |
  | --- | --- | --- | --- | --- |
  | 8 | 30 s, normal sky | 0.128 | 0.182 | 1.42 ± 0.05 |
  | 2 | 30 s, brightest sky | 0.124 | 0.222 | 1.80 ± 0.07 |
  | 5 | 30 s, darkest sky | 0.252 | 0.245 | 0.97 ± 0.03 |
  | 9 | 30 s, weight 0 | 0 | −0.0001 ± 0.0005 | No ratio; matches 0 |
  | 61 | 60 s, normal sky | 0.138 | 0.214 | 1.55 ± 0.08 |
  | 22 | 60 s, brightest sky | 0.041 | 0.029 | 0.71 ± 0.20 |
  | 14 | 60 s, darkest sky | 0.419 | 0.525 | 1.26 ± 0.04 |

  The six nonzero ratios range from 0.71 to 1.80, with a mean of 1.28. The `W_g` values are the same in both runs and `G_g` differs by 0.009% in the 30 s group. Frame weights differ by at most 5e-5. These are far too small to explain the result.

  Recorded cause (inferred): Siril's `-norm=addscale` multiplies each frame by a scale that it does not save, and the rule leaves that scale out. Support: the notes in `normalization_scale.py` give M 57 scales of 1.00 to 1.34 for 60 s frames and about 1.39 for the stack. Against a full explanation: no scale was measured for the injected frames or for the 30 s group, the rule's other factors were not tested on their own, and the 1.80 of frame 2 lies above that range.

  Decision D9 (2026-10-26, option B) measures the whole stack's scale from reference stars and applies it to the predicted noise. Its check on 60 s stacks gave scales 1.193 ± 0.006 (M 27), 1.385 ± 0.007 (M 57) and 1.339 ± 0.005 (M 81), against half-stack factors 1.14 ± 0.13, 1.37 ± 0.16 and 1.34 ± 0.16, which agree within 0.4 combined errors ([STK-38](#stk-38)). That check concerns the whole stack's noise. It does not change a frame's or a group's coefficient, and this test has not been rerun since. The per-frame bias of under about 3% on ratios in D9 is a design estimate, and this test does not confirm it.
- **Verdict:** Fail. Five of the six nonzero ratios differ from 1 by more than the 2% limit plus the error, and the sixth (frame 5) is 0.97 ± 0.03.
- **Limits:** One target, one night, one run, and only M 57: M 27 was not run. A later restack of the same injected frames was kept but never analyzed. A restack with a tile in every frame also has no analysis. No fix has been tested, so this entry does not say whether 2% can be reached.
- **To tune for your setup:** Nothing to tune until the fix is settled. Run the procedure on a copy of your own multi-group target, and treat the per-frame weights as star-width shares only.
- **Regenerate with:** No script in the repository. The scripts `task2_inject.py` and `task2_analyze.py` were kept with the local validation files, and the procedure above repeats them.
- **Guarded by tests:** None.
- **Raw record:** None kept in the repository. The results are in `snapshots/m57_inject/analysis.json` in the local validation folder.

### STK-61

**The sky-tilt limit that decides between a fitted plane and GraXpert in the preview, and the radial falloff fitted with the plane**

- **Claim:** A stack whose sky tilts by less than 3% of its level from one side to the other is as flat as a plane describes, so a fitted plane replaces GraXpert, whose AI model leaves a faint moat in the ring medians of a stack with a large nebula (NGC 2244, measured: 0.18% of the sky level at 0.4 to 0.5 half-widths; the plane leaves 0.005%). The 3% limit lies in a gap of the measured values: the stacks with a plain sky read 0.2% to 2.6% and the stacks with a bright star in the frame or a strong color gradient read 3.8% to 9.5%. A plane cannot follow the slow darkening toward the corners that flat frames leave behind (vignetting), so the plane path also fits a radial part, `d2 * r^2 + d4 * r^4` with `r` the distance from the frame center in half-widths, when the sky bins support it. Both terms must darken the corners, the fall at the corners must lie between 0.2% and 1.2% of the sky level, and the sky must cover the outer rings of the frame. Vignetting is the same in every color channel, so a color stack whose channels differ in their corner change by more than `stacking.sky_radial_falloff_limit` has a color gradient, and takes GraXpert even when its tilt is under 3%.
- **Settings it supports:**
  - tuned parameter `stacking.sky_plane_gradient_limit` = 0.03 in `pipelines/stacking/post_processing/sky_plane.py`. Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.stacking.post_processing.sky_plane.SKY_PLANE_GRADIENT_LIMIT -->
  - tuned parameter `stacking.sky_radial_falloff_limit` = 0.012 in the same file: the largest fall at the frame corners, as a fraction of the sky level, that is taken as vignetting. Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.stacking.post_processing.sky_plane.RADIAL_FALLOFF_LIMIT -->
  - code constants `MINIMUM_RADIAL_FALLOFF` = 0.002, `MINIMUM_RING_SKY_SHARE` = 0.6, `MINIMUM_QUARTER_SKY_BINS` = 100 and `QUARTER_RISE_TOLERANCE` = 0.001 in the same file: the noise floor of the fit, the least sky share of each of the two outer rings, the sample size of the per-quarter check and its allowance for noise. Relation: sanity check only; the values are set from the measurements below and are not tuned. <!-- impl: astrometricslib.pipelines.stacking.post_processing.sky_plane.MINIMUM_RADIAL_FALLOFF --> <!-- impl: astrometricslib.pipelines.stacking.post_processing.sky_plane.MINIMUM_RING_SKY_SHARE --> <!-- impl: astrometricslib.pipelines.stacking.post_processing.sky_plane.MINIMUM_QUARTER_SKY_BINS --> <!-- impl: astrometricslib.pipelines.stacking.post_processing.sky_plane.QUARTER_RISE_TOLERANCE -->
  - code constant `SKY_CLIP_SPREADS` = 2.0 in the same file: how far above the plane a bin must sit to be left out of the sky. Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.stacking.post_processing.sky_plane.SKY_CLIP_SPREADS -->
  - code constant `MINIMUM_SKY_BIN_SHARE` = 0.3 in the same file. Relation: sanity check only; it is a warning threshold and blocks nothing. <!-- impl: astrometricslib.pipelines.stacking.post_processing.sky_plane.MINIMUM_SKY_BIN_SHARE -->
- **Status:** Partly measured. The gradient was measured on every imaging stack of the library and the plane was applied to the NGC 2244 stack, but no GraXpert picture of a stack above the limit was measured, and the pictures were not compared by eye.
- **Data you need:** Linear stacks of several targets, with at least one large nebula that fills the frame. The nine `stacking.background_*` rows and the sky map `<stack stem>_background_sky_map.fits` hold each stack's own sky-bin numbers (see [STK-D74](#design-estimates)).
- **Procedure:**
  1. Measure the sky tilt of each stack the way the preview does. This uses internal functions, which can change between releases.
  2. Compare it with the limit.
  3. For a stack on the plane path, subtract the plane and compare the median of the stack in rings around the center before and after. For the same stack, run GraXpert on a copy through `flatten_in_stack_units` (the preview's call, which keeps GraXpert's picture in the stack's units) and compare the same ring medians.
  4. Cut the plane-subtracted stack into the 64 by 64 grid of bin medians, keep the sky bins (`select_sky_bins`), and print their median in rings of 0.1 half-widths as a fraction of the sky level. A fall of 0.2% to 0.9% at the corners is vignetting; more means the bins hold the object's glow.

  ```python
  import numpy as np
  from astropy.io import fits

  from astrometricslib.pipelines.stacking.post_processing.sky_plane import (
      choose_background_method,
      subtract_sky_plane,
  )

  with fits.open("NGC_2244_L_Stacked.fits", memmap=False) as stack:
      pixels = np.asarray(stack[0].data)
  decision = choose_background_method(pixels)
  print(decision.method, decision.gradient_fraction, decision.reason)
  if decision.method == "plane":
      flattened = subtract_sky_plane(pixels, decision.plane_coefficients)
  ```

  `processing.enhancement.run` runs the same gate and writes it to `<stack stem>_preview_settings.json` (`settings_used.background`, with `radial_used`, `radial_fraction` and `radial_reason` for the radial part). `subtract_sky_plane(pixels, decision.plane_coefficients, decision.radial_coefficients)` subtracts the radial part too. <!-- impl: astrometricslib.pipelines.stacking.post_processing.preview_remake.enhance_target -->
- **Acceptance criterion:** Set before the run: the plane path leaves the ring medians of NGC 2244 where they were (no moat, no rise). (A first clause, that the limit lies above the tilt of GraXpert's own model of every stack where a plane describes it, was withdrawn 2026-11-28; see Our result.) For the radial part: on galaxy and cluster fields the finished picture's median at the corners is within about 1 level of 255 of its median halfway out, and NGC 2244 and M 42 are left as the plane made them.
- **What to look at:** The tilt (the change of a plane fitted to the sky bins across the frame, as a fraction of the sky level: `measure_sky_background`), and the ring medians of the picture, as a fraction of the sky level, after the plane and after GraXpert.
- **Our result:** All 35 imaging stacks of the library (monochrome ZWO ASI533MM through the 405 mm telescope, and color stacks), 2026-11-23, current code. The sky tilt, in percent, of the 23 stacks below the limit: Albireo 0.2, M 31 0.2, M 52 0.5, NGC 2244 0.5, M 45 0.5, M 81 0.5, NGC 2403 0.6, M 101 0.8, Schedar 0.9, NGC 7331 1.0, NGC 2903 1.0, NGC 1893 1.0, M 13 1.4, NGC 4438 1.5, M 57 1.5, M 42 1.6, M 27 1.7, Mirfak 1.9, Navi 1.9, Deneb 1.9, Mirach 2.1, and the color stacks NGC 6888 2.4 and NGC 2024 2.6. The 12 above it: Alnath 3.8, Vega 4.5 and the Moon 5.0 (a bright star or the Moon fills much of the frame; the Moon takes the bright-object route anyway), and the color stacks IC 1396 6.0, M 106 6.5, IC 1805 6.7, M 51 7.4, NGC 6992 7.8, NGC 6823 8.4, M 31 8.5, NGC 7023 9.0 and Altair 9.5. The largest value below the limit is 2.6 and the smallest above it is 3.8. The earlier comparison with GraXpert's own models of 15 stacks (2026-11-22 and 2026-11-23, GraXpert 4.0.0) is withdrawn: it divided each model by the model's own median, which is near zero because GraXpert rescales a stack with a pixel above 1.0, so its tilts and spreads were about 30 times too large (NGC 2244 "tilt 18%", M 27 35%, M 57 15%, NGC 2903 13%, NGC 1893 4.1%). GraXpert's model is no longer measured, and GraXpert now gets the stack divided into the 0 to 1 range, with its picture multiplied back. GraXpert's picture, in the stack's units, on the NGC 2244 and M 81 copies (2026-11-28, GraXpert 4.0.0): the same ring medians fall by 0.18% of the sky level at 0.4 to 0.5 half-widths and 0.15% at 0.7 to 0.8 on NGC 2244 (0.04651 and 0.04591 against the stack's 0.04658 and 0.04597), and by at most 0.05% on M 81; the plane leaves them within 0.01% on NGC 2244 and within 0.05% on M 81 (all against the center ring, as a fraction of the sky level). On the NGC 2244 stack (plane path, tilt 0.5%) the median in rings of 0 to 0.15, 0.4 to 0.5, 0.7 to 0.8 and 0.85 to 0.95 of the half-width was 0.04630, 0.04658, 0.04597 and 0.04537 before and 0.04630, 0.04659, 0.04598 and 0.04537 after, so the plane left the profile as it was. The same rings of M 42, M 45, M 52, NGC 1893, M 101 and M 13 changed by at most 0.1%. Sample size: one stack for each target. Uncertainty: not estimated. Data split: the limit was read from the same stacks it is applied to, so nothing was held out.

  Radial falloff, 13 stacks (ZWO ASI533MM luminance, cropped to the picture crop, after the plane), 2026-11-23, with the sky bins of the plane fit. The plane path alone left the corners of the finished picture 4 to 6 levels darker than the middle on the galaxy fields (NGC 2403 median 35.2 at 0.5 half-widths and 28.5 at the corner, NGC 7331 35.2 and 27.2), the same as the finished previews. The sky-only radial profile, in percent of the sky level after the plane, fell from about +0.1 at 0.5 half-widths to -0.2 to -0.4 at the corners on every galaxy, cluster and small-nebula field (NGC 2403, NGC 7331, M 45, NGC 2903, NGC 4438, M 101, M 81, M 13, M 52, NGC 1893), with a quarter-by-quarter fit that agreed in sign. A fit of `d * r^2` alone left a corner error of up to 2 levels on NGC 7331, M 101, M 81 and M 52, and `d4 * r^4` alone overshot NGC 2403, NGC 4438 and NGC 1893, so the sum with both terms forced to darken the corners was used. The fall at the corners: M 81 0.36%, M 101 0.38%, M 13 0.40%, NGC 4438 0.53%, NGC 1893 0.54%, NGC 2903 0.56%, NGC 7331 0.57%, M 52 0.65%, NGC 2403 0.74%, M 45 0.95%; and on the three fields where a nebula or big galaxy fills the frame, which are refused: M 31 1.5%, M 42 1.7%, NGC 2244 5.1%. The stretch of the real preview (the `stretch_sky` black point and the midtones transfer function, no Cosmic Clarity or star toning), after the plane and the radial part, gave a median at the corners minus the median 0.8 to 1.0 half-widths out of (in levels of 255): NGC 2403 +0.4, NGC 7331 0.0, NGC 2903 +0.9, NGC 4438 +2.0, M 101 -0.2, M 81 -0.5, M 13 +0.3, M 52 -0.2, NGC 1893 +1.5 and M 45 -2.1, against +4.3, +5.8, +3.8, +2.1, +2.5, +2.7, +1.6, +4.6, +2.4 and +5.3 with the plane alone (positive: corners darker). NGC 2244, M 31 and M 42 are identical to the plane-only picture. The reference picture with GraXpert was not remade, because GraXpert and Cosmic Clarity were not run on the library. Sample size: one stack for each target. Uncertainty: the corner values are medians of about 1000 pixels each; the bin-median noise corresponds to about 1 level. Data split: the 0.2% and 1.2% limits were read from the same 13 stacks they are applied to.
  Color gradient check, NGC 7023 (Nikon D5300, 405 mm), 2026-11-23: the restacked file (two exposure groups combined) reads a tilt of 1.5%, which cancels between the groups, so the tilt gate alone chose the plane. The corner change of a free plane plus `d2 * r^2 + d4 * r^4` fit to the sky bins was +20.0% in red, -5.7% in green and -1.8% in blue (a spread of 26%). Median of the four 10% corners over the center, red, green, blue: stack 1.16, 0.97, 0.98; after the plane alone 1.16, 0.97, 0.98; after GraXpert 1.00, 1.00, 1.00. The October stack, with the same red rise (1.2 to 1.3), read a tilt of 9.0% and went to GraXpert. The other color stack with a radial fit, M 31, is above the tilt limit already. Monochrome stacks have one channel and are not affected. Not checked on any other color stack, because the library has no other one under the tilt limit.

- **Verdict:** Pass. NGC 2244 keeps its ring profile on the plane path, and the limit lies in the gap of the stacks' own sky tilts (2.6% and 3.8%). The reduced acceptance criterion no longer tests the limit against GraXpert's model. GraXpert's moat is small on the two stacks measured (0.18% and 0.05% of the sky level).
- **Limits:** GraXpert's picture was measured on two stacks, both below the limit, so what GraXpert does to a stack above the limit is as before and not shown here. The moat it makes on NGC 2244 is 0.18% of the sky level, so the case for the plane over GraXpert rests on a small effect. The color stacks that read 2.4% and 2.6% sit near the limit and are on the plane path with a plane residual near 1%, which was not compared with a GraXpert model. The pictures were not compared by eye, and the size of the dark moat in the finished picture was not measured on a plane-path picture, because the previews were not remade on the library. Large nebulae that fill more than half the frame leave few sky bins; the measure then fails and GraXpert runs, as before. The radial part cannot be told from a faint nebula glow that fades toward the edges and is smaller than 1.2% at the corners: the worst case is a radial subtraction of that size. NGC 4438 and NGC 1893 are 1.5 to 2 levels too bright at the extreme corners after the fit, and M 45 stays 2 levels too dark there, because a reflection nebula takes the sky bins of one side. The finished pictures were not remade with the radial part on the library, and Cosmic Clarity and the star toning were not part of the check.
- **To tune for your setup:** Raise `stacking.sky_plane_gradient_limit` if stacks with a bright star or a mild glow should take the plane path too; lower it to send more stacks to GraXpert. Remake the preview of a stack whose picture shows a moat or a visible tilt, and read `settings_used.background`.
- **Regenerate with:** No script in the repository. The measurement is the call in the procedure, run over every stack of the library.
- **Guarded by tests:** `astrometricslib/pipelines/stacking/test/test_sky_plane.py` (the plane path, no ring, the strong-gradient path) and `astrometricslib/pipelines/stacking/test/test_stack_preview.py`.
- **Raw record:** None kept.

### STK-62

**The color picture of a monochrome stack, with its color taken from a color stack of another setup**

- **Claim:** A color stack of the same target from another camera or optic can color the monochrome stack's picture without blurring it. Siril's plate solutions of the two stacks (Gaia catalog, distortion terms of order 3) put the color stack on the monochrome grid to about half a pixel or better, and only the color stack is resampled. Each star's color, measured as a number on the linear color stack and white-balanced on stars with the Sun's Gaia color, follows Gaia's `BP - RP` closely enough to paint each star its own color, inside the monochrome star only.
- **Settings it supports:**
  - tuned parameter `stacking.color_preview_maximum_alignment_rms_pixels` = 1.0 in `pipelines/stacking/post_processing/color_from_other_stack.py`: the largest combined fit residual of the two plate solutions, in monochrome pixels, for which the picture is made. Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.stacking.post_processing.color_from_other_stack.COLOR_PREVIEW_MAXIMUM_ALIGNMENT_RMS_PIXELS -->
  - tuned parameter `stacking.color_preview_minimum_coverage` = 0.95 in the same file: the least share of the monochrome frame the color stack must cover. Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.stacking.post_processing.color_from_other_stack.COLOR_PREVIEW_MINIMUM_COVERAGE -->
  - tuned parameters `stacking.color_preview_chroma_blur_pixels` = (3.0, 2.0), `stacking.color_preview_color_fade` = (2.0, 8.0, 6.0), `stacking.color_preview_nebula_chroma_gain` = 1.25, `stacking.color_preview_lightness_ratio_limits` = (0.5, 2.0) and `stacking.color_preview_star_core_taper` = (25.0, 0.35) in the same file: the blur of the color channels, where the extended color fades in, its strength and how star cores fade to white. Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.stacking.post_processing.color_from_other_stack.COLOR_PREVIEW_CHROMA_BLUR_PIXELS --> <!-- impl: astrometricslib.pipelines.stacking.post_processing.color_from_other_stack.COLOR_PREVIEW_COLOR_FADE --> <!-- impl: astrometricslib.pipelines.stacking.post_processing.color_from_other_stack.COLOR_PREVIEW_NEBULA_CHROMA_GAIN --> <!-- impl: astrometricslib.pipelines.stacking.post_processing.color_from_other_stack.COLOR_PREVIEW_LIGHTNESS_RATIO_LIMITS --> <!-- impl: astrometricslib.pipelines.stacking.post_processing.color_from_other_stack.COLOR_PREVIEW_STAR_CORE_TAPER -->
  - tuned parameters `stacking.color_preview_sky_noise_multiple` = 2.0, `stacking.color_preview_sky_tint_limits` = (0.002, 0.03), `stacking.color_preview_sky_tint_smoothing` = (150.0, 0.05) and `stacking.color_preview_halo_widths` = 2.0 in `pipelines/stacking/post_processing/color_from_other_stack.py`: how close to their own sky level, in sky spreads, both starless pictures must be for a pixel to sample the color picture's sky tint; the tint below which none is taken away at a pixel and the most taken away; the width, in monochrome pixels, of the smoothing that turns the sampled tint into a map, and the share of sky under that smoothing below which the map blends toward the frame-wide tint; and how far past each star, in color-stack star widths, the extended color is replaced by the color just beyond. Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.stacking.post_processing.color_from_other_stack.COLOR_PREVIEW_SKY_NOISE_MULTIPLE --> <!-- impl: astrometricslib.pipelines.stacking.post_processing.color_from_other_stack.COLOR_PREVIEW_SKY_TINT_LIMITS --> <!-- impl: astrometricslib.pipelines.stacking.post_processing.color_from_other_stack.COLOR_PREVIEW_SKY_TINT_SMOOTHING --> <!-- impl: astrometricslib.pipelines.stacking.post_processing.color_from_other_stack.COLOR_PREVIEW_HALO_WIDTHS -->
  - tuned parameters `stacking.color_preview_footprint_noise_multiples` = (3.0, 2.5), `stacking.color_preview_aperture_fwhm_multiple` = 1.6, `stacking.color_preview_aperture_radius_range_pixels` = (6.0, 12.0), `stacking.color_preview_crowded_aperture_pixels` = 5.0, `stacking.color_preview_sky_ring_gaps_pixels` = (4.0, 10.0), `stacking.color_preview_blend_fraction` = 0.15, `stacking.color_preview_color_index_error_limit` = 0.10, `stacking.color_preview_saturation_shares` = (0.85, 0.5), `stacking.color_preview_wing_radii_pixels` = (6.0, 16.0, 22.0, 30.0), `stacking.color_preview_wing_calibration` = (97.0, 0.03), `stacking.color_preview_resampling_noise_factor` = 1.5 `stacking.color_preview_gaia_match_pixels` = 2.0 and `stacking.color_preview_red_wide_tolerance` = 0.15 in `pipelines/stacking/post_processing/star_color_measurement.py`: the star footprints, the photometry circle and ring, the blend, saturation and wing rules, the Gaia pairing, and how much wider than green the color stack's red stars may be before a saturated star's wing color is not used. Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.stacking.post_processing.star_color_measurement.STAR_FOOTPRINT_NOISE_MULTIPLES --> <!-- impl: astrometricslib.pipelines.stacking.post_processing.star_color_measurement.STAR_APERTURE_FWHM_MULTIPLE --> <!-- impl: astrometricslib.pipelines.stacking.post_processing.star_color_measurement.STAR_APERTURE_RADIUS_RANGE_PIXELS --> <!-- impl: astrometricslib.pipelines.stacking.post_processing.star_color_measurement.STAR_CROWDED_APERTURE_PIXELS --> <!-- impl: astrometricslib.pipelines.stacking.post_processing.star_color_measurement.STAR_SKY_RING_GAPS_PIXELS --> <!-- impl: astrometricslib.pipelines.stacking.post_processing.star_color_measurement.STAR_BLEND_FRACTION --> <!-- impl: astrometricslib.pipelines.stacking.post_processing.star_color_measurement.STAR_COLOR_INDEX_ERROR_LIMIT --> <!-- impl: astrometricslib.pipelines.stacking.post_processing.star_color_measurement.STAR_SATURATION_SHARES --> <!-- impl: astrometricslib.pipelines.stacking.post_processing.star_color_measurement.STAR_WING_RADII_PIXELS --> <!-- impl: astrometricslib.pipelines.stacking.post_processing.star_color_measurement.STAR_WING_CALIBRATION --> <!-- impl: astrometricslib.pipelines.stacking.post_processing.star_color_measurement.STAR_RESAMPLING_NOISE_FACTOR --> <!-- impl: astrometricslib.pipelines.stacking.post_processing.star_color_measurement.STAR_GAIA_MATCH_PIXELS --> <!-- impl: astrometricslib.pipelines.stacking.post_processing.star_color_measurement.STAR_RED_WIDE_TOLERANCE -->
  - tuned parameter `stacking.color_preview_saturated_halo_radii` = 2.0 in `pipelines/stacking/post_processing/color_from_other_stack.py`: how far past the footprint of a saturated star with an untrusted wing its color skirt is replaced, in radii of that footprint. Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.stacking.post_processing.color_from_other_stack.COLOR_PREVIEW_SATURATED_HALO_RADII -->
  - on/off: config key `[Processing.Siril] preview_color_from_other_stack_enabled` (default `true`). Relation: sanity check only; it turns the step off and decides nothing else. <!-- impl: astrometricslib.foundation.config.AppConfiguration.get_preview_color_from_other_stack_enabled -->
- **Status:** Partly measured. The method was measured on one pair of stacks of one target (M 27, ZWO ASI533MM luminance at 405 mm with a Nikon D5300 at 405 mm), with prototype code that this module ports. The sky graying and the halo fill were then checked on scratch copies of seven targets, five of them with the Nikon at 300 mm. The alignment was replaced on 2026-11-28 by Siril plate solutions and measured again on three pairs (see Our result); the star colors against Gaia were checked on M 27 only. The sky tint map was checked on five targets (M 101, M 81, M 31, M 27, M 45); its width and coverage limit are design estimates from those runs.
- **Data you need:** A target with a monochrome stack and a color stack from another setup, both with their finished pictures (`<stack stem>_processed.fits`) and plate solutions, and the Gaia colors of the field in the stored catalog answers (or a working connection to the ESA Gaia archive).
- **Procedure:**
  1. Make the monochrome stack's preview again, which also makes its color picture, or call the step on the two stacks as below. This uses internal functions, which can change between releases. Run it on a copy of the library: it writes the color picture beside the monochrome stack.
  2. Read `<stack stem>_color_preview.json`: the alignment residuals, the coverage, the star counts by color source and the check against Gaia.
  3. Compare `<stack stem>_color_preview.jpg` with the monochrome and color pictures by eye, at full size, on the nebula and on a star-rich corner.

  ```python
  from astrometricslib.foundation.config import get_configuration
  from astrometricslib.pipelines.stacking.post_processing.color_from_other_stack import (
      ColorStackChoice,
      write_color_preview,
  )

  mono = "M_27_L_Stacked_ZWO_ASI_533MM_Pro_405mm.fits"
  color = "M_27_NONE_Stacked_Nikon_DSLR_DSC_D5300_405mm.fits"
  choice = ColorStackChoice(color, color.replace(".fits", "_processed.fits"), "Nikon@405mm", "Nikon", 405.0)
  outcome = write_color_preview(mono, choice, get_configuration().get_siril_executable())
  print(outcome.summary())
  print(outcome.record["alignment"], outcome.record["stars"].get("gaia_check"))
  ```

  `processing.enhancement.run` runs the same step after the monochrome picture and returns `color_preview_path` and `color_preview_note`. <!-- impl: astrometricslib.pipelines.stacking.post_processing.preview_remake.enhance_target -->
- **Acceptance criterion:** Set before the run: the alignment residual is below 1 pixel on both color images and the coverage is 100% for a pair of stacks at one focal length; the measured color index correlates with Gaia `BP - RP` at r of at least 0.9; and by eye no colored halo lies around a star and the sky stays gray.
- **What to look at:** The combined fit residual of the two Siril solutions, in monochrome pixels (the record's `alignment.combined_residual_pixels`); the covered share of the monochrome frame; the Pearson r and the robust scatter, in magnitudes, of the measured instrumental `B - R` color against Gaia `BP - RP`; and the number of stars per color source (measured, measured from the wing, Gaia, gray, smoothed pixel color).
- **Our result:** M 27, ZWO ASI533MM luminance at 405 mm with Nikon D5300 at 405 mm, 2026-11-25, prototype code. Alignment residual 0.38 to 0.50 pixels (the color picture and the linear color stack), coverage 100%. 5,058 stars had a measured color, 23 more were measured from the wing of a saturated core, and 2,076 took a Gaia color; the white balance used 239 sun-like stars. The measured `B - R` against Gaia `BP - RP` over 3,326 stars: r = 0.93, robust scatter 0.12 magnitude. The wing-to-total color offset scattered by 0.26 magnitude over 459 stars. The Nikon star widths were 5.3, 5.6 and 5.8 pixels in red, green and blue, which set the circle to 8 pixels. The extended color was full on 15% of the frame and absent (gray sky) on 68%. The run took about 1.5 minutes and 2.3 GB of memory, StarNet included. Then, 2026-11-25, scratch copies of M 27 and M 31 (Nikon at 405 mm) and M 42, M 45, M 81, M 101 and M 13 (Nikon at 300 mm, a scale ratio of 1.42). Before the alignment changes, M 42 and M 45 were skipped: the ZWO stars of both are about 7 pixels wide, and a 3.5 pixel template found 5 stars on M 42; on M 45 the two plate solutions disagree by about 10 pixels, more than the 8 pixel pairing radius; and both monochrome frames lie off the center of the Nikon frame, so the distortion fit lacked pairs in one quarter. With the measured star width, the shift vote and the fit about the shared area, all seven align below 1 pixel: 0.10 to 0.20 (405 mm) and 0.51 to 0.89 pixels (300 mm), with 500 to 1,700 pairs. The Nikon 300 mm color pictures of M 101, M 13 and M 81 had a sky 1 to 1.5 levels (of 255) redder than green, and 2 to 4 levels within 10 pixels of a star; after the sky graying and the halo fill, the excess is 0.3 to 0.7 levels at every distance. Saturated stars, M 45, ZWO ASI533MM luminance at 405 mm with Nikon D5300 at 300 mm, 2026-11-25, scratch copies: the color stack's red stars were 1.22 times as wide as its green ones (second-moment widths 9.1, 7.48 and 6.81 pixels), and the bright Pleiades, hot B stars, came out red and magenta, mostly from the pieces of each star's glow that the footprint search cut into stars of their own and measured on the red wing. With the wing not trusted, 64 of 162 saturated stars took a catalog color, 98 were left white and none used the wing; 118 glow pieces took their star's color. The mean red, green and blue (0 to 1) within 15 pixels of the 10 brightest Pleiades went from 0.931, 0.890, 0.904 to 0.898, 0.900, 0.924, and the mean red minus green 10 to 30 pixels from them from about +15 to about 0 levels of 255. The red-over-green width ratio was 0.94 (M 27) and 1.14 (M 31) for the Nikon at 405 mm, and 0.97 to 1.25 for five targets at 300 mm (M 13, M 81, M 101, M 45, M 42). The line from `B - V` to `BP - RP` was checked against 2,931 stars with V brighter than 11 that have both colors in the stored catalog answers. Sky tint under the object, 2026-11-25, scratch copies, the step's own functions stage by stage: the M 101 galaxy (Nikon at 300 mm) came out brown-pink. Its light in the Nikon stack is only 1 to 6% of the sky, and the Nikon stack has a broad glow around the galaxy, 32 to 69% as bright as the arms (the ZWO stack: 1 to 4%), with the sky's color. After GraXpert the Nikon picture's sky was red around the galaxy (map under the arms: red +2.4, blue -1.5 levels of 255; frame-wide +1.0 and -0.5). StarNet changed nothing (0.1 level) and the lightness scaling did not raise the color (ratio 0.93); the tint, taken away only on the sky, stayed on the galaxy while the sky around it faded to gray, so the arms' red over green above the nearby sky went from 1.07 in the Nikon picture to 1.19. With the tint map taken away everywhere, the mean red minus green (levels of 255) of the object's faint, middle and bright bands, and their color strength (CIE chroma): M 101 +5.2, +5.8, +8.4 to +2.4, +2.2, +4.4 (chroma 3.6 to 4.6, now 2.4 to 3.0); M 81 +6.3, +10.6, +14.3 to +3.5, +6.6, +10.7, its core still yellow (blue minus green -12.7); M 27 (405 mm, a cyan sky) -24.1, -36.6, -41.2 to -21.3, -33.9, -38.5 (chroma 12.5 to 17.4, now 11.7 to 16.6); M 31 and M 45 unchanged (every tint below the floor). The sky stayed within 0.7 level of gray on all five. The map's red minus green against the frame-wide value scattered by 0.31 (M 31) to 1.06 levels (M 81) at a sky coverage of 0.05 to 0.20, by 0.55 to 0.79 at 0.01 to 0.05, and by 1.14 (M 31) to 1.69 (M 45) below 0.01. Alignment by Siril plate solutions, 2026-11-28, on copies of the M 27 and M 81 stacks (ZWO L at 405 mm with Nikon D5300 stacks at 300 and 405 mm), replacing the star-matched fit: Siril solved both stacks again (`-force`, order 3, the offline Gaia catalog) in about 4 to 6 seconds for the pair, and the color plane was read onto the luminance stack's grid in about 2 seconds, against 14 to 15 seconds before. Leftover offset, median in pixels, by phase correlation in 512 pixel tiles (a method that does not use our star finder, with the luminance blurred to the color stack's star width, 3.5 pixels at 300 mm) and by star centroids: M 27 with the Nikon at 300 mm, tile 0.57 and centroid 0.37, against tile 0.39 and centroid 0.83 for the earlier alignment on the same files; M 27 at 405 mm, tile 0.10 and centroid 0.12, against 0.15 and 0.18; M 81 at 300 mm, tile 0.36 and centroid 0.44, against 0.42 and 0.58. The tile number depends on the blur: at a blur of 1 pixel the M 27 300 mm median is 1.5 (centroid 0.70) for the new alignment and 0.95 (centroid 1.12) for the earlier one, because wide and narrow stars differ in shape, so the two methods disagree on that pair and its leftover is not settled to better than 0.5 pixel. The same color data read onto the luminance grid by Siril's own apply step and by this module agree to 0.24 pixel (median, 0.31 at the 90th percentile) at 300 mm and 0.01 pixel at 405 mm, so no half-pixel convention error enters. The fit residuals of the solves were 0.19 arcsecond (luminance, 1,480 matched stars), 0.71 arcsecond (Nikon 300 mm, 1,374 stars) and 0.21 arcsecond (Nikon 405 mm, 1,370 stars), a combined 0.38 pixel at 300 mm and 0.15 pixel at 405 mm. The plate solutions stored in the stack headers differed from Siril's by up to 43 pixels at the corners of the 300 mm stack. Coverage was 100% in all three pairs. Not measured: other targets and a stack Siril cannot solve.
- **Verdict:** Pass. Both residuals are below 1 pixel, the coverage is full and r is above 0.9 on the one pair measured.
- **Limits:** The Gaia check was made on one target and one pair of setups at the same focal length, with prototype code; on the 300 mm pairs r was 0.66 to 0.68. A color stack that covers part of the frame and a field with few stars were not tried. The sky tint is taken away under a nebula or galaxy too, on the assumption that a tint in the sky near an object is also in the object's light; an object whose faint outer light passes as sky, or one with a halo of its own color wider than the map, loses that color as a tint. Inside a large object, far from sky, the frame-wide tint is used, so a tint that changes under the object is not followed there. M 101 keeps a slightly warm disk (red over green 1.06 above the nearby sky) where the true galaxy is bluish: the 300 mm Nikon stack is shallow, and the glow around the galaxy is as bright as its arms. The tuned widths and blur assume pixel sizes near those of this pair. The color picture was judged by eye by one person. When the Gaia colors cannot be had, the median star is taken as white, which was not measured. A saturated star's wing is judged by one ratio of median star widths, measured on unsaturated stars inside 10 pixels; M 31 (1.14) lies just under the limit of 1.15, and the far red skirt of a bright star is not in that measure. A saturated star whose catalog position lies outside its photometry circle, or that has no catalog `B - V`, is white; on M 45 that left Electra and HD 23753 white, and Electra keeps the violet tint of the color picture around it. Method changes of 2026-11-26, not yet measured again on M 27: the white point is the library's one (STK-D86: Gaia stars like the Sun, its measuring circle scaled by the star width and its sigma-clipped sky ring), where it was the median of this step's own measured sun-like stars (circle of 1.6 red widths, plain median ring); without Gaia colors the stars are left gray and the record says the colors are uncalibrated, where the median star was taken as white; the color stack's star widths, which `stacking.color_preview_red_wide_tolerance` judges, are the widths of the star width matching (STK-63), where they were a second moment with the pixels below the sky clipped to zero, which reads wide.
- **To tune for your setup:** Read the record of a color picture made from your stacks. If the step fails with a Siril solve reason, solve the stack by hand and check Siril's star catalog is installed; if it is skipped for a poor fit, read the matched star counts and residuals of both stacks in the record. If the sky looks colored, raise the first number of `stacking.color_preview_color_fade`; if faint nebula stays gray, lower it. If the stars' colors look weak or strong against Gaia, compare the slope of the Gaia check with 1.
- **Regenerate with:** No script in the repository. The measurement is the call in the procedure.
- **Guarded by tests:** `astrometricslib/pipelines/stacking/test/test_color_from_other_stack.py` (the skip and the failure of a stack Siril cannot solve, a star's color painted only in its monochrome footprint, a saturated star with a red-wide wing taking its catalog color or white, the skips for no color stack, poor coverage and the switch).
- **Raw record:** None kept in the repository; the prototype's numbers are those above.

### STK-63

**Matching the star widths of a color stack's channels before its picture is made**

- **Claim:** Behind the Nikon D5300's 300 mm lens the red (and on some nights the blue) star image is wider than the green one, which gives every star an orange-red ring after the stretch and puts a red haze over a galaxy. A Wiener filter built from the stack's own average stars sharpens the wide channel to green's width to within about 5%, which removes the ring, without blurring green and blue. Behind the 405 mm telescope the widths already agree, and the picture is left as it was.
- **Settings it supports:**
  - tuned parameter `stacking.star_width_match_ratio_limits` = (1.10, 2.0) in `pipelines/stacking/post_processing/star_width_match.py`: the width ratio to green above which a channel is sharpened, and the ratio above which nothing is changed. Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.stacking.post_processing.star_width_match.STAR_WIDTH_MATCH_RATIO_LIMITS -->
  - tuned parameters `stacking.star_width_match_star_selection` = (4.0, 20.0, 25.0, 0.5), `stacking.star_width_match_radii_pixels` = (10.0, 12.0, 15.0) and `stacking.star_width_match_minimum_stars` = 30 in the same file: which stars are measured (finder width, peak in noise widths, isolation, share of the brightest value), the measuring circle and sky ring, and the fewest stars. Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.stacking.post_processing.star_width_match.STAR_WIDTH_MATCH_STAR_SELECTION --> <!-- impl: astrometricslib.pipelines.stacking.post_processing.star_width_match.STAR_WIDTH_MATCH_RADII_PIXELS --> <!-- impl: astrometricslib.pipelines.stacking.post_processing.star_width_match.STAR_WIDTH_MATCH_MINIMUM_STARS -->
  - tuned parameters `stacking.star_width_match_regularization` = 1e-3, `stacking.star_width_match_grid` = 3 and `stacking.star_width_match_bright_star_guard_pixels` = (12.0, 25.0) in the same file: the filter's noise term, the grid of regions that each get their own filter, and how far around a saturated star the channel takes green's shape instead of the filter. Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.stacking.post_processing.star_width_match.STAR_WIDTH_MATCH_REGULARIZATION --> <!-- impl: astrometricslib.pipelines.stacking.post_processing.star_width_match.STAR_WIDTH_MATCH_GRID --> <!-- impl: astrometricslib.pipelines.stacking.post_processing.star_width_match.STAR_WIDTH_MATCH_BRIGHT_STAR_GUARD_PIXELS -->
  - on/off: config key `[Processing.Siril] preview_star_width_match_enabled` (default `true`). Relation: sanity check only; it turns the step off and decides nothing else. <!-- impl: astrometricslib.foundation.config.AppConfiguration.get_preview_star_width_match_enabled -->
- **Status:** Partly measured. The widths were measured on the 24 Nikon D5300 color stacks in the library that have measurable stars; the methods were compared on M 45 and NGC 7023 at 300 mm; the full preview chain was run on scratch copies of five stacks (four at 300 mm, one at 405 mm). The picture was judged by eye by one person, and only one camera and two optics were tried.
- **Data you need:** A color stack (three planes, linear) with at least 30 bright, isolated, unsaturated stars, ideally one behind a camera lens and one behind a telescope.
- **Procedure:**
  1. Measure the channel widths of each color stack and run the step on a copy. This uses internal functions, which can change between releases.
  2. Make the preview of a scratch copy of the stack with the step on, and read `settings_used.star_width_match` in `<stack stem>_preview_settings.json`.
  3. Compare the stretched picture (`<stack stem>_processed.fits`) with the one made without the step: the red-minus-green color in rings 1 to 3, 3 to 6 and 6 to 10 pixels around isolated unsaturated stars, less that of the ring from 12 to 16 pixels; the sky noise on true sky; and crops by eye.

  ```python
  from astropy.io import fits
  from astrometricslib.pipelines.stacking.post_processing.star_width_match import match_star_widths

  with fits.open("M_45_NONE_Stacked_Nikon_DSLR_DSC_D5300_300mm.fits", memmap=False) as hdul:
      image = hdul[0].data.astype("float32")
  matched, result = match_star_widths(image)
  print(result.record())
  ```

- **Acceptance criterion:** Set before the run: after the step each sharpened channel is within about 5% of green's width; the red-minus-green ring color 3 to 10 pixels out falls by more than half; the sky noise of the sharpened channel at the same stretch rises by no more than 10%; and the 405 mm pictures are not changed.
- **What to look at:** The channels' star widths (the second moment inside 10 pixels as a full width at half maximum) and their ratios to green; the ring colors in levels of 255; the high-pass sky noise of each channel on true sky in levels of 255; the white-balance gains.
- **Our result:** Read-only runs of 2026-11-25 on scratch copies, with the library's code.
  - *Widths over the library.* Behind the 405 mm telescope (11 stacks) red read 0.92 to 0.97 of green except M 31 (1.07), blue 0.99 to 1.05. Behind the 300 mm lens (13 stacks) 12 have a channel from 1.12 to 1.38 (red: NGC 7023 1.12, NGC 1499 1.19, M 16 1.23, M 31 1.26, NGC 7000 1.27, M 101 1.29, M 45 1.35, M 42 1.38; blue: M 1 1.18, M 81 1.21, M 67 1.21, M 13 1.22); M 27 at 300 mm read 0.91 and 1.05. The extra red width, as a Gaussian sigma, changed by about 15% across a 3 by 3 grid (M 45 1.9 to 2.4 px, NGC 7023 1.0 to 1.5 px).
  - *Methods compared (M 45 center 2000 by 3000 px, then the whole of NGC 7023; half the stars built the filter, the other half tested it).* Before: red/green 1.35 (M 45), 1.12 (NGC 7023). Richardson-Lucy deconvolution of red with a Gaussian kernel: 1.08, 1.11 and 1.20 after 5, 10 and 20 iterations, ringing around the stars, red sky noise up 18 to 59%. Blurring green and blue to red's width with filters from the average stars: 1.01 on both, but green's and blue's sky noise fell by 39% to 68% (the detail was smoothed away). Wiener filter from the average stars, noise term 1e-4, 3e-4, 1e-3: 1.047, 1.047, 1.055 (M 45, red sky noise +27%, +19%, +6%) and 1.017, 1.015, 1.018 (NGC 7023, +4%, -2%, -10%). The Wiener filter with 1e-3 was chosen. One filter for all of M 45 left 0.75 to 1.14 in the nine regions; a filter per region left 0.93 to 1.06.
  - *Bright stars.* Before the step, red over green around three saturated M 45 stars ran from 0.5 to 2.1 out to 30 px (the red skirt peaks 9 px out). Keeping the old red within 4 px of the flat core, fading to the filter by 10 px, gave 0.7 to 1.9 with a dip to -0.2 at 18 px (a cyan and a red ring after the stretch). Green's shape with the typical star's color within 12 px, fading to the filter by 25 px, gave 0.5 to 0.9 with no ring. Using each star's own color instead read too red (more of the narrow green star is cut flat), and a blue star came out pink.
  - *Full preview chain, library picture (before) against the new code (after).* Widths red, green, blue in px; ring red-minus-green at 1-3/3-6/6-10 px in levels of 255; sky noise of the stretched picture (red, green, blue):

    | Stack | Widths before | Widths after | Rings before | Rings after | Sky noise before | Sky noise after |
    | --- | --- | --- | --- | --- | --- | --- |
    | M 45, 300 mm | 7.51, 5.56, 5.23 | 5.66, 5.56, 5.23 | -3.2, 11.2, 7.7 | 6.8, 1.4, -0.9 | 8.3, 3.1, 4.0 | 8.8, 3.6, 4.5 |
    | NGC 7023, 300 mm | 6.71, 5.99, 6.09 | 6.16, 5.99, 6.09 | 5.0, 9.9, 3.7 | 6.4, 1.8, 1.6 | 7.7, 3.7, 4.8 | 6.8, 4.4, 5.6 |
    | M 101, 300 mm | 8.02, 6.35, 5.88 | 6.37, 6.35, 5.88 | -8.2, 5.4, 7.6 | 1.9, 0.0, -2.4 | 9.3, 3.5, 4.3 | 7.3, 5.0, 5.7 |
    | M 81, 300 mm (blue sharpened) | 5.06, 5.06, 6.15 | 5.06, 5.06, 5.30 | 0.4, -0.5, -0.1 | 0.8, -0.5, -0.2 | 8.3, 3.7, 5.1 | 9.7, 4.5, 4.0 |
    | M 27, 405 mm (skipped) | 5.51, 5.91, 6.01 | unchanged | 3.7, -1.3, -0.5 | 3.9, -1.2, -0.5 | 8.0, 3.6, 4.0 | 8.0, 3.6, 4.0 |

    With the step off (M 45, M 101) the rings and the sky noise matched the library pictures to 0.1 level, so the differences above come from the step and the new sky sample. The sharpened channel's linear sky noise changed by -14% to +3%; the filter also lowers the sky noise of the mean of the channels that the stretch measures (M 45 8.1e-5 to 7.0e-5, M 101 2.5e-5 to 1.9e-5), so the stretch lifts the picture harder and green's and blue's grain shows 16% to 43% more. The galaxy band of M 101 (the brightest 3% of the smoothed central picture, stars removed) read red minus green 13.8 levels before, 9.2 with the new sky sample alone and 5.8 with the step, so the step took a further 3.4 levels of red haze off the galaxy. M 81 has no wide red (red over green 1.00) and its band went from 8.0 to 5.1, from the sky sample. The Gaia archive did not answer during the NGC 7023 run, so its white-balance check did not run. Crops of each run were kept in the scratch folder, not in the repository.
- **Verdict:** Pass. The sharpened channels end at 1.00 to 1.05 of green's width, the ring color 3 to 10 px out fell from 3.7 to 11.2 levels to within 2.4 levels of zero, the red sky noise at the same stretch rose by 3% at most, and M 27 at 405 mm was skipped and unchanged.
- **Limits:** One camera and two optics. The filter assumes a round star; the comatic corner stars of the 300 mm lens keep a small one-sided fringe. The stronger stretch that follows the lower measured noise makes the grain of green and blue more visible. Within 25 px of a saturated star the channel takes green's shape and the typical star's color, so a bright star's own color and a faint red neighbor near it are not kept. The tolerance 1.10 sits between the largest 405 mm ratio (1.07) and the smallest 300 mm one (1.12), a narrow margin. Method change of 2026-11-26, not yet measured again: the stars come from the shared star finder (`star_finding`) with its isolation and saturation filters, and a pixel below the sky is no longer counted as zero light in the width (a star whose second moment is not above zero gives no width). The same width now feeds the color picture's red-wide check (STK-62).
- **To tune for your setup:** Read `settings_used.star_width_match` of a preview. If a channel's ratio to green is between 1.0 and the first number of `stacking.star_width_match_ratio_limits` and its stars still show colored rings, lower that number. If the sharpened channel looks grainy, raise `stacking.star_width_match_regularization`; if its stars stay wide, lower it.
- **Regenerate with:** No script in the repository. The measurement is the call in the procedure.
- **Guarded by tests:** `astrometricslib/pipelines/stacking/test/test_star_width_match.py` (a wider red or blue sharpened to green's width, star light and sky level kept, equal or narrower widths left alone, a saturated star without a ring, too few stars, the file step) and `astrometricslib/pipelines/stacking/test/test_sky_levelling.py` (red star skirts kept out of the sky sample).
- **Raw record:** None kept in the repository; the numbers are those above.

### STK-64

**Lining up exposure-group stacks with Siril's plate solutions**

- **Claim:** Siril plate-solves each group stack against the Gaia catalog (`seqplatesolve`, distortion order 3) and moves it onto the reference group's grid (`seqapplyreg`, Lanczos, no clamping). The stars of the lined-up stacks then agree to 0.02 to 0.3 pixel on mono ZWO and Nikon D5300 stacks, as well as the removed star-pattern code did or better, in a third to a twelfth of the time, and the groups the old code left out (M 31's 10, 20 and 30 s groups) are lined up. Siril cannot solve a spectral stack that holds fewer than about 10 stars, nor the Moon; those use the zero-order star and correlation.
- **Settings it supports:**
  - code constant `SIP_ORDER` = 3 in `_internal/drivers/siril/stacking/group_registration.py` (changing it means editing the code). Relation: derived from this entry. <!-- impl: astrometricslib._internal.drivers.siril.stacking.group_registration.SIP_ORDER -->
- **Status:** Measured. Group stacks of mono ZWO ASI533MM, Nikon D5300 (300 mm and 405 mm), sparse imaging fields and spectral stacks, on copies; the Moon and the star-poor spectral groups show where Siril fails.
- **Data you need:** A target stacked in two or more exposure groups (the `groups` folder beside its combined stack), with the plate-solve start position, focal length and pixel size in the group stacks' headers, Siril 1.4 and its Gaia catalog.
- **Procedure:** Run the library's own alignment on the group stacks (an internal function; it reads the files and changes nothing) and measure the offset between each lined-up stack and the reference's, by phase correlation in 512 px tiles (finder free) and by Siril `findstar` pairs of the 1500 brightest stars on one color plane (the green plane for the Nikon).

  ```python
  import glob

  from astrometricslib.foundation.config import get_configuration
  from astrometricslib.pipelines.stacking.processing.siril_group_alignment import align_group_stacks_with_siril

  paths = sorted(glob.glob("/path/to/groups/*.fits"))
  aligned, covered, results = align_group_stacks_with_siril(
      paths, 0, get_configuration().get_siril_executable()
  )
  for path, result in zip(paths, results):
      print(path, result.method, result.matched_stars, result.fit_residual_pixels, result.failure_reason)
  ```

  `align_group_stacks_with_siril` is an internal function, not part of the public API; may change. <!-- impl: astrometricslib.pipelines.stacking.processing.siril_group_alignment.align_group_stacks_with_siril -->
- **Acceptance criterion:** Not recorded (set after the result).
- **What to look at:** The median and 90th percentile of the leftover offset between a lined-up group and the reference, in pixels (lower is better; stars 0.1 px apart blur a star 2.5 px wide by less than 1%); the matched stars and the fit's spread per group; which groups Siril leaves unsolved, and why.
- **Our result:** Siril 1.4.5, `-force`, `-noflip`, offline Gaia catalog, on copies of the group stacks of 2026-11-22 to 2026-11-25. The study (scripts and numbers in `~/.cache/astrometrics/siril-registration-study`) ran Siril's commands directly; NGC 2244, NGC 7023 at 300 mm, Vega, Alnath and the Moon were repeated through the library's own function on 2026-11-28 (code version: branch `182-siril-group-alignment`). Leftover offset, median / 90th percentile, in pixels, with the removed code's number beside it:
  - NGC 2244 (ZWO, 300 s onto 600 s): tiles 0.036 / 0.081 (0.057 / 0.113 before), Siril star pairs 0.022 / 0.050 (0.058 / 0.095 before). 898 and 905 stars matched, fit spread 0.09 px.
  - NGC 7023 at 300 mm (Nikon, green plane, 30, 120 and 181.7 s onto 50.1 s, framed 470 px apart, one group after a meridian flip): star pairs 0.134 / 0.315, 0.067 / 0.141 and 0.085 / 0.192. The removed code gave 0.36 / 0.91 for the 30 s group, and only when the star width recorded for the run fell in a narrow band; at other widths it rejected the group or accepted a 1.9 px error.
  - M 31 at 300 mm (six groups, 10 to 190 s onto 120 s): stars 0.032 / 0.064 (190 s) to 0.22 / 0.57 (10 s); the removed code left out the 10, 20 and 30 s groups and gave 0.60 / 1.4 for the 40 and 60 s groups. NGC 7023 at 405 mm (180 s onto 300 s): 0.081 / 0.184 (0.130 / 0.272 before). Sparse fields: Albireo L 0.18 / 0.35 and 0.21 / 0.42 (0.23 / 0.41 and 0.27 / 0.50 before), Navi L 0.13 / 0.37 (0.155 / 0.38 before).
  - Time for the whole alignment: 2 to 13 s against 8 to 158 s.
  - Spectral stacks, zero-order star leftover: Vega groups from 0.25 s to 5 s (7 of 10 solved) 0.09 to 0.37 px; the 0.02 to 0.1 s groups (1 to 7 stars found) were not solved. Alnath: the 0.1 and 0.25 s groups were not solved (2 and 3 stars) and only the 1.02 s reference solved, so Siril applied nothing and both short groups were shifted by their zero-order stars, leaving 0.014 and 0.093 px. Siril's solutions were about as good as the zero-order shift on Vega, Albireo and Navi and two to three times worse on Alcor and Aldebaran (0.13 to 0.27 px against 0.01 to 0.19 px).
  - Moon (1 and 1.5 s onto 2.48 s): every Siril registration and plate-solve command failed (only crater blobs to match). The correlation shift leaves about 1 px (tiles 1.06 / 1.97 and 1.18 / 1.95 over 29 tiles; shifts (-1.35, 0.75) and (-111.1, -525.0)).
  - Row order (2026-11-28, library copy, M 27 ZWO, five group stacks, Siril 1.4.5): `seqapplyreg` writes a top-down stack with its rows reversed and a sky map that fits the reversed rows, but keeps `ROWORDER = TOP-DOWN`. The determinant of the lined-up sky-map matrix changed sign (+2.84e-7 solved, -2.84e-7 lined up) for all five stacks, the reference too, and a stack read from the lined-up file matched its group stack only after a vertical flip (star-pattern votes 115 to 397 with the flip, 4 without). Siril's `-noflip` made no difference, and stacks written bottom-up came out unchanged. Without a correction the combined M 27 stack had determinant -2.84e-7 and matched the earlier stack only with a mirror (178 of 218 votes with it, 3 without). With `restore_row_order` the new stack has determinant +2.84e-7, the same quarter turn as the earlier stack (180) and 217 votes with no flip; the Nikon 405 mm stack agrees in handedness (+3.07e-7). A color (three-channel) group stack was first left unrepaired, because the repair read its header as three-dimensional and found no sky map; NGC 7023 at 405 mm (Nikon, 300 s and 180 s groups) came out with determinant -3.07e-7 and matched the earlier stack only with a mirror (220 votes with it, 3 without). Read as two-dimensional, the stack has determinant +3.07e-7 and 274 votes with no flip.
  - The library's position map, built from the two plate solutions, reproduces Siril's lined-up image to 0.6% rms (correlation 0.998 to 1.000) on NGC 2244 and NGC 7023, so the group rejection maps and the edge trim follow the stacks.
- **Verdict:** Not judged.
- **Limits:** Copies of a few group stacks of one observer's equipment. The leftover is judged by the stars of the aligned stacks, which Siril's own matching favors a little; the tile metric does not use stars and agrees on the ZWO targets. The NGC 7023 30 s group was not restacked from the raw frames. A spectral group solved on 9 matched stars at fit order 1 (Vega 0.25 s) lined up to 0.09 px against the 0.5 s reference and 0.43 px against the 5 s reference; fewer matches were not tried. Known limit: the star-poor groups the zero-order shift handled left 0.05 to 0.18 px, so a Siril solve at fit order 1 on 9 matched stars can be a little worse. Siril's success alone decides the method (no fit-order rule), and the group's manifest entry shows its fit order and matched stars. The leftover of the Moon is an order of magnitude only (29 tiles).
- **To tune for your setup:** Nothing to tune except `SIP_ORDER`: orders 3, 4 and 5 gave the same offset on the Nikon 300 mm lens, and order 2 left about 3 px.
- **Regenerate with:** No script in the repository. The measurement is the procedure above.
- **Guarded by tests:** `astrometricslib/_internal/drivers/siril/test/test_siril_group_registration.py` (the script, the log reading, one group's failure leaving the others and the row order of a lined-up stack), `astrometricslib/pipelines/stacking/test/test_group_line_up.py` (the choice of method) and `astrometricslib/pipelines/stacking/test/test_group_position_map.py`.
- **Raw record:** None kept in the repository; the study folder holds the scripts and numbers.

### STK-65

**Stars far wider than the target's other frames**

- **Claim:** A frame whose stars are more than 1.6 times wider than the typical star width of the target's frames (same camera, optic and filter, all sessions and exposures) is out of focus or shot in poor seeing. Stacked beside sharp frames, it blurs the stack wherever it is the only frame left after pixel rejection, so the set-aside check moves it and labels it "out of focus". A target whose frames are all soft loses none, because the typical width is its own.
- **Settings it supports:**
  - code constant `WIDTH_OUTLIER_RATIO` = 1.6 in `pipelines/stacking/pre_processing/frame_set_aside.py` (changing it means editing the code). Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.stacking.pre_processing.frame_set_aside.WIDTH_OUTLIER_RATIO -->
- **Status:** Partly measured. The limit comes from stored widths of one library (2 cameras, 32 targets) and was checked on the numbers only, by eye on none of the frames. The cause of the blur on M 81 is supported, not proven (issue 213).
- **Data you need:** Frames of one target with stored `frame.star_width_moffat_px` rows (`astro.quality.frames.record`), ideally two or more sessions of different sharpness.
- **Procedure:**
  1. Read the stored width of every frame of the target.
  2. Judge only the sessions with at least eight frames (the check leaves smaller ones alone). Group them by camera, optic and filter, and take the median width of each group.
  3. Count the frames above 1.6 times that median.

  ```python
  import statistics
  from collections import defaultdict

  from astrometricslib import Astrometrics
  from astrometricslib.pipelines.stacking.pre_processing.frame_set_aside import typical_star_width

  astro = Astrometrics()
  target = astro.targets.get("M 81", required=True)
  settings = {item.id: item.setting for item in astro.quality.records.get_capture_settings()}
  rows = astro.quality.records.query(metric="frame.star_width_moffat_px", target=target)
  # A color frame has one row per plane; take the median of its planes.
  by_frame = defaultdict(list)
  for row in rows:
      by_frame[row.subject.subject_id].append(row)
  # Compared together: one camera, optic and filter. A session is one capture setting on one night.
  groups = defaultdict(lambda: defaultdict(list))
  for frame_rows in by_frame.values():
      subject = frame_rows[0].subject
      setting = settings[subject.capture_setting_id]
      group = (setting.camera, round(setting.focal_length_mm or 0), setting.filter_name)
      session = (setting.exposure_s, subject.observing_night_id)
      groups[group][session].append(statistics.median(row.value for row in frame_rows))
  for group, sessions in groups.items():
      # Only sessions of at least eight frames are judged.
      judged = [width for widths in sessions.values() if len(widths) >= 8 for width in widths]
      typical = typical_star_width(judged)
      if typical is None:
          continue
      print(group, "typical width", round(typical, 2), "limit", round(1.6 * typical, 2))
      for session, widths in sorted(sessions.items(), key=lambda item: item[0][1]):
          if len(widths) >= 8:
              print("   ", session, len(widths), sum(width > 1.6 * typical for width in widths))
  ```

  `typical_star_width` <!-- impl: astrometricslib.pipelines.stacking.pre_processing.frame_set_aside.typical_star_width --> is an internal function, not part of the public API; may change. The set-aside preview (`astro.processing.stacking.predict`, STK-01) shows the same frames with their reasons.
- **Acceptance criterion:** The limit moves most of the blurry frames of a target with a known blurry night, and fewer than about 2% of the frames of single sessions.
- **What to look at:** For each judged session, its median width, the number of frames above the limit, and the camera.
- **Our result:** A read-only run on the stored Moffat widths of the library on 2026-11-29 (3,172 frames of 32 targets; 3,081 of them in sessions of at least eight frames, 715 mono and 2,366 color). Each judged session was compared with the median of the judged frames of its target, camera, optic and filter. Frames set aside:

  | Ratio | Mono (ZWO ASI 533MM), one session (529 frames) | Mono, several sessions (186) | Color (Nikon D5300), one session (370) | Color, several sessions (1,996) | M 81 mono (38 frames) |
  | --- | --- | --- | --- | --- | --- |
  | 1.5 | 10 | 11 | 23 | 332 | 6 |
  | 1.6 | 8 | 11 | 2 | 294 | 6 |
  | 1.75 | 1 | 9 | 0 | 252 | 5 |
  | 2.0 | 1 | 4 | 0 | 143 | 2 |
  | 2.5 | 0 | 0 | 0 | 15 | 0 |

  At 1.6, by target (judged frames, sessions, typical width in pixels, frames set aside):

  | Target | Camera | Frames | Sessions | Typical width | Set aside | Where |
  | --- | --- | --- | --- | --- | --- | --- |
  | M 81 | ZWO | 38 | 2 | 2.23 | 6 | 2026-01-14, 300 s: 3.6 to 4.7 px; the other two (3.2, 3.3) stay |
  | M 81 | Nikon | 160 | 2 | 3.41 | 40 | 2023-10-06 (median 6.3) |
  | NGC 2244 | ZWO | 11 | 1 | 2.44 | 2 | 2026-01-17 |
  | NGC 7023 (300 mm) | Nikon | 421 | 4 | 3.30 | 123 | 2023-10-06 (120 frames, median 7.8), and 3 others |
  | NGC 7023 (405 mm) | Nikon | 107 | 2 | 5.40 | 0 |  |
  | M 51 | Nikon | 37 | 2 | 4.85 | 16 | 2025-03-01 (median 13.7) |
  | NGC 6992 | Nikon | 64 | 2 | 4.33 | 5 | 2024-09-06 |
  | NGC 1893 | ZWO | 48 | 1 | 2.59 | 0 |  |
  | NGC 7000 | Nikon | 83 | 2 | 4.82 | 0 |  |
  | M 31 (300 mm) | Nikon | 412 | 7 | 3.90 | 63 | 2023-10-06 (58 of 69, median 7.1), 2023-07-22 (5) |
  | M 31 | ZWO | 118 | 1 | 1.54 | 0 |  |
  | IC 1396 | Nikon | 39 | 1 | 3.23 | 1 |  |
  | M 27 | ZWO | 77 | 3 | 2.04 | 5 | 2026-09-24 (5 of 33) |
  | M 27 | Nikon | 126 | 3 | 7.30 and 4.30 | 1 |  |
  | M 42 | Nikon | 246 | 4 | 3.37 | 44 | 2023-10-06 (40 of 40, median 6.3), 2023-10-08 (4) |
  | NGC 7331 | ZWO | 123 | 1 | 2.11 | 3 |  |
  | NGC 6888 | Nikon | 156 | 1 | 3.17 | 0 | 19 at 1.5 |
  | M 57 | ZWO | 71 | 2 | 1.92 | 0 |  |
  | NGC 2403 | ZWO | 34 | 1 | 2.06 | 0 |  |
  | NGC 4438 | ZWO | 10 | 1 | 2.32 | 0 |  |

  The M 81 night of 2026-01-14 (Siril's weighted FWHM 6.3 to 10.5 px, the Moffat width 3.2 to 4.7 px) is the case behind the rule. Of its eight 300 s frames, six move at 1.6; at 2.0 only two move, and the patchy star width of the stack would remain. The Nikon night of 2023-10-06 (30 s, 300 mm) appears in four targets (M 31, M 42, M 81, NGC 7023) with a median of 6.3 to 7.8 px against 2.6 to 3.4 px on the other nights of the same targets; the rule moves all of it (258 frames), and so does the M 51 night of 2025-03-01 (16 frames at 13.7 px). Those are whole nights out of focus, not normal seeing.
- **Verdict:** Not judged. The limit was chosen after seeing this library, and no held-out data exists.
- **Limits:** The widths are the library's stored ones, from Moffat fits of 2 x 2 super-pixels for the color camera. The result was not checked by eye frame by frame, and the stack that results was not remeasured; a restack of M 81 on a copy of the library must show the patchiness gone. The typical width is a median, so a target whose blurry frames are half or more of its judged frames has them as the typical width and loses none. Widths are pooled across exposures, so a long exposure blurred by guiding is compared with the sharp short ones. A session with fewer than eight frames is not judged and does not add to the typical width, so only a target with a large sharp session beside the blurry one is caught. Color-camera sessions differ much between nights (manual focus), so on a color target the rule can move whole nights; the frames are only moved, and `restore_set_aside_frames` puts them back. Frames with no stored width are noted in the check's notes and not judged for width.
- **To tune for your setup:** Raise `WIDTH_OUTLIER_RATIO` if whole nights you want in the stack move; lower it (not below 1.5, where a drifting night such as NGC 6888 loses one frame in eight) if blurry frames stay. Re-run the procedure after each change.
- **Regenerate with:** No script; the snippet above on each target. The 2026-11-29 numbers came from the stored `frame.star_width_moffat_px` rows of all light frames, with the same grouping.
- **Guarded by tests:** `astrometricslib/pipelines/stacking/test/test_frame_set_aside_width.py` checks the rule on made-up sessions.
- **Raw record:** None kept in the repository; the study folder of issue 213 holds the widths and the script.

## Design estimates

These tuned values have not been measured. Each is a reasoned choice; the last column says how you could measure it on your data.

| ID | Setting | Value | Where | Risk if wrong | How you could measure it on your data |
| --- | --- | --- | --- | --- | --- |
| STK-D01 | Fewest frames per master calibration frame | 3 | config key `[Processing.Siril] minimum_calibration_frames` | Noisy master calibration frames add noise to every stack. | Build masters from 1, 3, 5 and 10 frames and compare stack noise with `QualityStacks.measure(path, compare_to=...)`; the minimum is where the gain stops mattering. |
| STK-D02 | Rejection limits for bias masters | `rej 3 3` | Siril script in `drivers/siril/stacking/script_builders.py` | Masters with more noise or leftover hot pixels. | Stack masters at 2.5 and 3.5 and compare their noise and hot-pixel counts. |
| STK-D03 | Fewest frames in an exposure group | 5 | code constant `MINIMUM_FRAMES_PER_EXPOSURE_GROUP` in `pipelines/stacking/processing/exposure_groups.py` | Groups that register poorly or reject too many pixels. | Stack groups of 3, 5 and 8 frames with `processing.stacking.run(target, frames=...)` and check the registration share and rejected fraction. |
| STK-D04 | Saturated pixel share that flags a stack | 0.1% | code constant `DEFAULT_SATURATION_FLAG_THRESHOLD` in `pipelines/shared/quality/saturation.py` | Normal stacks flagged as saturated, or saturated stacks missed. | Run `report_gate_limits` across your stacks and see where normal stacks sit. |
| STK-D05 | Flat level limits | 10% and 90% of full scale | code constants `MINIMUM_FLAT_LEVEL_FRACTION`, `MAXIMUM_FLAT_LEVEL_FRACTION` in `pipelines/stacking/pre_processing/flat_calibration.py` | Flats that are too dim or too bright give uneven flatness. | Take flats at 5% to 95% of full scale, stack lights with each, and compare flatness with `QualityStacks.measure(..., compare_to=...)`. |
| STK-D06 | Flat blur width limits | 1 to 8 pixels | code constants `MINIMUM_SMOOTHING_SIGMA_PIXELS`, `MAXIMUM_SMOOTHING_SIGMA_PIXELS` in the same file | Dust shadows blurred away, or noise left in the flat. | Blur a noisy master by several widths and check that dust shadows survive in the stack's flatness measurement. |
| STK-D07 | Dark exposure match; also match of a stored calibration set to a stack | within 0.1 s; within 0.05 s for a stored set | `CalibrationLibrary.select_dark_frames` in `drivers/calibration_library.py`; also `DARK_EXPOSURE_MATCH_SECONDS` <!-- impl: astrometricslib.pipelines.stacking.pre_processing.stack_calibration_health.DARK_EXPOSURE_MATCH_SECONDS --> in `pipelines/stacking/pre_processing/stack_calibration_health.py`; `EXPOSURE_MATCH_TOLERANCE_SECONDS` <!-- impl: astrometricslib.pipelines.stacking.calibration_catalog.EXPOSURE_MATCH_TOLERANCE_SECONDS --> in `pipelines/stacking/calibration_catalog.py` | Mismatched darks over- or under-subtract. | Compare masters of nearby exposures with `CalibrationCatalog.query` and the stack's negative-pixel warning. |
| STK-D08 | Noise penalty that switches on weighting | 1.05 | code constant `MINIMUM_PENALTY_TO_WEIGHT` (STK-07) | Weighting switched on when it does not help, or off when it does. | Stack mixed sessions with P between 1.0 and 1.2 both ways and compare the noise. |
| STK-D09 | Spectral registration share before a retry | 0.9 | code constant `MINIMUM_REGISTERED_FRACTION` (STK-12) | Spectral groups retried too often or too late. | Read the per-group frames stacked and submitted on your spectral sessions. |
| STK-D10 | Brightness-scale pixel method; also fewest pixels; source level; sky clip; sky match between groups: 64 by 64 pixel blocks, at least 0.9 of a block trusted, at least 12 blocks | 20th to 80th percentile; brightest 1%; at least 200 pixels; sources at 10σ; sky clipped at 3σ in up to 5 passes; sky-match blocks of 64 pixels, valid fraction 0.9, minimum 12 blocks | code constants `GAIN_MID_RANGE_PERCENTILES`, `GAIN_BRIGHTEST_FRACTION` in `pipelines/stacking/processing/group_gains.py`; also `GAIN_MINIMUM_PIXELS` <!-- impl: astrometricslib.pipelines.stacking.processing.group_gains.GAIN_MINIMUM_PIXELS -->, `GAIN_SOURCE_SIGMAS` <!-- impl: astrometricslib.pipelines.stacking.processing.group_gains.GAIN_SOURCE_SIGMAS -->, `SKY_CLIP_PASSES` <!-- impl: astrometricslib.pipelines.stacking.processing.group_gains.SKY_CLIP_PASSES -->, `SKY_CLIP_SIGMAS` <!-- impl: astrometricslib.pipelines.stacking.processing.group_gains.SKY_CLIP_SIGMAS --> in `pipelines/stacking/processing/group_gains.py`; also `SKY_MATCH_BLOCK_PIXELS` <!-- impl: astrometricslib.pipelines.stacking.processing.group_sky_matching.SKY_MATCH_BLOCK_PIXELS -->, `SKY_MATCH_BLOCK_VALID_FRACTION` <!-- impl: astrometricslib.pipelines.stacking.processing.group_sky_matching.SKY_MATCH_BLOCK_VALID_FRACTION -->, `SKY_MATCH_MINIMUM_BLOCKS` <!-- impl: astrometricslib.pipelines.stacking.processing.group_sky_matching.SKY_MATCH_MINIMUM_BLOCKS --> in `pipelines/stacking/processing/group_sky_matching.py` | A wrong brightness scale between exposure groups, or a step in level or color where one group's coverage starts. | Compare `measure_group_gains` with `measure_group_gains_with_stars` on imaging groups (STK-19). On NGC 6992 (2026-11-24, saved group stacks of the 2026-11-23 restack, 180 s x 47 and 300 s x 17, lined up with a half turn and a shift of 527 pixels): before, the green channel of the combined image stepped from 43.9 to 46.2 (units of 1e-6 per second) across the edge of the 300 s coverage, a 5% step; after the plane match it stayed within 0.2 of 43.9 (0.5%). Repeat with `combine_exposure_group_images` on the aligned group stacks and compare medians of the rows on both sides of the edge. Each group's sky for the gain is the sigma-clipped median over its usable pixels (covered and not saturated), not over its trusted pixels: a group clipped at zero keeps only 0 to 2% of its pixels as trusted, almost all of them halo and trail, and a sky taken from them read 6 to 60 times too high and wiped out the signal. On Vega's group stacks (read only, 2026-11-28) the 1 s group read a gain of 0.237 and the 0.5 s group 0.165 with the sky over the trusted pixels, against about 1.03 and 0.84 with the sky over the usable pixels (raw ratios 0.88 and 0.73). Partly measured: the fix is checked by unit tests only (`test_exposure_group_star_gains.py`), with no real restack. The ratio itself is still taken over the trusted pixels, a known bias that is left as it is. |
| STK-D11 | Saturation level of a group stack | 0.95 of full scale | code constant `SATURATION_FRACTION_OF_FULL_SCALE` in the same file | Saturated pixels treated as good data, or good pixels masked. | Read the plateau of a saturated star in your group stacks with `estimate_saturation_mask_level`. |
| STK-D12 | Clipping floor for clipped groups | 2 frame-noise widths | code constant `CLIPPING_FLOOR_SIGMAS` in the same file | Clipped groups mis-weighted at faint pixels. | Compare a clipped group with an unclipped one of the same field at faint pixels. The floor chooses the pixels the gain ratio is taken on, not the pixels the group's sky is read from: the sky is read over all usable pixels (see STK-D10 and STK-21; Partly measured, unit tests only). |
| STK-D13 | Session gap for the set-aside check | 4 hours | code constant `SESSION_GAP_SECONDS` in `pipelines/stacking/pre_processing/frame_set_aside.py` | Frames from one session judged against another session's median. | List the gaps between your frames with `QualityFrames.measure(kind="raw_check")`. |
| STK-D14 | Retired: the star-pattern matching constants were removed with the star-pattern search (2026-11-28) | None | None | None: Siril's plate solutions line the groups up ([STK-64](#stk-64)). | None. |
| STK-D15 | Pre-fetch readers | 4 | config key `[Processing] prefetch_workers` | Slow reads on a network drive. | Time a stack with 1, 2, 4 and 8 readers on your network drive; the job log's `Pre-fetch:` line gives the time. |
| STK-D16 | Siril runs at once | 2 | config key `[Processing.Parallelism] max_concurrent_jobs` | Slower stacking or failed Siril runs. | Run `python -m astrometricslib.scripts.benchmark_siril_concurrency --target A --target B --slots 1 --slots 2` and pick the fastest count with no failures. |
| STK-D18 | Flat saturation level | 98% of full scale | code constant `_SATURATED_FRACTION_OF_FULL_SCALE` in `pipelines/stacking/pre_processing/flat_calibration.py` | Saturated flat pixels counted as good, or good ones counted as saturated. | Take flats at rising exposure and note the level where the share of clipped pixels starts to rise. |
| STK-D19 | Raw-frame check: high star count | 1.4 times the batch median | code constant `HIGH_STAR_MULTIPLE` in `pipelines/shared/quality/raw_frame_check.py` | Good frames flagged for a high count, or frames with trails and light leaks missed. | Run the raw check on many clean batches (`QualityFrames.measure(kind="raw_check")`) and set the limit above the largest normal ratio. |
| STK-D20 | Raw-frame check: faint-trail detector | 4 px blocks; 3σ block threshold; 60σ star mask; trail at least 0.25 of the frame diagonal | code constants `TRAIL_BLOCK_PIXELS`, `TRAIL_THRESHOLD_SIGMA`, `TRAIL_STAR_SIGMA`, `TRAIL_MIN_DIAGONAL_FRACTION` in `pipelines/shared/quality/raw_frame_check.py` | Faint trails missed, or star chains and noise flagged as trails. | Add synthetic trails of known brightness to clean frames and count how many `line_trail_px` finds; run it on clean frames to count false trails. |
| STK-D21 | Frame-trend limits (the sky background is trended as a rate in electrons per second per pixel, `sky_rate_e_per_s_per_px`, whenever the frames have stored rates, because it does not depend on the exposure length; the background in ADU is trended only when every frame has the same exposure) | at least 4 frames; at least 70% of steps in one direction; a window of the newest 10 frames; a change of 15% until tuned, then the 95th percentile of the star-width change of the setup's ordinary windows (32% for the ASI 533MM from 556 windows over 26 nights, dry run of 2026-11-16, not written) | code constants `MINIMUM_FRAMES`, `STEADY_STEP_FRACTION`, `TREND_WINDOW_FRAMES` <!-- impl: astrometricslib.pipelines.shared.quality.frame_trends.TREND_WINDOW_FRAMES -->, `TREND_THRESHOLD_PERCENT` <!-- impl: astrometricslib.pipelines.shared.quality.frame_trends.TREND_THRESHOLD_PERCENT --> in `pipelines/shared/quality/frame_trends.py`; `TREND_THRESHOLD_PERCENTILE` <!-- impl: astrometricslib.pipelines.shared.quality.trend_tuning.TREND_THRESHOLD_PERCENTILE --> and `TREND_THRESHOLD_TUNER` <!-- impl: astrometricslib.pipelines.shared.quality.trend_tuning.TREND_THRESHOLD_TUNER --> in `pipelines/shared/quality/trend_tuning.py` | Slow drifts missed, or noise reported as a trend. | Run the trend check on sessions with a known drift (dew, focus) and on steady ones, and count false and missed trends. |
| STK-D22 | Frame measurement job: frames measured at once (worker processes); bias frames read per setting | 4; 5 | code constants `MEASUREMENT_WORKER_COUNT` and `BIAS_FRAMES_FOR_LEVEL` in `pipelines/stacking/frame_measurement_run.py` <!-- impl: astrometricslib.pipelines.stacking.frame_measurement_run.MEASUREMENT_WORKER_COUNT --> <!-- impl: astrometricslib.pipelines.stacking.frame_measurement_run.BIAS_FRAMES_FOR_LEVEL --> | A slow job that makes the app sluggish, a bias level thrown off by one odd frame, or a first stack that waits too long. | Measured 2026-10-22 on the two golden M 13 frames (3008 by 3008 px, 8 frames per row, 12 cores): seconds per frame with 1, 2 and 4 worker threads 14.1, 10.6 and 11.2; with 2 and 4 worker processes 8.8 and 5.9. Threads stop gaining at two because the fitting holds Python's global lock, so the job uses processes. Re-time `QualityFrames.record` on 40 frames with 1, 4 and 8 workers while the app is open; compare the bias level of one setting from 1, 5 and 10 bias frames. |
| STK-D23 | Stack noise measurement: apertures; aperture radius; reference stars; sky ring; clearance from stars; shift search radius; faint-source threshold; smoothing widths; background subtraction width; clearance from faint sources; depth factor for replacing a set; also stars detected; smallest reference aperture; ring fill | 100; 4 px; 10; 7 to 12 px; 24 px; 500 px; 3.5σ; 1.5, 3 and 6 px; 12 px; 13 px; 2; 400 stars; 8 px; 0.9 | code constants `NOISE_APERTURE_COUNT`, `APERTURE_RADIUS_PX`, `REFERENCE_STAR_COUNT`, `RING_INNER_PX`, `RING_OUTER_PX`, `star_clearance_px()`, `SEED_SEARCH_RADIUS_PX`, `FAINT_SOURCE_THRESHOLD_SIGMAS`, `FAINT_SOURCE_SMOOTHING_SIGMAS_PX`, `FAINT_SOURCE_HIGH_PASS_SIGMA_PX`, `faint_source_clearance_px()`, `REPLACEMENT_DEPTH_FACTOR` in `pipelines/stacking/post_processing/aperture_placement.py` (`REPLACEMENT_DEPTH_FACTOR` is in `empty_apertures.py`; `APERTURE_RADIUS_PX`, `RING_INNER_PX` and `RING_OUTER_PX` are in `stack_image.py` and `SEED_SEARCH_RADIUS_PX` is in `stack_noise.py`, same folder) (STK-36) <!-- impl: astrometricslib.pipelines.stacking.post_processing.aperture_placement.star_clearance_px --> <!-- impl: astrometricslib.pipelines.stacking.post_processing.aperture_placement.FAINT_SOURCE_HIGH_PASS_SIGMA_PX --> <!-- impl: astrometricslib.pipelines.stacking.post_processing.empty_apertures.REPLACEMENT_DEPTH_FACTOR -->; also `DETECTED_STAR_COUNT` <!-- impl: astrometricslib.pipelines.stacking.post_processing.aperture_placement.DETECTED_STAR_COUNT -->, `REFERENCE_APERTURE_MINIMUM_RADIUS_PX` <!-- impl: astrometricslib.pipelines.stacking.post_processing.aperture_placement.REFERENCE_APERTURE_MINIMUM_RADIUS_PX --> in `pipelines/stacking/post_processing/aperture_placement.py`; `MINIMUM_RING_FILL` <!-- impl: astrometricslib.pipelines.stacking.post_processing.stack_image.MINIMUM_RING_FILL --> in `pipelines/stacking/post_processing/stack_image.py` | A noisy or biased stack noise value, or apertures placed on the wrong stars. | Repeat the STK-36 run on another target and camera with 50, 100 and 200 apertures, and check the shift against the true star offsets. |
| STK-D24 | Subset stacks: fewest frames in a subset; growth steps | 4; 4 | code constants `MINIMUM_SUBSET_FRAMES`, `DEFAULT_GROWTH_STEPS` (STK-37) | Subsets too small to reject outliers, or a growth curve with too few points. | Stack subsets of 3, 4 and 6 frames and compare how many pixels each rejects. |
| STK-D25 | Odd–even difference noise: fewest frames in each half, counting the shared reference frame | 8 | code constant `ODD_EVEN_DIFFERENCE_MINIMUM_FRAMES_PER_HALF` in `pipelines/stacking/odd_even_difference_run.py` (STK-42) <!-- impl: astrometricslib.pipelines.stacking.odd_even_difference_run.ODD_EVEN_DIFFERENCE_MINIMUM_FRAMES_PER_HALF --> | Halves too small to reject outliers, or with the shared frame too large a part of each half. | Run the job on subsets of 16, 24 and 40 frames of one night and check that the difference noise scaled by the formula stays constant. |
| STK-D26 | Group frame noise `s_g`: clip limit around the median of neighbor differences; also raw frames read per group | 4 rough (median absolute deviation) scales; 3 frames | code constant `NOISE_CLIP_SIGMAS` in `pipelines/stacking/processing/group_gains.py` <!-- impl: astrometricslib.pipelines.stacking.processing.group_gains.NOISE_CLIP_SIGMAS -->; also `FRAMES_SAMPLED_PER_GROUP` <!-- impl: astrometricslib.pipelines.stacking.processing.group_combination.FRAMES_SAMPLED_PER_GROUP --> in `pipelines/stacking/processing/group_combination.py` | Star pixels raise `s_g` in a crowded field (cut too wide), or real noise is cut (too narrow), which moves the group weights. | On synthetic Gaussian noise rounded to steps of 1 and 4 ADU the estimate is within 0.1% of the true value (tests in `test_exposure_groups.py`). On real frames, compare `s_g` with the noise model on star-poor and crowded fields. |
| STK-D27 | Gain and read noise at another offset: which frames may use the entry of the same gain and binning at the nearest other offset | frames with under 20% exact zeros (`CLIPPED_FRAME_ZERO_FRACTION`, [STK-22](#stk-22)) | method `CameraProfile.sensor_noise_for` in `models/camera_profile.py` <!-- impl: astrometricslib.models.camera_profile.CameraProfile.sensor_noise_for --> | The offset is assumed to change neither gain nor read noise. If it does, offset-0 frames get the wrong read noise and sky rate. The photometry and spectroscopy pipelines use the same rule for their reference frame (`frame_is_clipped_at_zero` in `pipelines/shared/quality/clipped_frames.py`). | Measure the gain from flat pairs at both offsets (flats are not clipped), and compare the noise model with the measured frame noise at both offsets. A design check on 2026-11-23 (not a full measurement): on 15 pairs of 60 s offset-0 lights of M 81 (ASI533MM Pro, gain 0, no exact zeros, first percentile 244 to 780 ADU), the measured variance matched the prediction of the offset-10 entry within about 1.2%. |
| STK-D28 | Stack noise plate solution: member frames of the reference group tried when no reference frame is named; then a plate solve of the stack itself (source `PLATE_SOLVE_WCS_SOURCE`, also tried when a frame's solution fails the reference-star check) | 5; one solve | code constant `MEMBER_FRAME_ATTEMPTS` in `pipelines/stacking/post_processing/stack_noise.py` <!-- impl: astrometricslib.pipelines.stacking.post_processing.stack_noise.MEMBER_FRAME_ATTEMPTS --> | Too few: the noise is not measured when the first frames have no solution. Too many: slow on a stack that cannot be solved. | Restack a group target whose reference group dropped a frame, and compare the noise measured through a member frame with the noise of the same stack after it is plate solved. The plate solve of the stack is described in [STK-36](#stk-36). |
| STK-D29 | Capture setting: significant figures kept of the pixel scale (the merge of stored settings follows from it) | 4 | code constant `PIXEL_SCALE_SIGNIFICANT_FIGURES` in `models/quality/capture_setting.py` <!-- impl: astrometricslib.models.quality.capture_setting.PIXEL_SCALE_SIGNIFICANT_FIGURES --> | Too many: one setting splits when headers round differently, and its frames are counted as separate settings. Too few: two optics with close scales merge. | Compare the pixel scales your headers write for one camera and optic, and the scales of your optics. Headers disagreed beyond the sixth figure on M 13 (1.915279 and 1.9152790075, which split one 30 s setting into 40 and 4 frames); four figures is 0.05% near 2 arcsec/pixel, far finer than the 25% between 300 mm and 405 mm. Schema version 4 of the quality store (`QualityStore._migrate_from_version_3`) rounds the stored scales and merges settings that become equal (keeps the smallest id, repoints `quality_measurements.capture_setting_id`); it changes stored data on first open, so back up with `scripts/backup_library_databases.py` first. Design estimate, #134, uncommitted on `134-group-weights-nikon` after dacb635a (2026-10-26); unit tests, not run on the real library. |
| STK-D30 | Reference-star match: largest rotation searched; trial step at the farthest corner; shift and rotation applied as none below; rms above which the fit is poor | 0.5°; 1 px; 0.05 px and 0.001°; 0.5 px | code constants `MAXIMUM_ROTATION_DEG`, `ROTATION_STEP_PX`, `NEGLIGIBLE_SHIFT_PX`, `NEGLIGIBLE_ROTATION_DEG`, `POOR_ALIGNMENT_RMS_PX` in `pipelines/stacking/post_processing/stack_noise.py` (STK-36); the shift is the median over the matched stars; 0.5 px is 1/8 of the 4 px aperture radius, and when a plate-solved aperture set fits worse than that the stack is plate-solved and moved again, and a second fit that also stays above the limit is used anyway with a note saying so and giving its rms, not refused (plate-solved placements fit to 0.00 px; frame-solution fits on real stacks measured 0.18 px on NGC 2244, kept, and 1.42 to 2.11 px on M 27, M 57 and M 81, retried; Design estimate) <!-- impl: astrometricslib.pipelines.stacking.post_processing.stack_noise.MAXIMUM_ROTATION_DEG --> <!-- impl: astrometricslib.pipelines.stacking.post_processing.stack_noise.ROTATION_STEP_PX --> <!-- impl: astrometricslib.pipelines.stacking.post_processing.stack_noise.NEGLIGIBLE_SHIFT_PX --> <!-- impl: astrometricslib.pipelines.stacking.post_processing.stack_noise.NEGLIGIBLE_ROTATION_DEG --> <!-- impl: astrometricslib.pipelines.stacking.post_processing.stack_noise.POOR_ALIGNMENT_RMS_PX --> | Too small a rotation limit: a stack lined up on a frame with a wrong header rotation is refused (M 81, header rotation about 0.2° off). Too large: more wrong matches. Too large a poor-fit limit: apertures stay off their stars (M 81 had apertures up to 8.9 px off a 4 px radius and noise 0.001256 against 0.000985); too small: needless plate solves. Too large a negligible shift: apertures miss their stars by a few hundredths of a pixel; too small: reruns do not reproduce (M 13's odd–even difference moved 5% between two runs on the same frames). | Solve a few stacks and compare the fitted shift and rotation with the plate solution, then rerun one stack twice and compare the noise. Code uncommitted on `134-group-weights-nikon` after 817c7da4 (#134, 2026-10-26); unit tests only, not run on the real library. |
| STK-D31 | Odd–even difference: bias divisor; also bootstrap draws for the paired noise error | 1.0 (no correction); 1,000 draws | code constant `ODD_EVEN_DIFFERENCE_NOISE_BIAS` in `pipelines/stacking/post_processing/difference_noise.py` (STK-42) <!-- impl: astrometricslib.pipelines.stacking.post_processing.difference_noise.ODD_EVEN_DIFFERENCE_NOISE_BIAS -->; also `PAIRED_BOOTSTRAP_COUNT` <!-- impl: astrometricslib.pipelines.stacking.post_processing.difference_noise.PAIRED_BOOTSTRAP_COUNT --> in `pipelines/stacking/post_processing/difference_noise.py` | The difference reads low (Planck found about 1%, from correlation between the halves and from rejection clipping the positive tail), so fixed-pattern noise looks too large. | Run `python -m astrometricslib.scripts.measure_odd_even_bias` on the library copy for one target of each camera, with `--repeats`, and set the constant to the ratio it prints; run it again when the stacker's rejection settings change. Two injection runs have been reported, neither recorded in full (Partly measured). *Earlier script version:* the difference was compared with the noise measured on the whole simulated stack, which keeps smoothed real sky and so real fixed pattern; it gave a ratio of 0.74 (made with an earlier version of the script; target, camera, date, repeats, uncertainty and number of apertures not recorded). That reference was wrong for this test, and the script no longer uses it. *Current script version:* the difference is compared with the noise that was injected, worked out with the production prediction's arithmetic and Siril normalization scale (`injected_stack_noise`); it gave 1.47e-4 injected and 1.57e-4 recovered, a ratio of about 1.06 (target, camera, date, repeats, uncertainty and number of apertures not recorded; the run is the user's report, not rerun with the code of this commit). Because the ratio is above 1, no correction is justified and the constant stays 1.0; it is not held out and no uncertainty is stored. Code of the injection test changed on `134-group-weights-nikon` (F3 of the image-processing audit, 2026-10-30); unit tests only, not rerun on the real library. |
| STK-D32 | Empty-aperture noise at several sizes: aperture radii as multiples of the noise aperture's radius; clearance from faint sources at the largest radius; also bootstrap draws for the slope error | 0.5, 1, 1.5 and 2; 17 px; 1,000 draws | code constant `SIZE_RADIUS_MULTIPLES` in `pipelines/stacking/post_processing/aperture_size_noise.py` (the clearance is the largest ring's outer radius plus 1 px; the fewest apertures is `MINIMUM_USABLE_APERTURES`, STK-D23) <!-- impl: astrometricslib.pipelines.stacking.post_processing.aperture_size_noise.SIZE_RADIUS_MULTIPLES -->; also `_BOOTSTRAP_COUNT` <!-- impl: astrometricslib.pipelines.stacking.post_processing.aperture_size_noise._BOOTSTRAP_COUNT --> in `pipelines/stacking/post_processing/aperture_size_noise.py` | Too few sizes or too narrow a span: the exponent cannot tell 0.5 from 1.0. Too wide: the largest ring overlaps its neighbors. | Fit the exponent on a stack with injected correlated noise of a known exponent and check that it comes back, then compare it across your targets. Code uncommitted on `134-group-weights-nikon` after 817c7da4 (#134, 2026-10-26); unit tests only, not run on the real library. |
| STK-D33 | Line pattern of the odd–even halves: fewest usable pixels for a row or column mean; lines in the running mean taken off; fewest lines for a scatter | 100; 31; 20 | code constants `MINIMUM_PIXELS_PER_LINE`, `RUNNING_MEAN_LINES`, `MINIMUM_LINES` in `pipelines/stacking/post_processing/odd_even_apertures.py` <!-- impl: astrometricslib.pipelines.stacking.post_processing.odd_even_apertures.MINIMUM_PIXELS_PER_LINE --> <!-- impl: astrometricslib.pipelines.stacking.post_processing.odd_even_apertures.RUNNING_MEAN_LINES --> <!-- impl: astrometricslib.pipelines.stacking.post_processing.odd_even_apertures.MINIMUM_LINES --> | Banding is missed (the running mean too short removes it) or a gradient is read as banding (too long). | Add a known band of a few lines to a stack's halves and check that the sum's row scatter rises over the difference's. Code uncommitted on `134-group-weights-nikon` after 817c7da4 (#134, 2026-10-26); unit tests only, not run on the real library. |
| STK-D34 | Depth limits: Gaia match radius for a reference star; companion magnitude margin; fewest stars for the zero point; detection thresholds; surface-brightness box; also misfit radius factor for the position check | 3 arcsec; 3 mag; 3; 5σ and 3σ; 10 arcsec; 3 match radii | code constants `STAR_MATCH_RADIUS_ARCSEC`, `CONTAMINATION_MAGNITUDE_MARGIN`, `MINIMUM_ZERO_POINT_STARS`, `POINT_SOURCE_SIGMA`, `SURFACE_BRIGHTNESS_SIGMA`, `SURFACE_BRIGHTNESS_BOX_ARCSEC` in `pipelines/stacking/post_processing/depth_limits.py` (the thresholds and the box follow mission practice, Beckwith et al. 2006 and the Euclid preparation XVI paper) <!-- impl: astrometricslib.pipelines.stacking.post_processing.depth_limits.STAR_MATCH_RADIUS_ARCSEC --> <!-- impl: astrometricslib.pipelines.stacking.post_processing.depth_limits.CONTAMINATION_MAGNITUDE_MARGIN --> <!-- impl: astrometricslib.pipelines.stacking.post_processing.depth_limits.MINIMUM_ZERO_POINT_STARS --> <!-- impl: astrometricslib.pipelines.stacking.post_processing.depth_limits.POINT_SOURCE_SIGMA --> <!-- impl: astrometricslib.pipelines.stacking.post_processing.depth_limits.SURFACE_BRIGHTNESS_SIGMA -->; also `POSITION_MISFIT_RADIUS_FACTOR` <!-- impl: astrometricslib.pipelines.stacking.post_processing.depth_limits.POSITION_MISFIT_RADIUS_FACTOR --> in `pipelines/stacking/post_processing/depth_limits.py` | Stated biases: the 94% aperture reads the point-source depth about 0.07 mag shallow; the zero point carries up to 0.03 mag from a contaminating companion; the band is Gaia G with no color term; without a measured exponent the depth is optimistic. A wrong match radius gives a wrong star or no star. | Inject stars of known magnitude into a stack and measure the share recovered at the stated depth, and compare the zero point with a photometry run on the same field. Code uncommitted on `134-group-weights-nikon` after 817c7da4 (#134, 2026-10-26); unit tests only, not run on the real library. |
| STK-D35 | Odd–even bias test: width of the Gaussian that smooths a real frame's sky; radius kept around flagged pixels | 3 px; 4 px | code constants `SMOOTHING_SIGMA_PX`, `KEEP_RADIUS_PX` in `pipelines/stacking/odd_even_bias.py` <!-- impl: astrometricslib.pipelines.stacking.odd_even_bias.SMOOTHING_SIGMA_PX --> <!-- impl: astrometricslib.pipelines.stacking.odd_even_bias.KEEP_RADIUS_PX --> | Too narrow a smoothing leaves real noise behind (9.4% of the white noise, under 1% of the variance, at 3 px; the added noise is lowered by that amount); too wide flattens real sky structure. A star core smoothed away breaks registration. | Run the bias test with 2, 3 and 4 px and check that the ratio does not move. Code uncommitted on `134-group-weights-nikon` after 817c7da4 (#134, 2026-10-26); unit tests only, not run on the real library. |
| STK-D36 | Fewest different frames in a dark or bias master before it counts as thin | 10 | code constant `THIN_SET_FRAME_COUNT` in `pipelines/stacking/pre_processing/calibration_assessment.py` (STK-53) <!-- impl: astrometricslib.pipelines.stacking.pre_processing.calibration_assessment.THIN_SET_FRAME_COUNT --> | A master that adds up to a tenth of its noise variance to every light is let through, or a good master is flagged. | Build masters from 5, 10, 20 and 33 frames and compare the stack noise with `QualityStacks.measure(path, compare_to="previous")`. |
| STK-D37 | Stack time budget (the limit of the abandoned-stack warning) | 300 s plus 30 s per frame, at least 600 s | code constants `STACKING_TIMEOUT_BASE_SECONDS`, `STACKING_TIMEOUT_PER_FRAME_SECONDS`, `STACKING_TIMEOUT_SECONDS` in `pipelines/tasks.py` <!-- impl: astrometricslib.pipelines.tasks.STACKING_TIMEOUT_BASE_SECONDS --> <!-- impl: astrometricslib.pipelines.tasks.STACKING_TIMEOUT_PER_FRAME_SECONDS --> <!-- impl: astrometricslib.pipelines.tasks.STACKING_TIMEOUT_SECONDS --> | A slow but healthy stack is abandoned, or a stuck Siril run holds its slot for a long time. | Read the working seconds of your stacks from the `stacking.duration_s` rows and set the budget a few times above the longest healthy stack. |
| STK-D38 | Raw-frame check: how stars are found and measured in each frame (detection level, background block, star box, most stars measured) | 40σ; 32 px blocks; 7 px half box; 150 stars | `DETECTION_SIGMA` <!-- impl: astrometricslib.pipelines.shared.quality.raw_frame_check.DETECTION_SIGMA -->, `BACKGROUND_BLOCK_PIXELS` <!-- impl: astrometricslib.pipelines.shared.quality.raw_frame_check.BACKGROUND_BLOCK_PIXELS -->, `CENTROID_HALF_BOX_PIXELS` <!-- impl: astrometricslib.pipelines.shared.quality.raw_frame_check.CENTROID_HALF_BOX_PIXELS -->, `MAXIMUM_STARS_MEASURED` <!-- impl: astrometricslib.pipelines.shared.quality.raw_frame_check.MAXIMUM_STARS_MEASURED --> in `pipelines/shared/quality/raw_frame_check.py` | Faint stars are missed or noise is counted as stars, so star counts and widths, which the set-aside check reads, are wrong. | Measure one clean frame at several detection levels and block sizes with `QualityFrames.measure(kind="raw_check")` and check that the star count and width stop changing. |
| STK-D39 | Raw-frame check: flags for soft and jumped frames | Soft above 1.25 times the batch median width; jump above 1.5% of the frame width; at least 5 matching stars; 4 px bins for the offset vote | `SOFT_FWHM_MULTIPLE` <!-- impl: astrometricslib.pipelines.shared.quality.raw_frame_check.SOFT_FWHM_MULTIPLE -->, `SHIFT_FRACTION_OF_WIDTH` <!-- impl: astrometricslib.pipelines.shared.quality.raw_frame_check.SHIFT_FRACTION_OF_WIDTH -->, `MINIMUM_MATCH_VOTES` <!-- impl: astrometricslib.pipelines.shared.quality.raw_frame_check.MINIMUM_MATCH_VOTES -->, `_SHIFT_BIN_PIXELS` <!-- impl: astrometricslib.pipelines.shared.quality.raw_frame_check._SHIFT_BIN_PIXELS --> in `pipelines/shared/quality/raw_frame_check.py` | Good frames are flagged, or soft, trailed or jumped frames are missed. The raw check no longer flags elongated stars: the set-aside check judges trailing on the stored star elongation (STK-01). | Run the raw check on clean batches and on batches with known focus loss, trailing and a pointing jump, and compare the flagged frames with what you can see. |
| STK-D40 | Raw-frame check: long-streak and straight-trail rules beyond STK-D20 | A streak is a trail above 60 px and 6 times the batch median; the search is skipped when over 20% of blocks are bright; at most 4 blocks gap; at least 0.5 of the blocks on the line bright; a 2 block margin around stars; a strip 1.5 blocks wide | `TRAIL_FLOOR_PIXELS` <!-- impl: astrometricslib.pipelines.shared.quality.raw_frame_check.TRAIL_FLOOR_PIXELS -->, `TRAIL_MULTIPLE` <!-- impl: astrometricslib.pipelines.shared.quality.raw_frame_check.TRAIL_MULTIPLE -->, `TRAIL_MAXIMUM_BRIGHT_FRACTION` <!-- impl: astrometricslib.pipelines.shared.quality.raw_frame_check.TRAIL_MAXIMUM_BRIGHT_FRACTION -->, `TRAIL_MAXIMUM_GAP_BLOCKS` <!-- impl: astrometricslib.pipelines.shared.quality.raw_frame_check.TRAIL_MAXIMUM_GAP_BLOCKS -->, `TRAIL_MINIMUM_HIT_FRACTION` <!-- impl: astrometricslib.pipelines.shared.quality.raw_frame_check.TRAIL_MINIMUM_HIT_FRACTION -->, `TRAIL_STAR_MARGIN_BLOCKS` <!-- impl: astrometricslib.pipelines.shared.quality.raw_frame_check.TRAIL_STAR_MARGIN_BLOCKS -->, `TRAIL_STRIP_HALF_WIDTH_BLOCKS` <!-- impl: astrometricslib.pipelines.shared.quality.raw_frame_check.TRAIL_STRIP_HALF_WIDTH_BLOCKS --> in `pipelines/shared/quality/raw_frame_check.py` | Satellite and aircraft trails are missed, or star chains and nebulae are called trails. | Add synthetic trails to clean frames and count the ones found, then run it on clean frames of a busy field and count false trails (see also STK-D20). |
| STK-D41 | Saturation level of a raw frame when the camera profile cannot be read | 65,000 ADU | `SATURATION_ADU` <!-- impl: astrometricslib.pipelines.shared.quality.saturation.SATURATION_ADU --> in `pipelines/shared/quality/saturation.py` | A 14-bit camera is not covered, so clipped pixels are counted as good data. The camera profile gives the real level in normal use. | Read the pixel level where a bright star flattens in one frame of your camera and compare it with the profile's saturation level and 65,000. |
| STK-D42 | Saturation ceiling of a stack, found from its own pixels | Ceiling at least 10 times the median; 25 pile-up pixels sampled; a plateau of at least 50 pixels within 3%; mask above 0.9 of the ceiling; 2% below the clip ceiling counts as clipped | `SATURATION_CEILING_MINIMUM_OVER_MEDIAN` <!-- impl: astrometricslib.pipelines.shared.quality.saturation.SATURATION_CEILING_MINIMUM_OVER_MEDIAN -->, `SATURATION_CEILING_SAMPLE_PIXELS` <!-- impl: astrometricslib.pipelines.shared.quality.saturation.SATURATION_CEILING_SAMPLE_PIXELS -->, `SATURATION_PLATEAU_MINIMUM_PIXELS` <!-- impl: astrometricslib.pipelines.shared.quality.saturation.SATURATION_PLATEAU_MINIMUM_PIXELS -->, `SATURATION_PLATEAU_TOLERANCE` <!-- impl: astrometricslib.pipelines.shared.quality.saturation.SATURATION_PLATEAU_TOLERANCE -->, `SATURATION_MASK_FRACTION_OF_CEILING` <!-- impl: astrometricslib.pipelines.shared.quality.saturation.SATURATION_MASK_FRACTION_OF_CEILING -->, `CLIP_CEILING_TOLERANCE_FRACTION` <!-- impl: astrometricslib.pipelines.shared.quality.saturation.CLIP_CEILING_TOLERANCE_FRACTION --> in `pipelines/shared/quality/saturation.py` | A saturated star is used as a measurement, or good pixels near a bright star are masked. | Stack a field with a saturated star at several exposures and check that the ceiling found follows the plateau of the star and the mask covers it. |
| STK-D43 | Clip level of the sky and bias estimate of a frame | 3σ | `SKY_CLIP_SIGMA` <!-- impl: astrometricslib.pipelines.shared.quality.frame_measurement.SKY_CLIP_SIGMA --> in `pipelines/shared/quality/frame_measurement.py` | Stars or cosmic rays raise the sky level (too wide), or real sky noise is cut (too narrow). | Measure frames with known stars and cosmic rays at 2.5σ, 3σ and 4σ and compare the sky level with a hand measurement. |
| STK-D44 | Calibration frame measurement: grid for the block range; part of the frame used for the value step | Every 3rd pixel in a 12 by 12 cell grid; a 300 px block in a 1,000 px central region | `BLOCK_RANGE_PIXEL_STEP` <!-- impl: astrometricslib.pipelines.shared.quality.calibration_frame_measurement.BLOCK_RANGE_PIXEL_STEP -->, `BLOCK_RANGE_GRID_CELLS` <!-- impl: astrometricslib.pipelines.shared.quality.calibration_frame_measurement.BLOCK_RANGE_GRID_CELLS -->, `VALUE_STEP_CENTRAL_REGION_PX` <!-- impl: astrometricslib.pipelines.shared.quality.calibration_frame_measurement.VALUE_STEP_CENTRAL_REGION_PX -->, `VALUE_STEP_BLOCK_PX` <!-- impl: astrometricslib.pipelines.shared.quality.calibration_frame_measurement.VALUE_STEP_BLOCK_PX --> in `pipelines/shared/quality/calibration_frame_measurement.py` | The block range or value step reads wrong, so calibration sets are judged on the wrong number (STK-47 to STK-52). | Measure the same calibration frames with other steps and region sizes and check that the stored numbers do not move. |
| STK-D45 | Display stretch: black point, target background, white point and background measure | The viewer stretch is Siril's autostretch, adopted rather than tuned (`mtf.c`, read 2026-11-22): median and MAD of all pixels except exact zeros and NaNs, MAD times 1.4826, black point at median -2.8σ (not below 0), white at full scale (1.0 for floats, 65535 for 16-bit data), median drawn at 0.25; a bright background (median above 0.5 in every channel) clips the highlights instead; a MAD of 0 becomes 0.001; color uses Siril's linked form. The preview sky level and the bright-object test keep their own sky measure, with a dust level of 1e-6 of the peak: clipped median of a grid sample (3σ clip, at most 5 rounds), noise from differences of pixels 4 columns apart divided by √2 | `_AUTOSTRETCH_SHADOWS_CLIP_SIGMA` <!-- impl: astrometricslib.pipelines.shared.image_scaling._AUTOSTRETCH_SHADOWS_CLIP_SIGMA -->, `_AUTOSTRETCH_TARGET_BACKGROUND` <!-- impl: astrometricslib.pipelines.shared.image_scaling._AUTOSTRETCH_TARGET_BACKGROUND -->, `_AUTOSTRETCH_ZERO_SPREAD_GUARD` <!-- impl: astrometricslib.pipelines.shared.image_scaling._AUTOSTRETCH_ZERO_SPREAD_GUARD -->, `_AUTOSTRETCH_INVERTED_MEDIAN` <!-- impl: astrometricslib.pipelines.shared.image_scaling._AUTOSTRETCH_INVERTED_MEDIAN -->, `_AUTOSTRETCH_DUST_FRACTION_OF_PEAK` <!-- impl: astrometricslib.pipelines.shared.image_scaling._AUTOSTRETCH_DUST_FRACTION_OF_PEAK -->, `shared.sky_neighbor_spacing_pixels` and `shared.sky_clip_sigmas` <!-- impl: astrometricslib.pipelines.shared.image_scaling._SKY_NEIGHBOR_SPACING_PIXELS --> <!-- impl: astrometricslib.pipelines.shared.image_scaling._SKY_CLIP_SIGMAS --> in `pipelines/shared/image_scaling.py` | The picture a person looks at is too dark or too bright. No stored number changes. | Compare stretched views of faint and bright fields with a stretch made by hand and note when the sky is crushed or washed out. On 2026-11-22 the viewer stretch of the M 57 stack (a Siril-saved float file) was compared with Siril 1.4.5's own `autostretch` on a copy: the mean difference was 0.0013 and the largest 0.007 on a 0-1 scale (Siril's median comes from a 16-bit histogram). The sky-only measure, still used by the preview sky level and the bright-object test, was measured on the M 31 and NGC 7331 L stacks on 2026-11-20: whole-image σ 1.87e-4 against 4.3e-5 true for M 31, and 7.8e-5 against 6.0e-5 for NGC 7331. The whole-image median and MAD measure (`measure_sky`) was retired on 2026-11-20; the preview sky level (STK-D54) and the bright-object test now use this measure too. On 2026-11-28 the sky measure was run on 30 raw ZWO ASI533MM and 30 raw Nikon D5300 (debayered) M 27 frames against Siril 1.4.5 `seqstat` (study folder `siril-stars-study`). Raw pixels sit on a grid (4 ADU steps for the ZWO; 1/6 ADU for the Nikon super-pixels), so the plain median and MAD took 4 and 1 distinct noise values over the 30 frames. The level and spread are now read after spreading each value over its grid cell (used when each distinct value is shared by at least 4 numbers, else the plain median and MAD), giving 30 distinct values on each camera: ZWO noise ratio to Siril `bgnoise` 0.964 with scatter 0.9% (was 0.975 and 4.2%), level ratio to Siril median 0.997 with scatter 0.19% (was 1.000 and 0.36%); Nikon noise 0.300 of Siril's with scatter 1.1% (the super-pixels average four pixels). Status: Partly measured (two stacks for the sky measure; one stack for the Siril comparison; one night of raw frames per camera for the grid fix). |
| STK-D46 | Flat-to-light match: how many frames are read and when the sky is bright enough | 16 flats, 24 lights at most, 8 lights at least; 5 bias frames for the level; sky at least 10 times the read noise | `MAXIMUM_FLAT_FRAMES` <!-- impl: astrometricslib.pipelines.stacking.post_processing.flat_match.MAXIMUM_FLAT_FRAMES -->, `MAXIMUM_LIGHT_FRAMES` <!-- impl: astrometricslib.pipelines.stacking.post_processing.flat_match.MAXIMUM_LIGHT_FRAMES -->, `MINIMUM_LIGHT_FRAMES` <!-- impl: astrometricslib.pipelines.stacking.post_processing.flat_match.MINIMUM_LIGHT_FRAMES -->, `BIAS_FRAMES_FOR_LEVEL` <!-- impl: astrometricslib.pipelines.stacking.post_processing.flat_match.BIAS_FRAMES_FOR_LEVEL -->, `SKY_READ_NOISE_FACTOR` <!-- impl: astrometricslib.pipelines.stacking.post_processing.flat_match.SKY_READ_NOISE_FACTOR --> in `pipelines/stacking/post_processing/flat_match.py` | Too few frames leave noise in the dust maps, or a dark sky leaves no dust to see. Too many make the check slow. | Repeat the match on a group with 8, 16 and 24 lights and see where the shift stops changing; test the sky factor on lights of different sky levels. |
| STK-D47 | Flat-to-light match: how the dust maps are made (cells, band pass, star and target masks, trend) | 8 px cells; band pass of 2 and 30 cells; target disc of at least 25 cells (6.4′), or 1.25 times the target's catalog radius held to half of half the image's short side; star mask 4σ with a 2σ wing and 2 cell growth; map star pass 3 cells, 3σ core, 1.5σ wing; trend of degree 4 | `MAP_CELL_PX` <!-- impl: astrometricslib.pipelines.stacking.post_processing.flat_match.MAP_CELL_PX -->, `LOW_PASS_SIGMA_CELLS` <!-- impl: astrometricslib.pipelines.stacking.post_processing.flat_match.LOW_PASS_SIGMA_CELLS -->, `HIGH_PASS_SIGMA_CELLS` <!-- impl: astrometricslib.pipelines.stacking.post_processing.flat_match.HIGH_PASS_SIGMA_CELLS -->, `TARGET_MASK_RADIUS_CELLS` <!-- impl: astrometricslib.pipelines.stacking.post_processing.flat_match.TARGET_MASK_RADIUS_CELLS -->, `TARGET_MASK_SIZE_MARGIN` <!-- impl: astrometricslib.pipelines.stacking.post_processing.flat_match.TARGET_MASK_SIZE_MARGIN -->, `TARGET_MASK_MAXIMUM_FIELD_FRACTION` <!-- impl: astrometricslib.pipelines.stacking.post_processing.flat_match.TARGET_MASK_MAXIMUM_FIELD_FRACTION -->, `STAR_MASK_SIGMAS` <!-- impl: astrometricslib.pipelines.stacking.post_processing.flat_match.STAR_MASK_SIGMAS -->, `STAR_WING_SIGMAS` <!-- impl: astrometricslib.pipelines.stacking.post_processing.flat_match.STAR_WING_SIGMAS -->, `STAR_MASK_GROW_CELLS` <!-- impl: astrometricslib.pipelines.stacking.post_processing.flat_match.STAR_MASK_GROW_CELLS -->, `MAP_STAR_LOCAL_SIGMA_CELLS` <!-- impl: astrometricslib.pipelines.stacking.post_processing.flat_match.MAP_STAR_LOCAL_SIGMA_CELLS -->, `MAP_STAR_CORE_SIGMAS` <!-- impl: astrometricslib.pipelines.stacking.post_processing.flat_match.MAP_STAR_CORE_SIGMAS -->, `MAP_STAR_WING_SIGMAS` <!-- impl: astrometricslib.pipelines.stacking.post_processing.flat_match.MAP_STAR_WING_SIGMAS -->, `TREND_DEGREE` <!-- impl: astrometricslib.pipelines.stacking.post_processing.flat_match.TREND_DEGREE --> in `pipelines/stacking/post_processing/flat_match.py` | Dust shadows are blurred away or stars leak into the maps, so the reported shift and rotation are wrong. STK-46 lists these as exploratory choices. | Run the match on synthetic frames with shadows of a known shift and rotation at each setting and compare the recovered values (STK-46). |
| STK-D48 | Flat-to-light match: what counts as a dust shadow | 5 noise deviations deep; at least 0.15% deep; at least 25 cells; mask grown by 4 cells; 16 cell edge margin | `SHADOW_MINIMUM_SIGMAS` <!-- impl: astrometricslib.pipelines.stacking.post_processing.flat_match.SHADOW_MINIMUM_SIGMAS -->, `SHADOW_MINIMUM_DEPTH_FRACTION` <!-- impl: astrometricslib.pipelines.stacking.post_processing.flat_match.SHADOW_MINIMUM_DEPTH_FRACTION -->, `SHADOW_MINIMUM_AREA_CELLS` <!-- impl: astrometricslib.pipelines.stacking.post_processing.flat_match.SHADOW_MINIMUM_AREA_CELLS -->, `SHADOW_MASK_GROW_CELLS` <!-- impl: astrometricslib.pipelines.stacking.post_processing.flat_match.SHADOW_MASK_GROW_CELLS -->, `EDGE_MARGIN_CELLS` <!-- impl: astrometricslib.pipelines.stacking.post_processing.flat_match.EDGE_MARGIN_CELLS --> in `pipelines/stacking/post_processing/flat_match.py` | Faint shadows are missed, so there is little to match, or noise is counted as dust. | Count the shadows found in flats of a clean and a dusty window and compare with a view of the flats. |
| STK-D49 | Flat-to-light match: the shift and rotation search, the null test and the reported method error | Shift up to 20 cells; rotation up to 3° in 0.25° steps, then 3 steps of 0.05°; eight null offsets of 60 cells; displaced shift 40 to 100 cells; placement limit 3.1; method error 1.1 px and 0.2° | `MAXIMUM_SHIFT_CELLS` <!-- impl: astrometricslib.pipelines.stacking.post_processing.flat_match.MAXIMUM_SHIFT_CELLS -->, `COARSE_ANGLE_RANGE_DEG` <!-- impl: astrometricslib.pipelines.stacking.post_processing.flat_match.COARSE_ANGLE_RANGE_DEG -->, `COARSE_ANGLE_STEP_DEG` <!-- impl: astrometricslib.pipelines.stacking.post_processing.flat_match.COARSE_ANGLE_STEP_DEG -->, `FINE_ANGLE_STEP_DEG` <!-- impl: astrometricslib.pipelines.stacking.post_processing.flat_match.FINE_ANGLE_STEP_DEG -->, `FINE_ANGLE_COUNT` <!-- impl: astrometricslib.pipelines.stacking.post_processing.flat_match.FINE_ANGLE_COUNT -->, `NULL_OFFSETS_CELLS` <!-- impl: astrometricslib.pipelines.stacking.post_processing.flat_match.NULL_OFFSETS_CELLS -->, `DISPLACED_MINIMUM_SHIFT_CELLS` <!-- impl: astrometricslib.pipelines.stacking.post_processing.flat_match.DISPLACED_MINIMUM_SHIFT_CELLS -->, `DISPLACED_MAXIMUM_SHIFT_CELLS` <!-- impl: astrometricslib.pipelines.stacking.post_processing.flat_match.DISPLACED_MAXIMUM_SHIFT_CELLS -->, `PLACEMENT_LIMIT_SIGMAS` <!-- impl: astrometricslib.pipelines.stacking.post_processing.flat_match.PLACEMENT_LIMIT_SIGMAS -->, `METHOD_SHIFT_ERROR_PX` <!-- impl: astrometricslib.pipelines.stacking.post_processing.flat_match.METHOD_SHIFT_ERROR_PX -->, `METHOD_ROTATION_ERROR_DEG` <!-- impl: astrometricslib.pipelines.stacking.post_processing.flat_match.METHOD_ROTATION_ERROR_DEG --> in `pipelines/stacking/post_processing/flat_match.py` | A real shift outside the search is missed, a null match is called a placement, or the stated error is wrong for another camera. The error values were measured by injection on one camera (STK-46). | Inject known shifts and rotations into real frames and recover them. Take the 99th percentile of the null scores for the placement limit. |
| STK-D50 | Shared fine-scale pattern of the two half stacks: tile, filter, lag and sample limits | 64 px tiles; 3 px filter; 6 px lag; drift at least 2 lags; at least 100,000 pixels and 30 tiles; 400 bootstrap draws | `TILE_PX` <!-- impl: astrometricslib.pipelines.stacking.post_processing.half_pattern.TILE_PX -->, `FINE_SCALE_SIGMA_PX` <!-- impl: astrometricslib.pipelines.stacking.post_processing.half_pattern.FINE_SCALE_SIGMA_PX -->, `WALKING_LAG_PX` <!-- impl: astrometricslib.pipelines.stacking.post_processing.half_pattern.WALKING_LAG_PX -->, `MINIMUM_EXTENT_IN_LAGS` <!-- impl: astrometricslib.pipelines.stacking.post_processing.half_pattern.MINIMUM_EXTENT_IN_LAGS -->, `MINIMUM_PIXELS` <!-- impl: astrometricslib.pipelines.stacking.post_processing.half_pattern.MINIMUM_PIXELS -->, `MINIMUM_TILES` <!-- impl: astrometricslib.pipelines.stacking.post_processing.half_pattern.MINIMUM_TILES -->, `BOOTSTRAP_COUNT` <!-- impl: astrometricslib.pipelines.stacking.post_processing.half_pattern.BOOTSTRAP_COUNT --> in `pipelines/stacking/post_processing/half_pattern.py` | The pattern is blurred away, or sky structure is read as a sensor pattern. Too few tiles make the error bars meaningless (STK-45). | Inject a known fixed pattern into halves of real frames and check that it is recovered at each filter width and lag. |
| STK-D51 | Registration step and pointing drift: smallest samples and limits | Step scatter floor 0.1 px; at least 5 steps; at least 5 frames for a drift fit; drift 3σ; one axis holds at least 0.5 of the drift | `MINIMUM_STEP_SCALE_PX` <!-- impl: astrometricslib.pipelines.stacking.post_processing.registration_shifts.MINIMUM_STEP_SCALE_PX -->, `MINIMUM_STEPS` <!-- impl: astrometricslib.pipelines.stacking.post_processing.registration_shifts.MINIMUM_STEPS -->, `MINIMUM_FRAMES_FOR_DRIFT_FIT` <!-- impl: astrometricslib.pipelines.stacking.post_processing.registration_shifts.MINIMUM_FRAMES_FOR_DRIFT_FIT -->, `DRIFT_SIGNIFICANCE` <!-- impl: astrometricslib.pipelines.stacking.post_processing.registration_shifts.DRIFT_SIGNIFICANCE -->, `MINIMUM_AXIS_AGREEMENT` <!-- impl: astrometricslib.pipelines.stacking.post_processing.registration_shifts.MINIMUM_AXIS_AGREEMENT --> in `pipelines/stacking/post_processing/registration_shifts.py` | A drift is missed, or fit noise is called a drift or a dither (STK-44). | Run the drift fit on nights with a known drift and on steady nights and count false and missed drifts. |
| STK-D52 | Stored aperture sets: when a frame's plate solution is trusted for placing apertures | Pixel scale change under 10%; the 10 brightest stars checked; at least 5 matched; within 3 px | `MAXIMUM_PIXEL_SCALE_CHANGE` <!-- impl: astrometricslib.pipelines.stacking.post_processing.stack_noise.MAXIMUM_PIXEL_SCALE_CHANGE -->, `WCS_CHECK_STAR_COUNT` <!-- impl: astrometricslib.pipelines.stacking.post_processing.stack_noise.WCS_CHECK_STAR_COUNT -->, `WCS_CHECK_MINIMUM_MATCHES` <!-- impl: astrometricslib.pipelines.stacking.post_processing.stack_noise.WCS_CHECK_MINIMUM_MATCHES -->, `WCS_CHECK_TOLERANCE_PX` <!-- impl: astrometricslib.pipelines.stacking.post_processing.stack_noise.WCS_CHECK_TOLERANCE_PX --> in `pipelines/stacking/post_processing/stack_noise.py` | A wrong solution places the noise apertures on stars, or a good solution is refused and the noise is not measured (STK-36). | Compare the check on frames with a good and a hand-shifted plate solution and see where it refuses. |
| STK-D53 | Rotation of a frame: significance that counts as a rotation | 3σ | `ROTATION_SIGNIFICANCE` <!-- impl: astrometricslib.pipelines.stacking.post_processing.stack_noise.ROTATION_SIGNIFICANCE --> in `pipelines/stacking/post_processing/stack_noise.py` | Fit noise is reported as a rotation, or a real rotation is hidden (STK-43). | Compare the fitted rotation of a night with a rotation measured from matched stars and check the 3σ cut. |
| STK-D54 | Sky level of the preview: block map and bright-light rule | 8 px blocks; a 3 block median filter; the 99th percentile of extended light | `_BLOCK_PIXELS` <!-- impl: astrometricslib.pipelines.stacking.post_processing.sky_level._BLOCK_PIXELS -->, `_BLOCK_FILTER_SIZE` <!-- impl: astrometricslib.pipelines.stacking.post_processing.sky_level._BLOCK_FILTER_SIZE -->, `_EXTENDED_LIGHT_PERCENTILE` <!-- impl: astrometricslib.pipelines.stacking.post_processing.sky_level._EXTENDED_LIGHT_PERCENTILE --> in `pipelines/stacking/post_processing/sky_level.py` | The sky level of the preview is lifted by stars or nebula, so the preview is too dark or too bright (STK-29). | Build the map at other block sizes on fields with and without extended light and compare with a hand-picked sky. |
| STK-D55 | Star toning: background box, smoothing, noise blur and dimming spread | 15 px box; 2 px smoothing; 3 px blur; 6 px spread half-width | `_DIMMING_SPREAD_PIXELS` <!-- impl: astrometricslib.pipelines.stacking.post_processing.star_tone._DIMMING_SPREAD_PIXELS -->, `_BACKGROUND_BOX_PIXELS` <!-- impl: astrometricslib.pipelines.stacking.post_processing.star_tone._BACKGROUND_BOX_PIXELS -->, `_BACKGROUND_SMOOTHING_PIXELS` <!-- impl: astrometricslib.pipelines.stacking.post_processing.star_tone._BACKGROUND_SMOOTHING_PIXELS -->, `_NOISE_BLUR_PIXELS` <!-- impl: astrometricslib.pipelines.stacking.post_processing.star_tone._NOISE_BLUR_PIXELS --> in `pipelines/stacking/post_processing/star_tone.py` | Stars are dimmed in the wrong places, faint nebula is dimmed as if it were a star (STK-32), or a star's wing is dimmed less than its core and leaves a dark ring. | Tone previews at other sizes and compare the star halos and the nebula by eye. |
| STK-D56 | Preview star scale and cleanup: star brightness percentile; finite share accepted | 99.99th percentile; at least 0.9 finite | `_STAR_SCALE_PERCENTILE` <!-- impl: astrometricslib.pipelines.stacking.post_processing.starnet_stretch._STAR_SCALE_PERCENTILE --> in `pipelines/stacking/post_processing/starnet_stretch.py`; `_MINIMUM_FINITE_FRACTION` <!-- impl: astrometricslib.pipelines.stacking.post_processing.preview_steps._MINIMUM_FINITE_FRACTION --> in `pipelines/stacking/post_processing/preview_steps.py` | Stars are too dim or too bright in the preview, or a cleanup with holes in it is accepted (STK-31). | Compare previews made at the 99.9th and 99.99th percentiles; remake previews of stacks with large empty edges. |
| STK-D57 | Stack comparison: flatness blocks, noise star mask, unchanged limit and crop match | 64 px flatness blocks; 4σ outlier; at least 4 blocks and 0.5 usable share; 3σ star mask; unchanged within 2%; crop match in a window of 1,024 px (at least 128 px) | `FLATNESS_BLOCK_PIXELS` <!-- impl: astrometricslib.pipelines.stacking.post_processing.stack_comparison.FLATNESS_BLOCK_PIXELS -->, `FLATNESS_BLOCK_OUTLIER_SIGMA` <!-- impl: astrometricslib.pipelines.stacking.post_processing.stack_comparison.FLATNESS_BLOCK_OUTLIER_SIGMA -->, `MINIMUM_FLATNESS_BLOCKS` <!-- impl: astrometricslib.pipelines.stacking.post_processing.stack_comparison.MINIMUM_FLATNESS_BLOCKS -->, `MINIMUM_USABLE_BLOCK_SHARE` <!-- impl: astrometricslib.pipelines.stacking.post_processing.stack_comparison.MINIMUM_USABLE_BLOCK_SHARE -->, `NOISE_STAR_SIGMA` <!-- impl: astrometricslib.pipelines.stacking.post_processing.stack_comparison.NOISE_STAR_SIGMA -->, `UNCHANGED_FRACTION` <!-- impl: astrometricslib.pipelines.stacking.post_processing.stack_comparison.UNCHANGED_FRACTION -->, `_CROP_MATCH_WINDOW_PIXELS` <!-- impl: astrometricslib.pipelines.stacking.post_processing.stack_comparison._CROP_MATCH_WINDOW_PIXELS -->, `_CROP_MATCH_MINIMUM_PIXELS` <!-- impl: astrometricslib.pipelines.stacking.post_processing.stack_comparison._CROP_MATCH_MINIMUM_PIXELS --> in `pipelines/stacking/post_processing/stack_comparison.py` | Leftover vignetting is missed, a real change is called unchanged, or the crop match fails on stacks of different size. | Compare the same stack with itself on repeated runs (the spread sets the unchanged limit) and a stack with a known gradient added. |
| STK-D58 | Stack edge trim: middle band of the edge profile, smallest trim and star mask | Middle band 0.2 to 0.8 of the edge; trims under 3 px not made; 3σ star mask | `_CROSS_AXIS_START` <!-- impl: astrometricslib.pipelines.stacking.post_processing.stack_crop._CROSS_AXIS_START -->, `_CROSS_AXIS_END` <!-- impl: astrometricslib.pipelines.stacking.post_processing.stack_crop._CROSS_AXIS_END -->, `_MINIMUM_WORTH_TRIMMING_PX` <!-- impl: astrometricslib.pipelines.stacking.post_processing.stack_crop._MINIMUM_WORTH_TRIMMING_PX -->, `_STAR_SIGMA` <!-- impl: astrometricslib.pipelines.stacking.post_processing.stack_crop._STAR_SIGMA -->, `_COVERAGE_GRID_STEP` <!-- impl: astrometricslib.pipelines.stacking.post_processing.stack_crop._COVERAGE_GRID_STEP --> (coverage counted on every 4th pixel) in `pipelines/stacking/post_processing/stack_crop.py` | Noisy edges stay in the stack, or clean edge is trimmed (STK-23). | Compare the edge profiles of dithered and undithered stacks with the trim made at other settings. |
| STK-D59 | Bright object recognition: pixels counted as bright; white level of a stretched picture | Bright above 0.25 of the peak; at least 100 pixels; white at 0.98 of full brightness | `BRIGHT_PIXEL_FRACTION_OF_PEAK` <!-- impl: astrometricslib.pipelines.stacking.post_processing.bright_object.BRIGHT_PIXEL_FRACTION_OF_PEAK -->, `_MINIMUM_BRIGHT_PIXELS` <!-- impl: astrometricslib.pipelines.stacking.post_processing.bright_object._MINIMUM_BRIGHT_PIXELS --> in `pipelines/stacking/post_processing/bright_object.py`; `_WHITE_FRACTION_OF_FULL_BRIGHTNESS` <!-- impl: astrometricslib.pipelines.shared.image_scaling._WHITE_FRACTION_OF_FULL_BRIGHTNESS --> in `pipelines/shared/image_scaling.py` | The Moon is treated as a nebula and whited out, or a star field gets the bright-object stretch (STK-33). | Count the bright pixels and the white share of stretched pictures of the Moon, a nebula and a star field. |
| STK-D60 | Peak estimate of a clipped star: neighbor share, core ring, profile shape and window | Neighbors at 0.2 of the star; ring 1 px out and 1 px wide; Moffat β of 3; peak window of 3 px | `STAR_NEIGHBOUR_FRACTION` <!-- impl: astrometricslib.pipelines.stacking.post_processing.exposure_saturation.STAR_NEIGHBOUR_FRACTION -->, `CORE_RING_OFFSET_PIXELS` <!-- impl: astrometricslib.pipelines.stacking.post_processing.exposure_saturation.CORE_RING_OFFSET_PIXELS -->, `CORE_RING_WIDTH_PIXELS` <!-- impl: astrometricslib.pipelines.stacking.post_processing.exposure_saturation.CORE_RING_WIDTH_PIXELS -->, `MOFFAT_BETA` <!-- impl: astrometricslib.pipelines.stacking.post_processing.exposure_saturation.MOFFAT_BETA --> in `pipelines/stacking/post_processing/exposure_saturation.py`; `SATURATION_PEAK_HALF_WINDOW_PX` <!-- impl: astrometricslib.pipelines.stacking.post_processing.stack_image.SATURATION_PEAK_HALF_WINDOW_PX --> in `pipelines/stacking/post_processing/stack_image.py` | The peak of a clipped star is over- or under-estimated, so the exposure advice is off (STK-40, STK-41). | Compare the estimate with the real peak in short exposures of the same star, as STK-41 does. |
| STK-D61 | Star width used for a clipped star when the frame has none | 3 px | `DEFAULT_STAR_FWHM_PIXELS` <!-- impl: astrometricslib.pipelines.stacking.post_processing.exposure_saturation.DEFAULT_STAR_FWHM_PIXELS --> in `pipelines/stacking/post_processing/exposure_saturation.py` | The peak estimate of a clipped star uses the wrong width when the frame has no measured width. | Compare the star widths of your frames with 3 px. |
| STK-D62 | Background split: fewest measured frames to judge | 3 | `MINIMUM_MEASURED_FRAMES_TO_JUDGE` <!-- impl: astrometricslib.pipelines.stacking.pre_processing.background_homogeneity.MINIMUM_MEASURED_FRAMES_TO_JUDGE --> in `pipelines/stacking/pre_processing/background_homogeneity.py` | A split is judged on too few frames, or a short session is never judged (STK-04). | Run the check on sessions cut to 3, 5 and 8 frames and see when the answer stops changing. |
| STK-D63 | Flat noise check: most frames counted | 32 | `MAXIMUM_FRAMES_AVERAGED` <!-- impl: astrometricslib.pipelines.stacking.pre_processing.flat_calibration.MAXIMUM_FRAMES_AVERAGED --> in `pipelines/stacking/pre_processing/flat_calibration.py` | The noise of a master flat from many frames is judged as if it were from 32 (STK-05). | Compare the flat noise estimate for 16, 32 and 64 frames of one flat set. |
| STK-D64 | Exposure group alignment: offset measurement | High pass of 8 px; clip of saturated stars at 10σ; offsets to 1/20 px; shifts under 0.05 px not applied | `ALIGNMENT_HIGH_PASS_SIGMA_PIXELS` <!-- impl: astrometricslib.pipelines.stacking.processing.group_alignment.ALIGNMENT_HIGH_PASS_SIGMA_PIXELS -->, `ALIGNMENT_CLIP_SIGMAS` <!-- impl: astrometricslib.pipelines.stacking.processing.group_alignment.ALIGNMENT_CLIP_SIGMAS -->, `ALIGNMENT_UPSAMPLE_FACTOR` <!-- impl: astrometricslib.pipelines.stacking.processing.group_alignment.ALIGNMENT_UPSAMPLE_FACTOR -->, `NEGLIGIBLE_SHIFT_PIXELS` <!-- impl: astrometricslib.pipelines.stacking.processing.group_alignment.NEGLIGIBLE_SHIFT_PIXELS --> in `pipelines/stacking/processing/group_alignment.py` | Group stacks land a fraction of a pixel apart, which widens stars in the combined stack (STK-13). | Shift a group stack by a known fraction of a pixel and recover it at each setting. |
| STK-D65 | Bright star centers of a stacked image (detection, edge margin, saturation limit, centroid window and floor, number of stars). Other steps use them: the group gains, the aperture placement and the noise measurement | 12σ detection; 60 px edge margin (an angle ÷ plate scale); skip stars above 0.9 of the 99.99th percentile; centroid in a 4 px half window (× star width) with a floor of 0.2; at most 400 stars | `REFINEMENT_DETECTION_SIGMAS` <!-- impl: astrometricslib.pipelines.stacking.processing.group_alignment.REFINEMENT_DETECTION_SIGMAS -->, `REFINEMENT_EDGE_MARGIN_PIXELS` <!-- impl: astrometricslib.pipelines.stacking.processing.group_alignment.REFINEMENT_EDGE_MARGIN_PIXELS -->, `REFINEMENT_SATURATION_FRACTION` <!-- impl: astrometricslib.pipelines.stacking.processing.group_alignment.REFINEMENT_SATURATION_FRACTION -->, `REFINEMENT_CENTROID_HALF_WINDOW_PIXELS` <!-- impl: astrometricslib.pipelines.stacking.processing.group_alignment.REFINEMENT_CENTROID_HALF_WINDOW_PIXELS -->, `REFINEMENT_CENTROID_FLOOR_FRACTION` <!-- impl: astrometricslib.pipelines.stacking.processing.group_alignment.REFINEMENT_CENTROID_FLOOR_FRACTION -->, `REFINEMENT_STAR_COUNT` <!-- impl: astrometricslib.pipelines.stacking.processing.group_alignment.REFINEMENT_STAR_COUNT --> in `pipelines/stacking/processing/group_alignment.py`. The names keep "refinement" from the star refinement the group alignment once had. | Wrong stars or too few stars go into the users of `detect_star_centroids`. The values were chosen on M 57 and M 27 group stacks when the stars were also matched between groups (368 to 375 of 400 stars paired). | Run `detect_star_centroids` on a stack at each setting and count the stars it returns. |
| STK-D66 | Exposure group alignment: extended target (search block, independent peak, centroid level) | 4 px blocks; a rival peak 2σ away counts as independent; centroid at 0.5 of the peak; smoothing at least 4 star widths | `EXTENDED_TARGET_BLOCK_PIXELS` <!-- impl: astrometricslib.pipelines.stacking.processing.group_alignment.EXTENDED_TARGET_BLOCK_PIXELS -->, `EXTENDED_TARGET_SMOOTHING_FLOOR_PIXELS` <!-- impl: astrometricslib.pipelines.stacking.processing.group_alignment.EXTENDED_TARGET_SMOOTHING_FLOOR_PIXELS -->, `EXTENDED_TARGET_INDEPENDENT_PEAK_SIGMAS` <!-- impl: astrometricslib.pipelines.stacking.processing.group_alignment.EXTENDED_TARGET_INDEPENDENT_PEAK_SIGMAS -->, `EXTENDED_TARGET_CENTROID_FRACTION_OF_PEAK` <!-- impl: astrometricslib.pipelines.stacking.processing.group_alignment.EXTENDED_TARGET_CENTROID_FRACTION_OF_PEAK --> in `pipelines/stacking/processing/group_alignment.py` | The target center is found at the wrong place on a galaxy or nebula (STK-18). | Align groups of an extended target with a known offset and compare the recovered offset at each setting. |
| STK-D67 | Spectral group alignment on the zero-order star: smoothing, centroid window and central crop | 2 px smoothing; 25 px half window; centroid at 0.5 of the peak; 0.5 of the frame as central crop | `ZERO_ORDER_SMOOTHING_SIGMA_PIXELS` <!-- impl: astrometricslib.pipelines.stacking.processing.group_alignment.ZERO_ORDER_SMOOTHING_SIGMA_PIXELS -->, `ZERO_ORDER_CENTROID_HALF_WINDOW_PIXELS` <!-- impl: astrometricslib.pipelines.stacking.processing.group_alignment.ZERO_ORDER_CENTROID_HALF_WINDOW_PIXELS -->, `ZERO_ORDER_CENTROID_FRACTION_OF_PEAK` <!-- impl: astrometricslib.pipelines.stacking.processing.group_alignment.ZERO_ORDER_CENTROID_FRACTION_OF_PEAK -->, `SPECTRAL_ALIGNMENT_CENTER_CROP_FRACTION` <!-- impl: astrometricslib.pipelines.stacking.processing.group_alignment.SPECTRAL_ALIGNMENT_CENTER_CROP_FRACTION --> in `pipelines/stacking/processing/group_alignment.py` | The zero-order star is found off-center, so spectral groups are shifted against each other (STK-17). | Align spectral groups of a bright star at each setting and compare the line positions of the combined spectrum. |
| STK-D68 | Spectral group derotation: trail contrast needed to trust a tilt; rotation too small to apply | 10σ; 0.05° | `MINIMUM_TRAIL_CONTRAST_SIGMA` <!-- impl: astrometricslib.pipelines.stacking.processing.group_derotation.MINIMUM_TRAIL_CONTRAST_SIGMA -->, `NEGLIGIBLE_ROTATION_DEGREES` <!-- impl: astrometricslib.pipelines.stacking.processing.group_derotation.NEGLIGIBLE_ROTATION_DEGREES --> in `pipelines/stacking/processing/group_derotation.py` | A group is turned by a wrong tilt, or small real tilts are left and smear the spectrum. | Derotate groups of a bright star at several contrast limits and compare the measured line depths with the untilted group. |
| STK-D69 | Blank stack: data share below which a stack counts as blank | 0.0001 | `MINIMUM_STACK_DATA_FRACTION` <!-- impl: astrometricslib.pipelines.stacking.processing.group_gains.MINIMUM_STACK_DATA_FRACTION --> in `pipelines/stacking/processing/group_gains.py` | A group stack with almost no data is used for brightness scales, or a faint but real stack is dropped (STK-26). | List the data shares of your group stacks and compare the smallest real one with 0.0001. |
| STK-D70 | Star-based group brightness scale: stars searched, noise probes and sky ring | 3,000 stars searched; 200 empty apertures; 50 noise probe stars; at least 4 stars per brightness quartile; sky ring 19 to 25 px | `STAR_GAIN_DETECTION_COUNT` <!-- impl: astrometricslib.pipelines.stacking.processing.group_star_gains.STAR_GAIN_DETECTION_COUNT -->, `STAR_GAIN_EMPTY_APERTURES` <!-- impl: astrometricslib.pipelines.stacking.processing.group_star_gains.STAR_GAIN_EMPTY_APERTURES -->, `STAR_GAIN_NOISE_PROBE_STARS` <!-- impl: astrometricslib.pipelines.stacking.processing.group_star_gains.STAR_GAIN_NOISE_PROBE_STARS -->, `STAR_GAIN_MINIMUM_STARS_PER_QUARTILE` <!-- impl: astrometricslib.pipelines.stacking.processing.group_star_gains.STAR_GAIN_MINIMUM_STARS_PER_QUARTILE -->, `STAR_GAIN_SKY_INNER_PIXELS` <!-- impl: astrometricslib.pipelines.stacking.processing.group_star_gains.STAR_GAIN_SKY_INNER_PIXELS -->, `STAR_GAIN_SKY_OUTER_PIXELS` <!-- impl: astrometricslib.pipelines.stacking.processing.group_star_gains.STAR_GAIN_SKY_OUTER_PIXELS --> in `pipelines/stacking/processing/group_star_gains.py` | The brightness scale between groups is noisy or biased, which moves the group weights (STK-19). | Compare the star gain of group pairs at other counts and ring sizes against the pixel method (STK-D10). |
| STK-D71 | Matching a frame to a known optic: focal length tolerance | 2% | `FOCAL_LENGTH_TOLERANCE_FRACTION` <!-- impl: astrometricslib.pipelines.shared.frame_optics.FOCAL_LENGTH_TOLERANCE_FRACTION --> in `pipelines/shared/frame_optics.py` | A frame is matched to the wrong optic, or a real optic is not recognized and the frame has no plate scale. | List the focal lengths your headers write for one optic and compare the spread with 2%. |
| STK-D72 | Uneven sky (thin cloud) in the set-aside check: grid, clip, robust cut and star transparency. **Partly measured.** | 4 x 4 boxes; blocks above 3 robust deviations dropped; a frame is uneven at 5 robust deviations above the session's typical unevenness and at least 0.01; an uneven frame is cloud only when its star transparency is below 0.83, otherwise kept and flagged | `SKY_GRID_CELLS_PER_SIDE` <!-- impl: astrometricslib.pipelines.shared.quality.raw_frame_check.SKY_GRID_CELLS_PER_SIDE -->, `SKY_GRID_CLIP_SIGMAS` <!-- impl: astrometricslib.pipelines.shared.quality.raw_frame_check.SKY_GRID_CLIP_SIGMAS -->, `UNEVEN_SKY_SIGMAS` <!-- impl: astrometricslib.pipelines.stacking.pre_processing.frame_set_aside.UNEVEN_SKY_SIGMAS -->, `UNEVEN_SKY_MINIMUM` <!-- impl: astrometricslib.pipelines.stacking.pre_processing.frame_set_aside.UNEVEN_SKY_MINIMUM -->, `UNEVEN_SKY_TRANSPARENCY_FRACTION` <!-- impl: astrometricslib.pipelines.stacking.pre_processing.frame_set_aside.UNEVEN_SKY_TRANSPARENCY_FRACTION --> in `pipelines/shared/quality/raw_frame_check.py` and `pipelines/stacking/pre_processing/frame_set_aside.py` | Thin cloud is stacked, or clear frames with a changing moon or twilight gradient are moved. The measure is the root-mean-square difference of the 16 box fractions from the session's median pattern (stored as `frame.sky_unevenness`). On NGC 7331 (123 frames, 2026-10-03) the 95 clear frames before frame 99 read 0.0005 to 0.0027 (median 0.0023, robust spread 0.0009, so the five-spread cut is 0.0068 and the floor 0.01 applies); frames 099 to 103 read 0.016 to 0.042, 110 to 117 read 0.014 to 0.048, 119 to 123 read 0.038 to 0.101, 125 to 129 up to 0.16. All 21 moved frames of the target are inside or after the visually uneven stretch; 097, 098, 104 to 108 and 118 (0.003 to 0.008) stay. Star transparency (2026-11-20, 37 targets, 102 sessions): the geometric mean of star count and bright-star flux, each over the session median, has a median of 1.001 and a robust spread of 0.035 over 3,557 even frames; the limit is five spreads below. Neither number alone separates the known cases: NGC 6888 frames 068 to 079 (steady tilt) hold 0.94 to 1.22 of the stars but 0.80 to 1.04 of the flux; their transparency is 0.98 to 1.03, so they are kept and flagged, as are the 21 M 81 frames with a tree in the corner (0.86 to 1.00). NGC 7331 cloud frames 099 to 102, 110 to 113 and 120 to 129 (0.70 to 0.81) are set aside; 103, 114 to 117 and 119 (0.85 to 0.91), at the edge of the cloud, are flagged. The transparency of a frame is held to its own session's median, with no floor taken from other sessions. Not yet checked by eye. | Run `processing.stacking.predict` on a session with known thin cloud and on clear sessions, and compare the frames it names with the frames you judged cloudy. |
| STK-D73 | Pointing off the main field in the set-aside check: star matching, the offset limit and a second field. **Partly measured.** | At least 15 agreeing star pairs; a frame is off the field beyond 0.10 of the frame width from the session's median center; frames off the field that sit within 0.10 of the frame width of each other form a second field when there are at least 2 of them and they are 15% of the matched frames, and are set aside with the reason "Other field", otherwise "Pointing off the main field" | `POINTING_MINIMUM_VOTES` <!-- impl: astrometricslib.pipelines.shared.quality.raw_frame_check.POINTING_MINIMUM_VOTES -->, `OFF_FIELD_POINTING_FRACTION` <!-- impl: astrometricslib.pipelines.stacking.pre_processing.frame_set_aside.OFF_FIELD_POINTING_FRACTION -->, `POINTING_FIELD_MINIMUM_FRAMES` <!-- impl: astrometricslib.pipelines.stacking.pre_processing.frame_set_aside.POINTING_FIELD_MINIMUM_FRAMES -->, `POINTING_FIELD_MINIMUM_SHARE` <!-- impl: astrometricslib.pipelines.stacking.pre_processing.frame_set_aside.POINTING_FIELD_MINIMUM_SHARE --> in `pipelines/shared/quality/raw_frame_check.py` and `pipelines/stacking/pre_processing/frame_set_aside.py` | A frame that points elsewhere forces the stack to be cut to the shared area, or a flipped frame of the same field is moved by mistake. The offset comes from matching the brightest stars with the session's middle frame, as the frame is and turned half a revolution (stored as `frame.pointing_offset_fraction`). On NGC 7331 the 12 frames after the meridian flip (files 046 to 057) read 0.243 and every other frame at most 0.020, with 45 to 147 agreeing pairs; the offsets agree with the stored stack shifts to within 7 px. The 45 flipped frames before the miss read 0.011 to 0.020. M 52 of 2026-10-02: frames 001 to 008 read 0.12 and move. M 31 of 2026-11-04 (121 frames): none but the last frame (121, 0.26) moves. The header RA and Dec did not show the 720 px miss, so they are not used. Second field (2026-11-20, 37 targets): the 12 NGC 7331 frames after the flip are 0.098 of the session, so they are strays; the smallest held pointing of the M 45 ASI session is 2 of 12 frames (0.17), so the share limit lies between them. Not yet checked by eye. | Compare the preview's offsets with the shifts of a stack of the same frames, and check that a flipped frame of the same field reads near zero. |
| STK-D74 | Sky background gradient from the stack's own sky bins: map grid; spread percentiles; fewest finite bins | 64 by 64 bins (median of each); 5th to 95th percentile; at least 30% of the bins | `BACKGROUND_BIN_COUNT` <!-- impl: astrometricslib.pipelines.stacking.post_processing.background_gradient.BACKGROUND_BIN_COUNT -->, `SPREAD_LOW_PERCENTILE` <!-- impl: astrometricslib.pipelines.stacking.post_processing.background_gradient.SPREAD_LOW_PERCENTILE -->, `SPREAD_HIGH_PERCENTILE` <!-- impl: astrometricslib.pipelines.stacking.post_processing.background_gradient.SPREAD_HIGH_PERCENTILE -->, `MINIMUM_FINITE_BIN_FRACTION` <!-- impl: astrometricslib.pipelines.stacking.post_processing.background_gradient.MINIMUM_FINITE_BIN_FRACTION --> in `pipelines/stacking/post_processing/background_gradient.py` | The grid is too coarse to show a tilt or bowl, or the percentiles hide a real corner effect. A stack with fewer than 30% of its 64 by 64 bins taken as sky is not measured, which is also why the preview then sends it to GraXpert. The share was 50% until 2026-11-28; at 30% it matches the sky selection's own least share, and of the 50 library stacks only NGC 2244 changes its plane-or-GraXpert choice (GraXpert to plane, tilt 1.0%), while seven stacks with 43 to 49% sky bins (all with a tilt of 8% or more) stay on GraXpert and are now measured. No limit rests on these values: the rows are measurements only. **Design estimate.** The grid and percentiles were set on one trial of a smooth GraXpert model of the M 52 stack (2026-11-22; 64 by 64 bins, 5th to 95th percentile spread 0.82%, range 1.25%, tilt 0.53%, plane residual 0.18%, round term -0.69%, so dimmer corners). That model is no longer measured, and its numbers were fractions of the model's own median, which was right for that stack because its pixels stay below 1.0. The same measure now runs on the stack's own sky bins (checked 2026-11-28 on the dry-run copy of the library: 41 of 50 stacks measured, level equal to the stack's sky median; on the 21 stacks whose old rows came from a GraXpert model the old and new level agree within 5% for 18, and the old tilt is 0.56 to 1.56 times the new one). No second night or direction comparison between nights was tried. | Compare the map in `<stack stem>_background_sky_map.fits` (the stack's sky bins; `BGLEVEL` is the sky level) and the nine `stacking.background_*` rows of one field over several nights. Check that the tilt direction follows the Moon or the glow of a town, and the round term follows the flat. |
| STK-D75 | Masked stretch of a small bright smooth object (nebula or galaxy targets by default; the user can turn it off or choose a nebula or galaxy that SIMBAD lists in the frame, which skips the kind check): largest share of a region's light in point-like peaks; star-removal box, feather and white-point opening; region brightness (noise widths, multiple of the sky); fewest region pixels; peak noise widths; the region at the target (its place within the plate solution's or the image center's tolerance, and its size over the catalog major axis) | 0.35; 11 px, 7 px and 5 px on the reference setup (4.7, 3 and 2.1 star widths); 5 noise widths and twice the sky level; 200 px; 5 noise widths; 0.05 of the short side (4.7 arcmin on the reference setup) with no plate solution; 0.02 to 1.5 times the catalog major axis | `MASKED_STRETCH_STAR_PEAK_LIMIT` <!-- impl: astrometricslib.pipelines.stacking.post_processing.masked_stretch.MASKED_STRETCH_STAR_PEAK_LIMIT -->, `_STAR_REMOVAL_BOX_PIXELS` <!-- impl: astrometricslib.pipelines.stacking.post_processing.masked_stretch._STAR_REMOVAL_BOX_PIXELS -->, `_FEATHER_PIXELS` <!-- impl: astrometricslib.pipelines.stacking.post_processing.masked_stretch._FEATHER_PIXELS -->, `_WHITE_POINT_OPENING_PIXELS` <!-- impl: astrometricslib.pipelines.stacking.post_processing.masked_stretch._WHITE_POINT_OPENING_PIXELS -->, `_REGION_NOISE_WIDTHS` <!-- impl: astrometricslib.pipelines.stacking.post_processing.masked_stretch._REGION_NOISE_WIDTHS -->, `_REGION_SKY_MULTIPLE` <!-- impl: astrometricslib.pipelines.stacking.post_processing.masked_stretch._REGION_SKY_MULTIPLE -->, `_MINIMUM_REGION_PIXELS` <!-- impl: astrometricslib.pipelines.stacking.post_processing.masked_stretch._MINIMUM_REGION_PIXELS -->, `_PEAK_NOISE_WIDTHS` <!-- impl: astrometricslib.pipelines.stacking.post_processing.masked_stretch._PEAK_NOISE_WIDTHS -->, `_CENTER_TOLERANCE_FRACTION` <!-- impl: astrometricslib.pipelines.stacking.post_processing.masked_stretch._CENTER_TOLERANCE_FRACTION -->, `_MINIMUM_SIZE_RATIO` <!-- impl: astrometricslib.pipelines.stacking.post_processing.masked_stretch._MINIMUM_SIZE_RATIO -->, `_MAXIMUM_SIZE_RATIO` <!-- impl: astrometricslib.pipelines.stacking.post_processing.masked_stretch._MAXIMUM_SIZE_RATIO -->, `MASKED_STRETCH_KNEE` <!-- impl: astrometricslib.pipelines.stacking.post_processing.masked_stretch.MASKED_STRETCH_KNEE -->, `MASKED_STRETCH_CRUSHED_SHARE` <!-- impl: astrometricslib.pipelines.stacking.post_processing.masked_stretch.MASKED_STRETCH_CRUSHED_SHARE --> in `pipelines/stacking/post_processing/masked_stretch.py` | A small bright ring or galaxy core stays a flat white disc, or a bright star's halo is stretched as if it were an object. The second stretch must also keep brightness order across the mask edge: a first version, with its own black and white points, drew M 31's core darker than the bulge just outside the mask. The star-peak limit cannot tell a cluster from a galaxy, so only the target's kind keeps clusters out; the target's position keeps star halos out. **Design estimate, three copies, no GraXpert or Cosmic Clarity.** **Highlight compression, real preview runs of 2026-11-22 on copies of five stacks (the library's preview step with the masked stretch off, GraXpert, Cosmic Clarity and star toning, as "a"; the new step applied to that picture as "b").** One rising curve of the stack value equals the picture at its knee (`MASKED_STRETCH_KNEE`, 0.4) and takes it to 1 at the white point with the slope the picture has there; it applies to every connected pixel of the smoothed stack above the knee level around the object, and the guard is that more than 0.5 of the region's pixels lie above 0.85 in "a" (`MASKED_STRETCH_CRUSHED_SHARE`). Region size as a share of the frame, share of region pixels above 0.85 in "a" then "b", 10th-to-90th percentile spread inside the region, and core minus inner edge (median of the brightest 5% of the region's stack pixels against the pixels within 4 px of its edge): M 31 0.29% of the frame, 0.97 then 0.58, spread 0.048 then 0.094, core minus edge 0.058 then 0.135; M 81 0.013%, 0.82 then 0.69, 0.053 then 0.112, 0.059 then 0.160; NGC 7331 0.003% (226 px), 1.00 then 1.00, 0.028 then 0.091, 0.023 then 0.062; M 57 0.013%, 0.88 then 0.99, 0.048 then 0.124, 0.025 then 0.076, ring minus hole 0.048 then 0.123. M 27 has no smooth bright region on its stack, so the step is not used. Every object, large or small, gained 2 to 3 times the spread, so size is not a rule; the share above 0.85 was 0.82 or more wherever a region existed, and 0.5 is the guard. No pixel pair was reversed in order by construction (one rising function of the stack value inside the region, the picture itself elsewhere). **Knee choice, same copies and the same pictures, knees 0.65, 0.5, 0.4 and 0.3:** M 57 ring minus hole 0.048 (normal) then 0.123, 0.144, 0.159 and 0.175; spread of the region 0.048 then 0.124, 0.146, 0.162 and 0.177. M 31 spread 0.048 then 0.094, 0.118, 0.135 and 0.150, core minus edge 0.058 then 0.135, 0.171, 0.196 and 0.219, and the bright halo within 30 px of the region 0.830 then 0.801, 0.747, 0.710 and 0.675. M 81 spread 0.053 then 0.112, 0.138, 0.154 and 0.169, halo 0.744 then 0.740, 0.694, 0.662 and 0.631. NGC 7331 spread 0.028 then 0.091, 0.109, 0.122 and 0.134. The default is 0.4. The figures that follow are from the first version of the step. Copy run of 2026-11-22 on copies of the library's linear stacks, with the normal stretch and star toning (Siril's stretch written out in NumPy) as "today" and the same picture with the masked stretch as "new". M 57 (ASI533MM, nebula): one region of 1,179 px, white point 0.0377; the ring and hole in the picture read 0.875 and 0.865 today and 0.420 and 0.359 new (ring 90th percentile 0.900 and 0.869); the sky 300 px away stayed 0.136; 2,112 px changed and every pixel outside the mask was identical. M 51 (Nikon DSLR, color, 4000 by 6000 px, galaxy): the galaxy is not a region (its brightest smoothed pixel is 1.06 times the sky). Before the step was tied to the target it blended two bright-star halos (732 and 311 px) and left a dark ring round one star; now no region is at the target (the stack has no plate solution here, so its image center stood in), and the picture is identical. The step is now kept to the one region that holds the target's catalog position and fits its catalog size: M 57 used (plate solution; region 1.07 of the catalog major axis, 1.15 arcmin); M 81 used (image center; region 1,219 px, 0.059 of the 21.4 arcmin axis; white point 0.124); M 31 used (plate solution; 32,104 px, 0.032 of the 199.5 arcmin axis; white point 0.102); M 13 not used (cluster). In every used case the pixels outside the mask were identical. M 13 (cluster): not used because of its kind, and the picture was identical. The region search took 12.5 s on the M 57 stack and 36 s on the M 51 stack. A chosen object (`Target.preview_bright_object`, listed by `bright_object_choices.py` from the stack's plate solution and a SIMBAD query of the nebula and galaxy types, keeping the 40 nearest the center) replaces the target as the anchor; the smoothness, position and size checks still apply, and the record names the mode and the object. Read-only query of 2026-11-22: the list for the M 52 stack holds NGC 7635 (the Bubble Nebula, 9.0 arcmin) among objects near the center. The masked stretch itself has not been run on that choice, so this part is a design estimate. The survey of the library's 38 stacks, of the star-peak share of every bright region, set the limit (see the code comment). | Run the library's preview step on copies of stacks of one nebula, one galaxy and one cluster, read `settings_used.masked_stretch` in `<stack stem>_preview_settings.json` (used, reason, region count and pixels, white point), and compare the picture with the one from `PreviewSettings` of the earlier release. Add a field with a bright star near the target to see whether its halo passes the limit. For a choice, call `processing.enhancement.get_bright_objects` on a solved stack, save one with `set_preview_bright_object`, remake the preview, and read `masked_stretch.mode` and `masked_stretch.object` in the same file. |
| STK-D76 | Master dark combine method | median (`stack dark med -nonorm`), cache recipe `dark-recipe-2` | `build_dark_master_commands` in `drivers/siril/stacking/script_builders.py` and `DARK_MASTER_RECIPE` in `drivers/siril/stacking/staging.py` | One dark frame with a cosmic-ray track reaches the master (sigma rejection left a track of 3,500 ADU, in 1 of 109 30 s darks, at about 4 times the level around it, which printed a dark line into 30 s lights); the median costs about 1.25 times the master's noise (`expected_master_dark_noise` multiplies the predicted master dark noise by sqrt(pi / 2) for it; the master bias and flat are not changed). Reproduced on copied crops of the 109 ASI533MM darks (gain 0, offset 0, 30 s) with Siril 1.4.5: track about 20 ADU on and 4.7 off with sigma rejection, 0.01 on and 0.0 off with the median. The one dark spread is 1.1 ADU (the camera cuts 96% of the pixels at zero), so the master noise is 0.11 ADU (mean) or 0.14 ADU (median), against at least 4.8 ADU read noise (3.8 e- at 0.783 e-/ADU) in each light. The median of data cut at zero sits at 0 where the mean is 0.28 ADU, so the master dark carries no dark-current pedestal (design estimate; no stack remeasured). | Build the master with the median and with sigma rejection and compare the noise of a calibrated 30 s light and the pixels on a known cosmic-ray track. |
| STK-D77 | Dark defects against the dark's own set: reference frames, outlier height, grouping, long track, edge-to-edge track and the outlier-count rule. **Design estimate.** | Median of 7 frames of the set (at least 5 frames in a set); outlier at 16 noise widths above it (the larger of the profile's read noise and the frame's own spread); outliers within 1 px grown and grouped; a track is 30 px or longer; edge to edge is two frame edges and at least 0.5 of the short side; whole-frame search skipped above 0.05 of the pixels outlying; a dark is left out above 0.01 of the frame and 10 robust spreads over the set's median count | `DARK_DEFECT_REFERENCE_FRAMES` <!-- impl: astrometricslib.pipelines.shared.quality.dark_defect_measurement.DARK_DEFECT_REFERENCE_FRAMES -->, `DARK_DEFECT_MINIMUM_SET_FRAMES` <!-- impl: astrometricslib.pipelines.shared.quality.dark_defect_measurement.DARK_DEFECT_MINIMUM_SET_FRAMES -->, `DARK_DEFECT_OUTLIER_NOISE_WIDTHS` <!-- impl: astrometricslib.pipelines.shared.quality.dark_defect_measurement.DARK_DEFECT_OUTLIER_NOISE_WIDTHS -->, `DARK_DEFECT_GROUP_BRIDGE_PX` <!-- impl: astrometricslib.pipelines.shared.quality.dark_defect_measurement.DARK_DEFECT_GROUP_BRIDGE_PX -->, `DARK_DEFECT_LONG_TRACK_PX` <!-- impl: astrometricslib.pipelines.shared.quality.dark_defect_measurement.DARK_DEFECT_LONG_TRACK_PX -->, `DARK_DEFECT_EDGE_STREAK_MINIMUM_FRACTION` <!-- impl: astrometricslib.pipelines.shared.quality.dark_defect_measurement.DARK_DEFECT_EDGE_STREAK_MINIMUM_FRACTION -->, `DARK_DEFECT_WHOLE_FRAME_FRACTION` <!-- impl: astrometricslib.pipelines.shared.quality.dark_defect_measurement.DARK_DEFECT_WHOLE_FRAME_FRACTION -->, `DARK_OUTLIER_COUNT_MINIMUM_FRACTION` <!-- impl: astrometricslib.pipelines.stacking.pre_processing.dark_defect_judgement.DARK_OUTLIER_COUNT_MINIMUM_FRACTION -->, `DARK_OUTLIER_COUNT_MAD_MULTIPLE` <!-- impl: astrometricslib.pipelines.stacking.pre_processing.dark_defect_judgement.DARK_OUTLIER_COUNT_MAD_MULTIPLE --> in `pipelines/shared/quality/dark_defect_measurement.py` and `pipelines/stacking/pre_processing/dark_defect_judgement.py` | A bad dark enters the master, or an ordinary frame is left out. A real particle track must warn and not omit, and a light-struck, warm or satellite dark must be left out. **Design estimate, read-only run on the library's darks, 2026-11-22** (2,011 darks in 62 sets of at least 5 frames, ASI533MM 1,699 in 52 sets and Nikon D5300 312 in 10; three darks in two sets of fewer than 5 are not checked). Outlier height: on the 139 30 s ASI darks (gain 0, offset 0; 96% of pixels at zero), pixels above the set median by 10, 16 and 24 noise widths of 4.88 ADU numbered a median of 738, 47 and 21 a frame, so 16 sits above the heavy tail of the pixels cut at zero, and the pixels of the one cosmic-ray track (100 to 700 ADU) are above 20. Result: 2,008 darks kept, 3 kept with a warning (Dark_636, ASI 30 s, 153 px, the track found by hand; a Nikon 30 s dark at 60 px; a Nikon 300 s dark at 100 px), none left out. The longest group that was not a track was 23 px (ASI 300 s) and no dark held a track from edge to edge or an outlier share near 1%. The 30 darks of another setting that sit in most exposure folders form sets of their own by temperature slot, so no rule met them. The two omit rules are therefore proved on synthetic darks only (tests in `pipelines/stacking/test/test_dark_defects.py`), not on a real satellite or light leak; the 1% floor and the 10 spreads rest on the size of one track (at most 0.2% of a 9 megapixel frame) and are not measured. A cosmic-ray hit is expected about once a 30 s dark on the 1.3 cm2 sensor. | Run `CalibrationFrames.record(kind="dark")` on a copy of the library, read `frame.dark_*` rows and `CalibrationLibrary.dark_defect_verdicts`, and compare the frames named with the darks you judged by eye. Add a frame with a line drawn across it, or a frame taken with the cap off, to a copy of a set and check that it is left out. |
| STK-D78 | Preview stretch black point: largest share of the picture's pixels the stretch may clip to black, and the guard that lowers the black point when the share is exceeded. **Design estimate, six stacks.** | 0.5% (twice the 0.26% that sky noise loses at the 2.8σ shadows clip) | `CLIPPED_SHARE_LIMIT` <!-- impl: astrometricslib.pipelines.stacking.post_processing.stretch_sky.CLIPPED_SHARE_LIMIT --> in `pipelines/stacking/post_processing/stretch_sky.py` | A nebula that fills the frame lifts the measured sky level, the black point lands above the darkest outer sky and the stretch clips it to black; Cosmic Clarity then turns the black into gray and a dark ring shows round the nebula. A limit that is too tight trips on noise alone, and one that is too loose lets a clipped rim through. **Design estimate, six ASI533MM L stacks, no Cosmic Clarity.** Real run of 2026-11-23 on read-only copies in memory (the stack cropped to the picture crop, the sky plane subtracted where the preview does so, and the stretch of `stack_preview` written out in NumPy; library not written). NGC 2244: the old black point 0.044973 clipped 16.7% of the pixels and the radial median of the stretched picture, center to corner in steps of 0.1 half-widths, read 0.179 0.196 0.231 0.245 0.219 0.214 0.189 0.148 0.087 0.050 0.018 0.000 0.000. With the guard the black point is 0.044330 (0.5% clipped) and the profile 0.248 0.262 0.292 0.304 0.281 0.278 0.256 0.222 0.171 0.141 0.115 0.088 0.071: it falls to the corner and has no zero. The linear stack falls from 0.0460 to 0.0447 with no ring. Cosmic Clarity turned the clipped areas into gray at about 0.127, above the real sky near the nebula (about 0.11). The other five stacks, old black point then new, share clipped then new, and the corner value of the profile then new: M 42 0.003458 then 0.003456, 0.53% then 0.50%, 0.087 then 0.088 (guard fired, barely); M 52 (Bubble Nebula) 0.014483 unchanged, 0.18%, 0.119 unchanged; M 31 0.006947 then 0.006907, 3.3% then 0.50%, 0.080 then 0.113 (the old picture clipped the outer sky, so this is the defect fixed); M 101 0.063152 unchanged, 0.28%, 0.122 unchanged; M 13 0.004709 unchanged, 0.26%, 0.124 unchanged. The guard fired on NGC 2244, M 31 and M 42 only. A second method was tried and dropped: the level read as the 5th percentile of the 64 by 64 sky bins' medians fixed NGC 2244 (corner 0.110) but raised the sky of the clean fields by up to 0.02 in display units (M 52 corner 0.119 then 0.141, M 31 corner 0.080 then 0.155). Color stacks are measured on the channel mean only when the stretch is shared (calibrated colors); one stretched per channel keeps Siril's own `autostretch`, which this guard does not reach. Color stacks, 2026-11-24 (five Nikon D5300 stacks, the full preview on scratch copies, library not written): since #199 a calibrated color stack has its green removed in a Siril step of its own and is stretched from the sky measured after that step, as mono stacks are. Siril's own black point sat 3.6 to 3.8 pixel noises below the sky (NGC 6992, NGC 6888, IC 1396, NGC 7023 at 300 mm, NGC 2024) because it uses each channel's spread over every pixel; the measured sky puts it at 2.8. The gain at the sky rose by 1.37, 1.40, 1.30, 1.29 and 1.33 times in that order, the sky landed within 0.005 of the old level (0.123 to 0.129), the sky noise in display units rose from about 0.03 to 0.04, and the median star color changed by 0.02 or less (G/R and B/R, 5 px radius, 300 stars). The guard did not fire. NGC 2024 and NGC 7023 look no worse; the Veil in NGC 6992 and the faint dust of IC 1396 show more. No other camera or Cosmic Clarity setting was tried. | Run the library's preview step on a copy of a nebula stack that fills the frame (NGC 2244) and read `settings_used.stretch_sky` in `<stack stem>_preview_settings.json` (`black_point`, `clipped_share`, `first_clipped_share`, `guard_lowered_black_point`). Compare the picture's outer sky with and without Cosmic Clarity, and repeat on a galaxy and a cluster. |
| STK-D79 | Largest exposure ratio over which a short list of frames is folded into an exposure group; frames with no group within it are left out of the stack. **Design estimate, not measured.** | 2 (inclusive: 30 s and 120 s fold into 60 s, 20 s does not) | `MAXIMUM_EXPOSURE_FOLD_RATIO` <!-- impl: astrometricslib.pipelines.stacking.processing.exposure_groups.MAXIMUM_EXPOSURE_FOLD_RATIO --> in `pipelines/stacking/processing/exposure_groups.py`; the left-out frames are recorded by `_drop_unfoldable_exposures` <!-- impl: astrometricslib.pipelines.stacking.frame_screening._drop_unfoldable_exposures --> in `pipelines/stacking/frame_screening.py` | A folded frame is scaled by the exposure ratio (STK-D10), so its noise grows by that ratio and its star profile and sky level lie outside what the group's calibration covers. With no limit, a single 20 s frame joined the 117 frames of 60 s on M 31, and a single 300 s frame joined the 30 s frames on M 42 (10 times). A limit that is too tight leaves out frames that would have helped; one that is too loose folds noisy, badly scaled frames. Motivating headers, read-only, ASI533MM, 2026-11-23 (no frame measured): M 31 has 117 frames of 60 s and one each of 20, 30 and 120 s; M 45 has 6 of 300 s, 2 of 60 s and 1 of 30 s; M 81 has 30 of 60 s, 12 of 300 s, 1 of 30 s and 2 of 600 s; M 42 has 21 of 30 s and 1 of 300 s; M 101 has 30 of 180 s, 5 of 300 s and 4 of 30 s. With the limit of 2, the single 20 s (M 31), the 300 s (M 42, M 27), the 30 s and 60 s (M 45) and the 30 s (M 101) frames are left out; the 30 s and 120 s of M 31 and the 30 s and 600 s of M 81 still fold. | Stack one target with a lone frame of each of 1.5, 2, 3 and 4 times the group length, once with the frame folded and once without it (`processing.stacking.run(target, frames=...)`), and compare the stack noise (`QualityStacks.measure(path, compare_to=...)`) and the star width near the frame's own stars. The limit is the largest ratio where the folded stack is not worse. |
| STK-D80 | Share of a stack's weight whose frames must have a measured star width before the stack's expected width is given and the sharpness limit (STK-25) is judged. **Design estimate, not measured.** | 0.9 | `EXPECTED_FWHM_MINIMUM_WEIGHT_SHARE` <!-- impl: astrometricslib.pipelines.stacking.fwhm_sampling.EXPECTED_FWHM_MINIMUM_WEIGHT_SHARE --> in `pipelines/stacking/fwhm_sampling.py` | A color frame with no stored width cannot be measured when the stack is judged, so a night that was never measured drops out of the prediction. NGC 6888 (Nikon D5300, restacked 2026-11-24): 89 of 156 frames had a width, the missing ones nearly all from the wider second night; the prediction was 2.9 px against 4.7 px for all frames, and the limit failed a stack that each exposure group showed was not blurred. | Remove the stored widths of one night of a multi-night stack, judge it again, and find the share below which the prediction moves by more than the 1.2 limit's margin over normal stacks. |
| STK-D81 | Color denoise of a color stack's preview: strength of Cosmic Clarity's color (chroma) smoothing. **Partly measured.** | 0.3 (the brightness strength stays at 0.5, STK-30); a single-channel stack gets none | `PREVIEW_COLOR_DENOISE_STRENGTH` <!-- impl: astrometricslib.foundation.config.PREVIEW_COLOR_DENOISE_STRENGTH --> in `foundation/config.py`, used by `denoise_with_cosmic_clarity` <!-- impl: astrometricslib.pipelines.stacking.post_processing.preview_cosmic_clarity.denoise_with_cosmic_clarity --> in `pipelines/stacking/post_processing/preview_cosmic_clarity.py` | Luminance-only denoise leaves the color speckle of a color stack. Too weak leaves it; too strong turns the stars gray. **Partly measured, one target.** 2026-11-24, 1000 by 1000 central crop of the NGC 6992 Nikon D5300 preview. Sky speckle was the spread of the red-minus-blue difference (pixel minus its 15 px box mean, sky = darkest 60% of pixels, in display levels 0 to 255); star color was the median of the absolute value of R/G minus B/G over unsaturated stars. Luminance-only denoise: speckle 6.81. Full mode at brightness strength 0.5 and color strength 0.1, 0.2, 0.3, 0.5: speckle 5.78, 4.34, 2.92, 0.30; star color 0.240, 0.232, 0.223, 0.203 and near 0 (gray stars at 0.5). 0.3 more than halves the speckle and keeps about 85% of the star color. Limits: measured on the finished JPEG, not on the stretched image the pipeline feeds in; one target and one camera. | Remake the preview of a color stack on a copy of the library with `color_denoise_strength` set to 0.1, 0.2, 0.3 and 0.5 and compare the red-minus-blue sky speckle and the star color index on the pictures. |
| STK-D84 | Stack crop of a stack of exposure groups: width of a lined-up group's resampled border that does not count as covered. **Design estimate, not measured.** | 3 pixels | `_ALIGNED_EDGE_MARGIN_PX` <!-- impl: astrometricslib.pipelines.stacking.post_processing.stack_crop._ALIGNED_EDGE_MARGIN_PX --> in `pipelines/stacking/post_processing/stack_crop.py`, used by `frame_coverage_counts` <!-- impl: astrometricslib.pipelines.stacking.post_processing.stack_crop.frame_coverage_counts --> | The crop counts coverage from each frame's transform on its own group's grid, so a group moved onto the reference group (by a shift, a rotation and a scale) was counted as covering everything. NGC 6992 (2026-11-24): the 17 frames of the 300 s group were moved 527 rows with a 179.53 degree turn, so the first 524 rows of the trimmed stack hold only the 47 frames of the 180 s group (73%, under the 85% rule), but the old count gave 64 of 64 and the picture kept them, with a faint dark line at the group's edge. The cubic spline of the resampling mixes the empty border into pixels within two pixels of the edge, so those pixels are not counted. Three is that reach plus one for the counted grid's spacing. Too small keeps a spline-edge pixel; too large cuts real data. | Count the coverage of a stack of aligned groups with and without the margin, and compare the picture's rows at the group's edge with the stack's interior (the rejection map's boundary marks the edge). |
| STK-D85 | Retired: the fewest stars in each quarter for a distortion correction was removed with the correction (2026-11-28) | None | None | None: Siril fits the lens distortion of each group stack itself ([STK-64](#stk-64)). | None. |
| STK-D86 | The library's white point, Gaia stars like the Sun: the white-balance check of a color preview, the calibration when Siril's fails (no largest change then), and the white point of the color picture of a monochrome stack: color band, magnitude range, fewest stars, largest change, measuring circle, sky ring, isolation and the magnitudes asked of the Gaia archive. **Design estimate, two stacks.** | BP - RP 0.75 to 0.90 (0.70 to 1.00 if short); G 10.5 to 13.5; at least 15 stars; change of at most 20%; circle 10 px, ring 15 to 21 px, isolation 24 px (on the reference setup, scaled by the star width) | `SUN_LIKE_COLOUR_RANGE` <!-- impl: astrometricslib.pipelines.stacking.post_processing.sun_like_balance.SUN_LIKE_COLOUR_RANGE --> `SUN_LIKE_WIDE_COLOUR_RANGE` <!-- impl: astrometricslib.pipelines.stacking.post_processing.sun_like_balance.SUN_LIKE_WIDE_COLOUR_RANGE --> `SUN_LIKE_MAGNITUDE_RANGE` <!-- impl: astrometricslib.pipelines.stacking.post_processing.sun_like_balance.SUN_LIKE_MAGNITUDE_RANGE --> `SUN_LIKE_MINIMUM_STARS` <!-- impl: astrometricslib.pipelines.stacking.post_processing.sun_like_balance.SUN_LIKE_MINIMUM_STARS --> `SUN_LIKE_MAXIMUM_CORRECTION` <!-- impl: astrometricslib.pipelines.stacking.post_processing.sun_like_balance.SUN_LIKE_MAXIMUM_CORRECTION --> `SUN_LIKE_APERTURE_RADIUS_PIXELS` <!-- impl: astrometricslib.pipelines.stacking.post_processing.sun_like_balance.SUN_LIKE_APERTURE_RADIUS_PIXELS --> `SUN_LIKE_ANNULUS_RADII_PIXELS` <!-- impl: astrometricslib.pipelines.stacking.post_processing.sun_like_balance.SUN_LIKE_ANNULUS_RADII_PIXELS --> `SUN_LIKE_ISOLATION_PIXELS` <!-- impl: astrometricslib.pipelines.stacking.post_processing.sun_like_balance.SUN_LIKE_ISOLATION_PIXELS --> in `pipelines/stacking/post_processing/sun_like_balance.py`; `shared.gaia_colour_magnitude_range` = (10.5, 15.0) <!-- impl: astrometricslib.pipelines.shared.gaia_star_colors.GAIA_COLOUR_MAGNITUDE_RANGE --> in `pipelines/shared/gaia_star_colors.py`; `SKY_LEVELLING_MAXIMUM_OFFSET` <!-- impl: astrometricslib.pipelines.stacking.post_processing.sky_levelling.SKY_LEVELLING_MAXIMUM_OFFSET --> `SKY_LEVELLING_SKY_SAMPLE` <!-- impl: astrometricslib.pipelines.stacking.post_processing.sky_levelling.SKY_LEVELLING_SKY_SAMPLE --> in `pipelines/stacking/post_processing/sky_levelling.py` | Siril PCC logs an imprecise solution and leaves stars like the Sun with a color cast, and the star-based fallback assumes the median star is neutral. Read-only run of 2026-11-24 on scratch copies of NGC 6992 and NGC 7023 (300 mm), after Siril PCC with its local Gaia file, before any gradient removal: the red-to-green ratio of sun-like stars grows with the measuring radius (NGC 7023: 0.97 at 5 px, 1.10 at 8, 1.14 at 10, 1.16 at 12; NGC 6992: 1.15, 1.14, 1.15, 1.14), so a small circle reads the core and not the star; 10 px is within 3% of the leveling-off value. With the 10 px circle the check used 225 stars on NGC 6992 (red to green 1.127, blue to green 0.971, gains red x0.887 and blue x1.030) and 151 on NGC 7023 (1.124 and 1.011, gains x0.890 and x0.989); measured again after the correction both ratios were 1.000. Near the Sun's color the ratios change by about 0.03 (red) and 0.05 (blue) per 0.1 of BP - RP. The empty-sky level of the three channels, measured with `measure_sky_background` on the stretched pictures, gave green over the mean of red and blue of 0.952 (NGC 6992) and 0.925 (NGC 7023) with PCC then Remove Green Noise, 0.987 and 0.977 with PCC alone (STK-28), and 1.014 and 0.987 with PCC and this check. The Gaia colors took 41 to 71 s to download the first time (16 to 40 tiles) and are read from the disk afterward. Not measured: other cameras, other fields with dust, the full preview chain with gradient removal, the largest change of 20% (it is above both corrections found, 11 to 13%). Sky levelling after the stretch (2026-11-24, read-only, in memory, on the finished NGC 6992 picture): sky of red, green, blue over the darkest 60% read 28.0, 30.8, 30.2 of 255 (green over the mean of red and blue 1.060); the levelling measures the darkest half with `measure_sky_background` and added red +0.014 and blue +0.003 (0.05 limit, 13 levels, a design estimate), giving 31.7, 30.8, 31.0 (0.985). Over the whole frame the skies already agreed (33.3, 33.6, 33.3) because red has more contrast than green; one offset cannot fix both. The darkest half held the red skirts of the faint stars on the Nikon 300 mm pictures, so their sky came out red; since 2026-11-25 the sky is measured on true sky only, at least 12 px from any star and within two sky spreads of the sky level of the picture smoothed over 6 px (`SKY_LEVELLING_SKY_SAMPLE`, the sky sample of STK-62). Full preview chain on scratch copies (STK-63): true-sky red minus green went from +2.6 (M 45), +1.8 (NGC 7023), +4.8 (M 101), +3.4 (M 81) and +1.7 (M 27 at 405 mm) levels of 255 to within 0.31 of zero. Not measured: other targets, a crowded field that falls back to every pixel near the sky level. | Run the library's preview step on a copy of a color stack and read `settings_used.white_balance_check` in `<stack stem>_preview_settings.json` (`star_count`, `red_gain`, `blue_gain`, the ratios before and after, and `reason` when it was not applied). |
