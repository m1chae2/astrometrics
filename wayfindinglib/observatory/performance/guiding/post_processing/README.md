# Guiding: what should change?

This stage turns the checks and measurements of a night into advice, with the most serious statement first. It looks at these points in order:

1. Too few samples to judge. The analysis stops here.
2. A failed calibration, which should be repeated with a bright, focused star.
3. A weak guide star, many lost frames or many excursions. The logs cannot show the cause, so the statement lists the usual ones.
4. Guide equipment that differs from the settings.
5. A guiding error above the limit.
6. Exposures that are longer than the guiding allows, with the longest length that would have worked.

A statement has less confidence when the guide star was weak or when the limits only partly fit the equipment of that night.

| File | Purpose |
| --- | --- |
| `recommend_for_guiding.py` | Applies the rules and writes the statements |

Overview: [Guiding analysis](../README.md).
