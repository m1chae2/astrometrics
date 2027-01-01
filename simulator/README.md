# Simulated observatory

This folder holds a telescope that exists only on this computer. With it, the app can point, guide, take frames and process them without real equipment. The app uses it when Observatory source is set to Simulated in Settings, and the [performance measurements](../build/tpm/README.md) use it too.

Terms are defined in the [glossary](../documentation/Glossary.md).

## How a session runs

1. **Read the choice.** A launcher starts first and reads which observatory was chosen. For the real telescope it starts the app's backend and does nothing more.
2. **Build a world.** A *world* is one temporary folder for the session. It holds copies of the databases and shows the real frames read only. The finished copies are kept for the next start, which uses them again while the real databases are unchanged. They take as much disk space as the databases.
3. **Fit the simulators.** The recorded nights show how the real telescope behaves. The simulated cameras and the pointing errors are set to match. The guide speed is the middle value over all nights with a good calibration. A repeating error is simulated only when the runs agree on one. The result is kept and used again. When the recorded data or the code changed, the session starts with the last result and fits again in the background, for the next start. A start waits for the fit only when there is no result yet or the equipment changed.
4. **Start the stand-ins.** The mount points at a library target that is up. A *stand-in* takes the place of a real device or computer. The INDI simulators play the devices. A folder plays the telescope computer, and the app reaches it over SSH, as it reaches the real one. The real guiding program PHD2 runs on a hidden screen; if it cannot start, a stand-in plays a recorded guide log. KStars runs hidden too.
5. **Run the app.** The backend runs as it would at a real telescope. For a target with real frames, the camera can deliver those instead of drawn ones.
6. **Clean up.** When the backend ends, the launcher stops the stand-ins and deletes the world's library.

## Design rules

- **The real library is never written.** A session is refused if its settings name a real folder.
- **Downloaded catalog files are shown read-only.** The app in the simulator reads the same offline catalogs as the real app, and keeps its own cached online answers.
- **Nothing leaves this computer, except for the cloud forecast.** KStars is started with no way to the internet. The session ends if the app's backend has a connection to another computer. A phone that connects to the app is let through. When the app itself starts the simulator, it also asks Open-Meteo how cloudy the night will be. This sends the observatory's latitude and longitude, rounded to about 1 km. Tests and a failed simulator send nothing.
- **A failed simulator never falls back to the real telescope.** The app then runs with no telescope and shows SIMULATOR FAILED.
- **Drawn frames are marked.** Their noise and depth do not describe a real sky, so their quality measurements carry a warning.
- **The app does not depend on this folder.** A change to the app must also help a real observatory.

## The same road as the real telescope

The app has one way to reach a telescope, and no code of its own for the simulator. SSH is the program that runs commands on another computer. The simulator starts an SSH server on this computer, under the name `telescope.localhost`. The plan of a night, the state of Ekos, the pictures, the logs and the connection to PHD2 all go through it.

- The server listens on this computer only. It makes new keys at every start, and only the app's key opens it. It ends with the simulator. Your own `~/.ssh` is not used.
- The app finds the logs and settings of KStars at the places where the real telescope computer has them.
- Commands share one connection, so that a reading of the night needs no new login.

## KStars

Ekos, the part of KStars that runs a night, is always open on the real telescope computer. So the simulator opens KStars too, and closes it at its end. Its window is on a hidden screen.

- **It uses the KStars installed on this computer** (the Flatpak), with its normal settings. The simulator writes the profile "Astrometrics Simulator" at every start, with the simulated devices, the site and the options of the real telescope. Other profiles stay.
- **It reaches this simulator only.** The ports in its profile are read back and compared before it starts. With another telescope's port it does not start.
- **Its scripts stay in its sandbox.** At the end of a night KStars runs a small script that waits for the dark frames. A Flatpak would run it outside, which needs a special right. The simulator starts KStars so that it runs scripts beside itself, as at the telescope.
- **An open KStars is left alone.** The simulator then starts none.
- **Without KStars** the simulator works, but a night, Start Capture and Start Alignment do not. The log says why. Set `ASTROMETRICS_SIMULATOR_KSTARS=off` before the start to keep it closed.

