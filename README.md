<a href="https://astrometrics.readthedocs.io/en/latest/?badge=latest"><img align="right" src="https://readthedocs.org/projects/astrometrics/badge/?version=latest" alt="Documentation Status"></a>

# Astrometrics

**Explore your own night sky data**

Astrometrics is a desktop app and two Python libraries for astrophotography. It keeps your frames, images, stars and spectra in one library, so you can see what you have, measure what is in it and decide what to observe next.

![The Astronomy Manager showing the spectrum of the star Alcor with three hydrogen lines marked](documentation/user_interface/user_guides/assets/astronomy_manager.png)

*The spectrum of Alcor, a star of class A. The three marked dips are hydrogen lines, which are strongest in stars of this class.*

## What you can explore

Data is organized by *target*, one object in the sky, with its frames and the images made from them. Each star has its own record, which gathers its measurements from every night.

| Question | Where to look |
| --- | --- |
| What is in the library? | **Image Viewer:** each target's image, exposure time and frames |
| Which stars and galaxies are in an image? | **Image Viewer:** names drawn on the image |
| Does a star change in brightness? | **Astronomy Manager:** its light curve, and a search for a repeating change |
| What type of star is it? | **Astronomy Manager:** its likely type and spectral lines, from images taken through a grating |
| Where is it in the sky? | **Planetarium:** a sky map of your targets and stars |
| Which target would gain from more time? | **Observation Manager:** suggested targets, with the exposures to take |

Measured values are kept apart from catalog values, and [quality checks](documentation/introduction/judging_quality.md) mark a result that may be weak.

## How the data gets there

1. **Observe.** The app builds a schedule for the night. Ekos, a program on the telescope computer, carries it out, and each new frame is copied to its target.
2. **Combine.** Siril stacks the frames of a target into one cleaner image.
3. **Measure.** Astrometrics names the stars, then measures their brightness and spectra.

## Explore in Python

Scripts and notebooks read the same library as the app. This example lists the stars of class A and plots the spectrum of the clearest one:

```python
from astrometricslib import Astrometrics

astrometrics = Astrometrics()

stars = astrometrics.stars.query(spectral_class="A", has_spectra=True).items
for star in stars:
    print(star.name, star.class_probability)

clearest = max(stars, key=lambda star: star.class_probability or 0)
astrometrics.visualization.plot_spectrum(astrometrics.stars.get(clearest.id))
```

The [notebook tutorials](documentation/notebooks/index.md) work through the sample images of the star cluster M 13.

## Install and start

Ubuntu is the main supported system. Windows 11 works too, except for downloading frames from the telescope computer. Follow the [installation page](documentation/Installation.md), then start the app:

```bash
./astrometrics.sh start
```

## What is in this repository

| Part | What it does |
| --- | --- |
| `astrometricslib` | Python library that processes frames and measures stars |
| `wayfindinglib` | Python library that plans and runs the observatory |
| Desktop app (`ui/`, `backend/`) | Shows the data, processes images, plans the night and controls the telescope |
| Phone app (`android/`) | Follows the night and moves the telescope from an Android phone |

## Learn more

The documentation is at [astrometrics.readthedocs.io](https://astrometrics.readthedocs.io/). It also explains the astronomy behind the measurements, such as [spectra](documentation/basics/spectra.md), and has a [glossary](documentation/Glossary.md). To contribute, read [CONTRIBUTING.md](.github/CONTRIBUTING.md).

## License

Copyright (C) 2022-2026 Michael Coelho. Astrometrics is free software under the [GNU General Public License, version 3 or later](LICENSE). Versions released before 2026-11-28 were under the MIT License.

Bundled and downloaded software and data keep their own terms, listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
