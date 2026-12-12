# Photometry and light curves

Photometry measures the brightness of a star. Repeated through a night, it gives a light curve, a plot of brightness over time. Light curves show pulsating stars, eclipsing stars and planets crossing in front of their stars.

## Brightness measurement

Astronomers give brightness as a magnitude. The scale runs backward: a smaller number means a brighter star, and 5 magnitudes is a factor of 100 in brightness. A magnitude is normally stated for one color band, such as V (green-yellow light).

## Aperture photometry

A small circle, called an aperture, is placed around the star, and the pixel values inside it are added. The total includes the star and the sky glow, so the sky is measured in a ring around the circle and subtracted. The remainder is the light of the star.

## Comparison stars

The raw brightness of a star changes for reasons unrelated to the star, such as thin cloud, haze and the star sinking toward the horizon.

Comparison stars are steady stars in the same frame. A thin cloud dims every star in the frame by about the same amount, so dividing the target's brightness by the comparison stars' brightness cancels the cloud. This method is called differential photometry. The remainder is the true change in the target.

## Light curve types

- **Pulsating stars** swell and shrink, so their brightness rises and falls on a regular schedule.
- **Eclipsing binaries** are two stars that orbit each other. The light dips each time one passes in front of the other.
- **Exoplanet transits** are small, flat-bottomed dips caused by a planet blocking a small fraction of the light of its star.

## Photometry in Astrometrics

Photometry runs on a stack that has been plate solved, so that each star is identified. See [plate solving](plate_solving.md) and [stacking](stacking.md). If the stack has no plate solution, photometry is skipped. The app then:

1. Measures each identified star in every frame the stack used, summing the pixels in a small circle and subtracting the sky.
2. Selects comparison stars from the same field, excluding stars that are saturated, too faint or known to vary.
3. Divides each star by the comparison stars frame by frame.
4. Joins several nights of the same star into one light curve.
5. Optionally searches the light curve for a repeating rise and fall, or a repeating dip. Each result includes the probability that noise alone produced it.

## Luminance filter

On the ASI 533MM Pro mono camera, the Luminance filter passes all visible light. It records faint stars but is not a standard color band like V, so the app's magnitudes are not exact V magnitudes. They suit a light curve, which requires only change over time, but do not match a published catalog value.

## Photometry in the app

In the Astronomy Manager, select a target, then a star. A **P** badge in the star list marks a star with brightness measurements. The Photometry panel plots brightness over time, one point per frame, with brighter values up. When the app finds a period, the Phase-Folded plot is also available. It overlays the cycles. The Stellar Analysis panel on the right shows the number of measurements and the time span, and has a Run period analysis button.

To start photometry, use Analyze Target in the Image Processing view. Its arrow menu can run Photometry alone. The [processing tutorial](../user_interface/user_guides/Image_Processing_and_Analysis_Tutorial.md) gives the steps.

## Related pages

- [Processing tutorial](../user_interface/user_guides/Image_Processing_and_Analysis_Tutorial.md)
- [User manual](../user_interface/user_guides/User_Manual.md)
- [Judging quality](judging_quality.md)
