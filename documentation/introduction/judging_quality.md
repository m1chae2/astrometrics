# Quality checks

## Principle

Each frame has associated measurements: star width, sky brightness, guiding error, and the number of frames kept or set aside. The app compares each measurement with a limit. Limits differ between telescopes, because a star width that is acceptable for one setup may be poor for another. The app sets its limits from the equipment of the user.

## Warnings

When a measurement crosses its limit, the app shows a warning in plain words:

- The finding, such as "stars are wider than usual."
- The measurements behind the finding, and the limit.
- The kind of action that might help, such as refocusing or retaking flats.

A warning covers frames already taken. A recommendation covers the next action. A limit note states that the equipment cannot do something. The app never recommends buying gear.

When too few frames exist or a needed measurement is missing, the app reports "not enough data" and names the missing item. It does not estimate, and it does not count this result as a pass.

Examples: for guiding error, check polar alignment. If stars widen as the night gets colder, refocus more often.

## Equipment baselines

From the frames of the user, the app learns settings for each camera setup: the usual star width, the sky brightness at the site, and the guiding error that the exposures tolerate before stars blur.

The app compares a night with two references: what the equipment could deliver in theory, and earlier nights. The second comparison requires history. Until history exists, the app reports that there is no history yet and uses the first comparison. The theory comparison also detects lasting problems: if focus is always slightly soft, every night appears normal against the others.

## Night review and target selection

After a night, the app shows where the time went: frames set aside for clouds or trailing, and kept frames weakened by bright sky or poor seeing. This identifies what to fix first.

The app also forecasts the improvement a target would gain from additional frames. Each added hour helps less than the previous one. Eventually a fixed pattern, such as a flat-field residual, becomes the limit, and the app recommends fixing the cause.

To suggest a target for tonight, the app predicts the sky brightness at the site, including the Moon, and ranks targets by the expected benefit of one hour of imaging. A target with no frames is marked as new.

## Locations in the app

- **Stellar Analysis panel.** The first card is a quality card with a short statement, a label for its reliability, and an Evidence button that opens the supporting frames in the Image Viewer.
- **Calibration Library** in the Observatory Manager. Each set of darks, biases and flats shows OK, Warning or Not checked, with the reason.
- **Targets panel** in the Observatory Manager. For a past night, each target shows the number of warnings found in that night's review.

The AI companion also provides night reviews and the target ranking.

## Limit confidence labels

Each limit carries a label, shown with each statement:

- **Measured.** Checked on real data, with the targets named.
- **Partly measured.** Checked on some real data, but not all the data it covers.
- **Design estimate.** A reasoned starting value not yet checked on real data. Statements based on it are shown as tentative.

## Related pages

- [User manual](../user_interface/user_guides/User_Manual.md)
- [Processing tutorial](../user_interface/user_guides/Image_Processing_and_Analysis_Tutorial.md)
- [Stacking](../pipelines/stacking.md)