Ekos needs star index files to center a target. Copy them to `~/.var/app/org.kde.kstars/data/kstars/astrometry`.

## The camera's cooler

INDI's camera simulator cools and warms, but it has no cooler switch, and the real camera has one. A small program adds the switch, so that Warm Up can be tried here. A new set temperature turns it on, as on the real camera.

## The flat panel

While the camera takes a flat, a panel is lit in front of it: a flat then has the level of the real flats through the wheel's filter, so Ekos finds its exposure as at the telescope. Darks and bias frames stay dark.

## The mount

The real mount's driver (Star Adventurer GTi) plays the mount. It comes with the Flatpak KStars. A small program plays the mount's two motors on a serial port that exists only in software. The driver cannot tell the difference. So parking, the side of the pier, the slew times and the limits behave as at the telescope.

- **Pointing errors.** The motors turn perfectly, so the picture of the main camera is shifted instead. Each new target gets a new error, as large as in the recorded nights.
- **Play in the gears.** Both axes have the play that was measured on 29 December 2026. Both cameras see it, so PHD2 loses the star as it did that night. The mount goes on saying that it tracks. A motor turn that the driver keeps out of the step count, to take up the play, counts here too.
- **East and west.** After a slew whose last move in right ascension was to the east, the telescope goes with the motor for 50 to 110 seconds. Then it stands still for about 2 minutes, then it follows again. A slew of 30 arcminutes or more to the west ends without this. A shorter move to the west takes away only its own length.
- **North and south.** A guide pulse that turns round first crosses 39 arcseconds of play. In the two minutes after a slew, the telescope drifts 2 to 11 arcseconds.
- **Without the driver.** If it cannot run, INDI's telescope simulator plays the mount, and the settings page says so. Set `ASTROMETRICS_SIMULATOR_MOUNT=simulator` before the start to choose that yourself.

## Faults of the real telescope

`ASTROMETRICS_SIMULATOR_TROUBLE`, set before the start, changes how the telescope misbehaves. It holds names and numbers, for example `dec-home=5.3,clock=-349200`.

The first three are on without being named, because the real telescope always does them. The others are off.

| Name | Unit | Usual value | What it does |
| --- | --- | --- | --- |
| `ra-play` | arcminutes | 30 | Play of the right ascension axis. 0 turns it off. |
| `dec-play` | arcseconds | 39 | Play and drift of the declination axis. 0 turns it off. |
| `filter-focus` | focuser steps | -40 | The Spectroscopy filter is sharpest this many steps from the other filters. Negative is below. |
| `dec-home` | degrees | off | The telescope was turned this far from its home mark when the mount was switched on. The error changes its direction with the side of the pier. It turns the random pointing errors off. |
| `park-short` | degrees | off | Parking stops this far short of home in declination, and the mount says that it is parked. |
| `polar-nan` | 1 is on | off | The mount reports its polar alignment error as "not a number". |
| `clock` | seconds | off | The telescope computer's clock is wrong by this much. Negative is behind. Only what the app reads changes: commands over SSH and PHD2's messages. No clock of this computer is touched. |
| `guide-drop` | seconds | off | The guide camera drops out this long after the night's first picture of the sky, as when its cable slips. It stays away until you press Connect. |
| `mount-drop` | seconds | off | The same for the mount. After Connect it says that it is parked, although it is not. |
| `computer-faults` | 1 is on | off | The telescope computer's log tells of a restart, a guide camera whose cable slipped, and low voltage. |

`ra-play`, `dec-play`, `dec-home`, `park-short`, `polar-nan` and `mount-drop` need the real mount's driver. A test that needs a mount that follows its motors sets `ra-play=0,dec-play=0`.

