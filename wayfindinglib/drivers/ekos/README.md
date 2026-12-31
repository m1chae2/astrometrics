# Ekos

Ekos is the part of KStars that runs a telescope. Ekos often runs the night by itself. This folder hands it the night's plan, talks to it, and reads the log files it writes, which are the record of what happened.

Terms are defined in the [glossary](../../../documentation/Glossary.md).

## Sending a night

The plan is two kinds of file: a schedule that lists the targets, and one list of exposures for each target. The app writes them to the telescope computer and asks Ekos to load and start them. Ekos gives up on a target after five failed tries and goes on with the next. The commands travel over D-Bus, the way one program on a Linux desktop asks another to do something.

## Focus

Ekos does the autofocus. The plan has it focus once after the first slew, and again only when the focuser temperature has changed by a set amount. Without an autofocus, Ekos counts the change from the temperature when it first read the sensor. The app can also ask for one, after the picture being taken. If that one fails, the app says so and resumes the pictures. If a focus that Ekos runs by itself fails, Ekos retries it, then gives up the target and goes on to the next. The last good autofocus and the temperature now come from the analyze log.

## Dithering

A *dither* is a small move of the telescope between pictures. Whether Ekos dithers, how far and how often are settings for the whole night. The largest size of the plan is used, turned into pixels of the guide camera, and the shortest interval. Each row of the plan also says its own interval, but Ekos uses it only after a picture series has dithered once. It counts the first one from its own setting, and starts counting again each time it starts a series: for the next one, or after a stop or a new send. A pause does not restart it. The guider is also given a few seconds to hold its new place before the next picture, at most ten. Your own settings, these four, are saved on the telescope computer and put back after the night, unless you changed them meanwhile. A longer settle time of yours is kept. A plan with no dithering switches dithering off for the night.

## What is read

1. **The analyze log.** It records where the mount pointed, the temperature, each finished or cancelled exposure, each autofocus run and the changes of the guider. The star size and shape are kept only when Ekos measured them. The right ascension and hour angle are left out, because Ekos writes them in mixed units.
2. **The KStars text log.** It records the dithers. A *dither* is a small deliberate move between exposures, which spreads the camera's flaws across the stack. The reader notes the size of each dither, whether it worked and how long the guider took to settle. It also records what the Polar Alignment Assistant measured.
3. **The guide log.** Ekos writes it in the format of PHD2, so the PHD2 driver reads it, not this folder.

Local times are changed to universal time. A damaged line is skipped, and the rest of the file is still read.

## Files

| File | Purpose |
| --- | --- |
| `plan_files.py` | Writes the schedule and exposure files of a night, with set starts in the time of KStars's own site; a job that a set start can break off gets a copy that finishes it |
| `dark_files.py` | Writes the capture lists of a night's flats, darks and bias frames, and the script that holds the night open for them |
| `dawn_files.py` | Writes the script that stops and parks a night when the dark ends |
| `change_files.py` | Writes the scripts that change a running night between two targets |
| `play_files.py` | Writes the script that takes up slack in the mount's gears when guiding starts |
| `scheduler_lock.py` | Lets only one thing at a time stop or start the scheduler |
| `dbus_client.py` | Calls Ekos on this computer, or on the telescope computer over SSH |
| `analyze_log_parser.py` | Reads the analyze log of a session |
| `kstars_log_parser.py` | Reads the dithers and the polar alignment results from a KStars text log |

## Related pages

- [Monitoring, control and planning](../../../documentation/observatory/planning_control_review.md)
- [Session analysis](../../observatory/performance/README.md)
