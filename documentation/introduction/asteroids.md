# Finding asteroids

Asteroids are small rocky bodies that orbit the Sun. Astrometrics can search frames for them. The feature is experimental.

## Detection principle

Stars are far enough away to remain fixed relative to each other. An asteroid is much closer and follows its own orbit, so it drifts across the starry background. In frames in time order, a star stays in place. An asteroid appears as a faint dot that moves a small amount in each frame, usually in a nearly straight line at a steady speed. Comets move similarly.

Noise, hot pixels (sensor pixels that always read high) and faint stars can mimic a mover. The search must distinguish them.

## Prediction of known asteroids

The orbits of a large number of asteroids are known. An orbit yields the sky position of the asteroid at any time. A table of such positions is an ephemeris.

The Minor Planet Center (MPC) is the international organization that collects asteroid position reports. SkyBoT is an online service that returns the known asteroids and comets near a given sky position at a given time.

A dot at a predicted position can be named. A mover with no known body at its position may be a new discovery, but is more likely another source and requires review.

## Search procedure

The search uses single frames, because a stack smears a moving object. It also requires a stacked image of the same field with a sky map (see [plate solving](plate_solving.md)).

1. The app determines where each frame points. The reported mount position is often slightly off, so the app aligns each frame to the stars in the stack.
2. The app finds every star-like dot in each frame.
3. The app links dots from frame to frame into chains within a single night. Each chain is one possible moving object.
4. The app drops chains that do not move. A dot fixed on the sensor is a hot pixel. A dot fixed on the sky is a star.
5. The app keeps chains that move in a straight line at a steady, plausible speed for at least three frames.
6. The app queries SkyBoT for the known bodies near each mover at its first and last detection. A body matches only if it is close at both times.

A matching mover is labeled with the known body. A mover with no match remains in the list as unidentified.

## Locations in the app

The Image Processing view does not show asteroid results. The search is not part of the normal analysis run and must be started by a script. Scripts can be written and run in the Command Console (see the [user manual](../user_interface/user_guides/User_Manual.md)).

The rate of false movers has not been measured. Every result requires verification.

Unfinished parts:

- A real asteroid seen on two nights appears as two candidates.
- The app can write position reports in MPC formats but does not send them.

## Related pages

- [Plate solving](plate_solving.md)
- [Image processing tutorial](../user_interface/user_guides/Image_Processing_and_Analysis_Tutorial.md)
- [User manual](../user_interface/user_guides/User_Manual.md)