PHD2 itself warns that it cannot correct the mount when the telescope stands still for long enough. For a faster fall in temperature, see [Focus drift](#focus-drift).

## Values from the telescope

Some settings of the real telescope are not in the app's records: the names of the filter wheel's slots, the focuser's backlash, the guide camera's exposure, and the options of Ekos. They were read from the telescope computer, and `recorded_telescope.py` holds them. The simulated devices take the first three at every start.

The options of Ekos go into KStars at every start.

## The site

The simulator stands at the site in your settings. To put it somewhere else, set `ASTROMETRICS_SIMULATOR_SITE` before the start to a latitude, a longitude and an elevation in meters, for example `19.82,-155.47,4205` for Mauna Kea. Your settings stay as they are.

Use this for pictures of the app that others will see. The directions and the sunset times on the screen show where the observer is. `npm run docs:screenshots` takes the pictures of the manual, and saves none that show another place than Mauna Kea.

## Star brightness

The main camera draws a star as bright as in the real frames; without a fit it uses the measured brightness of the 75 mm telescope. A short frame then shows about as many stars as a real one. The guide camera keeps its own values, because guiding works with them. The simulators draw no photon noise, so the noise of a 3 second sky is added to the read noise; longer frames are cleaner than real ones.

## Focus drift

The focuser temperature starts at 15 °C and falls by 1.5 °C each hour, as on the recorded nights. The best focus moves with it, by the amount the recorded nights give (7.2 focuser steps per °C without them). Stars widen away from best focus, so Ekos can run a real autofocus. For a short test, set `ASTROMETRICS_SIMULATOR_FOCUS_SPEED_UP` before the backend starts: 20 makes the temperature fall 20 times as fast.

A defocused star stays a round blur and grows too fast far from focus.

The Spectroscopy filter is sharpest 40 focuser steps below the other filters. A sweep on the real telescope found the sharpest spectra there. The simulator draws no spectra, so the whole picture through that filter is sharpest there, its stars included.

## The operator step

At a real telescope, a person calibrates the guider, measures the focus and gives the app command of the devices. The launcher does this instead. It saves made-up calibrations before the INDI simulators start, gives the app command once the backend answers, and then starts guiding.

PHD2 measures how the mount moves (its *calibration*) before the first guiding. The launcher keeps one for each side of the pier (the side of the mount the telescope is on). The next start uses the one for its side again, while the guide optics, the guide speed and the devices are the same. PHD2 then guides at once. If it cannot settle, it calibrates anew.

## Running it

Choose Simulated in Settings, or start the parts from a shell:

```bash
build/linux/run_backend.sh start   # the launcher, with the saved choice
.venv/bin/python -m simulator.observatory start --kind simulated --root <folder>   # stand-ins only
.venv/bin/python -m simulator.observatory stop --root <folder>
```

A test runs one short evening with the app, KStars, PHD2, Siril and the simulated devices: flats, darks, two targets, the copy into the library, and the stacks and measurements. M 13 gets the tutorial's sample frames and is processed while the second target is imaged. The `integration night` workflow runs it on GitHub once a week, and on a pull request labeled "Extra CI". Here:

```bash
ASTROMETRICS_LONG_LIVE=1 .venv/bin/python -m pytest -s simulator/test/test_integration_night_live.py
```

`simulator/test/test_integration_faults_live.py` runs shorter sessions with the faults above: a set start, drop-outs, a wrong clock and a PHD2 that does not answer. Each takes up to 20 minutes. No workflow runs them; start them by hand in the same way, with a home folder of their own.

`ASTROMETRICS_SIMULATOR_FRAMES` names a folder with a subfolder of raw frames for each target; the camera delivers those for that target.

The INDI programs, `rsync` and an SSH server (`sudo apt install openssh-server`) are required. The Flatpak KStars, PHD2, `xvfb-run` and the `gsc` star catalog are optional. KStars needs `xvfb-run`.

## On Windows

The simulator needs Linux programs, so on Windows it runs in WSL (Windows Subsystem for Linux). `build/windows/setup_simulator.ps1` sets it up once, when the user asks for it in Settings. It makes a Linux system of its own, called Astrometrics. The app itself stays a Windows program.

- **WSL starts only for the simulator.** A small launcher on Windows reads the choice of observatory. For the real one it starts the Windows backend. For the simulator it runs the usual launcher in WSL, from the same folder, so both sides have the same version. The installed app brings a copy of that folder and has the launcher as a program, `launcher.exe`.
- **It stops with the app.** The simulator runs as long as its link to the Windows launcher is open. The link closes when the app ends, also when it is ended by force.
- **It has a library of its own.** The simulator uses the settings and the library of the Linux user, which are empty at first.
- **Its log** is with the other logs of the backend, and in WSL in `~/.local/state/astrometrics/logs/run`.

## Files

| File | Purpose |
| --- | --- |
| `mount_driver.py`, `motor_controller.py` | Run the real mount's driver, and play the motors it turns |
| `mount_pointing.py`, `trouble.py` | Show the pointing error in the cameras' pictures, and choose how the telescope misbehaves |
| `mount_play.py` | The play in the mount's gears |
| `mount_extras.py` | A second driver for the mount, which tells the cameras where it really points |
| `clock_fault.py` | Gives the telescope computer a wrong clock |
| `device_dropout.py` | Lets a device drop out during a night |
| `computer_log.py` | Gives the telescope computer its own journal and health readings |
| `launch.py`, `source_choice.py` | The launcher, and the saved choice of observatory |
| `windows_launch.py`, `run_in_wsl.sh` | The launcher on Windows, and the script it runs in WSL |
| `observatory.py`, `supervisor.py` | Start and stop the stand-ins, so that none keeps running |
| `steps.py` | Runs the fit so that a stop always ends it, and clears what an earlier session left running |
| `settings.py`, `device_settings.py` | The settings of the world and of the simulated devices |
| `recorded_telescope.py` | Values from the real telescope |
| `kstars_launch.py`, `ekos_options.py` | Start KStars with the simulator, and write its profile and options |
| `library_copy.py`, `path_guard.py`, `kept_copy.py` | The temporary library, the check that its paths stay inside it, and the copy kept for the next start |
| `fit/` | Turns recorded nights into simulator settings, and keeps the result for later starts |
| `standin_gsc.sh` | Stands in front of the star catalog, so that the main camera draws faint stars |
| `app_exposures.py` | Tells the app's own exposures from those of Ekos, which are not filed |
| `focus_drift.py` | Cools the focuser and moves the best focus, so that stars widen until the next autofocus |
| `exposure_driver.py`, `goto_scatter.py`, `frame_source.py` | Take exposures, vary the pointing error, and deliver real frames |
| `phd2_launch.py`, `guiding_operator.py`, `simulated_calibration.py` | Start PHD2, bring it to guiding, and record the calibrations |
| `phd2_calibration.py` | Keeps PHD2's calibration for the next start |
| `mock_phd2.py`, `guide_log_replay.py`, `guide_log_sample.txt` | The stand-in for PHD2 and the guide log it plays |
| `night_replay.py`, `replay_driver.py` | Play back part of a real night, for the performance measurements |
| `observatory_guard.py`, `connection_guard.py`, `real_folders.py` | The safety checks |
| `telescope_ssh.py`, `telescope_login.sh` | The SSH server of the simulated telescope computer, and the program that runs its commands |
| `refusing_ssh.sh`, `errors.py` | The `ssh` of a failed simulator, which reaches nothing, and the errors |

## Related pages

- [Settings](../documentation/user_interface/manual/settings.md#observatory-tab)
- [Monitoring, control and planning](../documentation/observatory/planning_control_review.md)
