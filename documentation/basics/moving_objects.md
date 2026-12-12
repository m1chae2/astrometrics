# Moving objects

## Asteroids

An asteroid is a small rocky body that orbits the Sun. Most lie in a belt between Mars and Jupiter. An asteroid is too small to show a disk in a small telescope, so it looks like a faint star.

## Motion between frames

Stars are so far away that they hold fixed positions relative to each other. An asteroid is much closer and moves against this background. Over a few hours it shifts by a measurable distance.

To find an asteroid, the software compares frames of the same field taken over time. It looks for a dot that:

- Appears in each frame at a new position.
- Moves along a straight line.
- Moves at a steady speed and in one direction.

A dot that never moves is a star or a hot pixel. A dot that jumps back and forth is noise.

## Known asteroids

The software checks each mover against lists of known asteroids. A mover that matches a listed position is a known asteroid. A mover that matches nothing is not identified and needs a manual check.

## Similar objects

Other things also change position or leave marks in frames:

- Satellites cross the field fast, so they leave a streak instead of a dot. They are not asteroids.
- Aircraft and meteors also leave streaks, and usually appear in only one frame.
- Comets move like asteroids but show a fuzzy glow around the dot.
- Cosmic rays and hot pixels make single bright points that appear in one frame only.

Because many of these can look like an asteroid, each result needs a manual check.

## Related pages

- [Asteroid detection pipeline](../pipelines/asteroid_detection.md)
- [Images and calibration](images_and_calibration.md)
- [Glossary](../Glossary.md)
