# Models

This folder defines the records that the observatory library passes between its parts and sends to the app, such as an observation package, a night plan or a guiding result. A record checks its own fields when it is made, so a wrong value is found early. The records only hold data. The calculations are in the [analytics](../analytics/README.md) folder.

Terms are defined in the [glossary](../../documentation/Glossary.md).

## Folders

| Folder or file | Purpose |
| --- | --- |
| `equipment_and_site/` | The telescope, cameras, site and enclosure, their calibration records, and the limits of the equipment |
| `planning/` | Observation packages, mosaics, depth goals, target reports, tonight's ranking and the sky data for the Planetarium |
| `session/` | What happened in a night: the plan and its progress, guiding, capture, pointing, and the results of each analysis |
| `policy/` | Which program may command each device, the safety rules, and how faults are handled |
| [`quality/`](quality/README.md) | The statements and rules that judge data |
| `control_status.py` | The status of the mount, camera, guider, safety and equipment |

## What to know

- An observation package carries a revision number. An edit made from an old copy is refused, so two windows cannot overwrite each other.
- A limit that protects the equipment comes from the equipment profile. The library refuses to run without it and never guesses one.
- The camera rotation is in degrees east of north, as Ekos and KStars give it.
- Each value of camera gain and read noise says where it came from and how well it is supported.

## Related pages

- [Stored data](../../documentation/introduction/stored_data.md)
- [Monitoring, control and planning](../../documentation/observatory/planning_control_review.md)
- [Public interface](../api/README.md)
