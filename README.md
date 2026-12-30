<a href="https://astrometrics.readthedocs.io/en/latest/?badge=latest"><img align="right" src="https://readthedocs.org/projects/astrometrics/badge/?version=latest" alt="Documentation Status"></a>

# Astrometrics

**Making amateur astronomy and citizen science more accessible**

Astrometrics plans a night, controls the telescope and turns the frames into results: clean images, named stars, how their brightness changes, and their spectra.

![The Image Viewer showing a stacked image of M 31, the Andromeda Galaxy](documentation/user_interface/user_guides/assets/image_viewer.png)

## Install and start

Ubuntu is the main supported system. Windows 11 works too, except for downloading frames from the telescope computer. Follow the [installation page](documentation/Installation.md), then start the app:

```bash
./astrometrics.sh start
```

## What is in it

| Part | What it does |
| --- | --- |
| Desktop app (`ui/`, `backend/`) | Shows and processes images, plans the night and controls the telescope |
| Phone app (`android/`) | Follows the night and moves the telescope from an Android phone |
| `astrometricslib` | Python library that processes frames and measures stars |
| `wayfindinglib` | Python library that plans and runs the observatory |

## Learn more

Read the documentation at [astrometrics.readthedocs.io](https://astrometrics.readthedocs.io/). To contribute, read [CONTRIBUTING.md](.github/CONTRIBUTING.md).

## License

Copyright (C) 2022-2026 Michael Coelho. Astrometrics is free software under the [GNU General Public License, version 3 or later](LICENSE). Versions released before 2026-11-28 were under the MIT License.

Bundled and downloaded software and data keep their own terms, listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
