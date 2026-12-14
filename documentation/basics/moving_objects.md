# Moving objects

Asteroids move against the fixed stars, and this motion is how the software finds them. This page explains asteroids, their motion between frames, known asteroids and features that look like asteroids.

## Asteroids

An asteroid is a small rocky body that orbits the Sun. Most lie in a belt between Mars and Jupiter. An asteroid is too small to show a disk in a small telescope, so it looks like a faint star.

Learn more: [*Astronomy 2e*, 13.1 Asteroids](https://openstax.org/books/astronomy-2e/pages/13-1-asteroids).

## Motion between frames

Stars are so far away that they hold fixed positions relative to each other. An asteroid is much closer and moves against this background. Over a few hours it shifts by a measurable distance.

To find an asteroid, the software compares frames of the same field taken over time. It looks for a point source that:

- Appears in each frame at a new position.
- Moves in a straight line at a steady speed.

A point source that never moves is a star or a hot pixel. One that jumps back and forth is noise.

## Known asteroids

The software checks each mover against the SkyBoT service, an online list of known asteroids and their positions. A mover that matches a listed position is a known asteroid. A mover that matches nothing is not identified.

## Similar features

These also appear in frames and are not asteroids:

- Satellites cross the field fast and leave a streak.
- Aircraft and meteors leave streaks and usually appear in only one frame.
- Comets move like asteroids but are surrounded by a faint cloud of gas and dust.
- Cosmic rays make a single bright point in one frame only.

Because these can look like an asteroid, each result needs a manual check.

## Summary

- An asteroid looks like a faint star but moves against the background stars.
- The software looks for a point source that moves in a straight line at a steady speed.
- A mover is a known asteroid if it matches a listed position and is otherwise not identified.
- Satellites, aircraft, comets and cosmic rays can look like asteroids, so each result needs a manual check.

## Sections

- [Asteroid detection](../pipelines/asteroid_detection.md)
- [Images and calibration](images_and_calibration.md)
- [Glossary](../Glossary.md)
