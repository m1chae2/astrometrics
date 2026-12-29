# Astrometrics for Android

Follow your night of imaging from your phone, and move your telescope with it. The app needs Android 17 and works on your own network.

## Connect

| To | Do this |
|---|---|
| The Astrometrics desktop app | On the computer, open **Settings, Phone**. In the app, tap **Desktop** and scan the code. |
| A telescope with an INDI server | Tap **INDI server** and enter its name, host name and port. |

After that, one tap connects. The desktop you used last connects by itself when you open the app, unless you chose **Disconnect**.

If the app says **Key refused**, or no longer finds the desktop, scan the code again.

> **Use it only on a network you trust.** The connection to the desktop is not encrypted.

## Tonight

Shown with the desktop app. It has the target, the camera, the guiding and tonight's plan.

| Button | What it does |
|---|---|
| Start | Begins the plan, or goes on with it |
| Pause | Pauses after the picture being taken |
| Next target | Ends the current target for good and moves on |
| Stop | Stops now. You can park the telescope as well. |

- **Another order:** before you start, drag a target by its handle. The app asks before it moves it.
- **Darks:** cover the telescope when the app says so, then tap **Resume**.
- **By day:** the app asks before it starts, and asks for a solar filter when the telescope would come near the Sun.
- **Last image:** tap it to zoom in.

What the colors mean:

| Color | Meaning |
|---|---|
| Cyan | What the telescope is doing now |
| Red | Something that would spoil pictures, such as "After dawn", or a target that cuts another one off |
| Yellow | Paused, or something to look at, such as "Sets at 9:20 PM" |
| Gray | Finished, or no longer current |

**SINCE FOCUS** is how far the temperature has changed since the last focus. It turns yellow when it is time to focus again.

A dash means that a value is not known.

## Control

- **Arrows:** the telescope moves while you hold one, and stops when you let go.
- **STOP:** ends every move, and an alignment too.
- **Slew speed:** how fast the arrows move the telescope.
- **Start Alignment:** aligns on the target chosen on the computer.

While the plan runs, only **Park** and **STOP** work here. Both end the session.

With a telescope connected directly, the app asks for a solar filter before the first move if the telescope could come near the Sun.

> **Stay near the telescope's power switch.** A phone that loses its connection cannot send a stop.

## Processing

Choose a target with **Change**, then tap **Analyze** or **Stack**. The work runs on the computer. Tap the finished picture to zoom in. There, **Astrometry** marks the objects and stars found in it.

## Notifications

While the app is closed, a silent notification shows how the night goes, also on the lock screen.

The phone buzzes only when guiding is lost, or when it has not reached the desktop for two minutes during a session. The session may still be running then.

You can change this in Android's notification settings for the app.

## Look

The three dots at the top switch between two styles: one like the desktop app, and one in the colors of your wallpaper.

On a large screen the app is arranged like the desktop app.

## Build it yourself

[Android Studio](https://developer.android.com/studio) brings what you need: a Java kit and the Android SDK. Set `JAVA_HOME` and `ANDROID_HOME` to their folders. Connect the phone by cable with USB debugging on, then run this in the `android` folder:

```bash
./gradlew :app:installRelease
```

To run the tests and the lint:

```bash
./gradlew :indi:test :desktop:test :app:testDebugUnitTest :app:lintDebug
```

| Folder | What it holds |
|---|---|
| `app` | The screens and the notification |
| `desktop` | The connection to the desktop app |
| `indi` | The direct connection to a telescope |
| `tools` | A script that starts the emulator |

The computer writes `DesktopTypes.kt`, which describes the desktop app's answers. After a change in the backend, run `build/codegen/generate-types.sh` instead of editing it.
