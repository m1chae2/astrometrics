# Capture: what should change?

This stage turns the checks and measurements of a night into advice, with the most serious statement first. It looks at these points in order:

1. Too few frames to judge. The analysis stops here.
2. Exposures that are not in the library, which can still be downloaded or sorted.
3. Frames without measurements, and unusually many cancelled exposures.
4. A sensor temperature that changed too much for one set of dark frames.
5. Overexposed stars in spectral frames, with a shorter exposure to try. The advice holds only if the star is the target, because the frames do not say which star is.
6. Stars that are wider or less round than on earlier nights. The frames cannot show the cause, so the statement lists the usual ones: the air, focus and tracking.

A night within its limits gives no statement.

| File | Purpose |
| --- | --- |
| `recommend_for_capture.py` | Applies the rules and writes the statements |

Overview: [Capture analysis](../README.md).
