# Data access

This folder reads the settings that describe the observatory: its equipment, its site and its safety rules. It also saves the ones that say how the equipment is operated. The rest of the library asks this folder instead of opening the settings file, so every part works from the same values.

Terms are defined in the [glossary](../../documentation/Glossary.md).

A missing setting is never taken as permission. Without a delegation policy, Ekos keeps control of every device. Without safety rules, the safety status is unknown.

## Files

| File | Purpose |
| --- | --- |
| `equipment_catalog_reader.py` | Reads the telescopes, cameras and guide scopes, and which of them are active |
| `equipment_settings_file.py` | Reads, checks and saves how a set of equipment is operated: pointing limits, meridian flip, cooling limits, device protocols and blocked sky |
| `delegation_policy_reader.py` | Reads which program, this app or Ekos, may command each device |
| `safety_policy_reader.py` | Reads the weather and safety rules |
| `site_profile_reader.py` | Reads the latitude, longitude and elevation of the observatory |
| `telescope_options.py` | Keeps what the telescope last said, such as the filters in its wheel |
| `ekos_start_record.py` | Keeps what the app did since the telescope's software started, so that it connects the devices only once |

## Related pages

- [Settings](../../documentation/user_interface/manual/settings.md)
- [Monitoring, control and planning](../../documentation/observatory/planning_control_review.md)
- [Models](../models/README.md)
