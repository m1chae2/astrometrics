# Result quality

This folder judges the data collected for a target and says what to do next. It reads the measurements that the pipelines stored, compares them with limits, and returns statements such as "take more frames" or "retake the flats". Planning uses it for a target and review uses it for a night, so both give the same advice. Statements are worked out on each request and are never stored, because a stored one would be wrong as soon as the equipment or a limit changed.

Terms are defined in the [glossary](../../../documentation/Glossary.md).

## How a judgment is made

1. **Read the inputs.** The stored measurements, the capture settings and the observing conditions are collected in one place.
2. **Apply the rules.** Each rule has one row in a table. The row names the measurements it reads, its limits, its wording and the kind of change it asks for. Missing data gives a statement that names what is missing.
3. **Account for lost time.** Each frame is compared with a good reference frame. The lost time is split among causes such as a wide star, a bright sky or low altitude. A cause that cannot be measured is listed as such.
4. **Forecast the noise.** The forecast says how much more frames would reduce the noise of a stack. Noise that stays the same in every frame sets a floor that more frames cannot pass. Earlier forecasts are checked against the stacks that followed.
5. **Write the statement.** Each statement gives its evidence, its limits and how well its rule is supported. It has a technical text and a plain text; the app shows the plain one. The advice never asks for new equipment.

## Files

| File | Purpose |
| --- | --- |
| `rules.py`, `star_result_rules.py`, `session_rules.py` | Hold the rules for a target, for one star and for a night |
| `all_rules.py` | Joins the three rule tables into one list |
| `judge_results.py` | Applies the rules that compare one measurement with one limit |
| `report_rules.py` | Applies the rules that need several measurements |
| `evidence_order.py`, `plain_text.py` | Sort the evidence of a statement and help write its plain text |
| `exposure_request.py` | Turns "take more frames" into a row of an observation package |
| `efficiency.py`, `aggregates.py` | Find what each frame is worth and add up the lost time |
| `science_goal.py` | Chooses what the data is judged for, such as a faint object or a spectrum |
| `noise_growth.py`, `forecast.py` | Forecast the noise of a stack and check earlier forecasts |
| `fixed_pattern_location.py` | Finds where noise that does not average out comes from |
| `sky_model.py`, `moon_extinction_tuning.py` | Model the brightness of the sky from the user's own frames |
| `focus_drift.py`, `guiding_exposure.py` | Find how temperature and guiding limit sharpness |
| `capture_overheads.py` | Measures the time spent between exposures |
| `starting_point.py` | Suggests a first exposure for a target with no frames |
| `allowed_capture_values.py` | Says which camera settings a plan may ask for |
| `observing_values.py`, `guiding_join.py`, `library_inputs.py` | Collect the conditions, the guiding and the stored data of the frames |

## Related pages

- [Quality checks](../../../documentation/introduction/judging_quality.md)
- [Monitoring, control and planning](../../../documentation/observatory/planning_control_review.md)
- [Quality models](../../models/quality/README.md)
- [Analytics](../README.md)
