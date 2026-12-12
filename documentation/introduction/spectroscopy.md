# Spectroscopy with a grating

A photo of a star records position and brightness. A spectrum also records temperature and atmospheric composition. A grating converts the camera into a spectrograph, an instrument that splits light by color.

## Grating operation

The filter wheel holds a Luminance filter and a Star Analyzer 200. The Star Analyzer is a transmission grating: a clear plate with 200 fine parallel lines per millimeter. Light passing through the plate bends by an amount that depends on color. Each star appears as a sharp dot, the zero order, with a short colored streak beside it, the first order. The streak is the spectrum of the star.

The setup has no slit, so every star in the field produces its own spectrum in the same image. Only the broad shape and the strongest lines are resolved.

## Spectrum contents

A spectrum is a graph of brightness against wavelength, the color of the light.

- **Temperature.** A hot star is bright in blue. A cool star is bright in red.
- **Absorption lines.** Cooler gas around a star absorbs light at set colors, which produces narrow dark dips. Each kind of atom has its own pattern. Hydrogen dips are strong in hot stars such as Vega.
- **Emission lines.** Hot, thin gas glows at set colors, which produces narrow bright peaks. Nebulae and some unusual stars show them.

Stars are sorted into types by these patterns. The letters O, B, A, F, G, K and M run from hottest to coolest. The Sun is a G star.

## Wavelength calibration

The camera records positions, not colors. Converting a position along the strip to a wavelength requires the grating-to-sensor distance. The app fits this distance once by aligning the known hydrogen dips of Vega with their true colors. Every spectrum from the same setup then uses that scale. The app also corrects for the color response of the camera and for the air, which dims blue light more than red.

## Processing steps

1. **Find each star.** The app [plate solves](plate_solving.md) the image to locate every star, then finds each zero order and strip.
2. **Extract the spectrum.** The app sums the light across the strip and removes the sky glow.
3. **Calibrate.** The app applies the wavelength scale and the corrections described above.
4. **Suggest a type.** The app compares the spectrum with a library of reference spectra and selects the closest match. It also checks the result against Gaia, a space telescope that measured spectra from above the air. The result is a class letter, plus a number only when one reference clearly wins.

Without a plate solution, the app skips spectroscopy.

## Locations in the app

- **Image Processing:** Analyze Target builds a spectral stack and extracts spectra when the target has frames taken through the grating. The arrow beside the button runs Spectroscopy alone.
- **Astronomy Manager:** the Spectrum panel for a star marked S plots light against wavelength, with feature lines on the dips and peaks. The star summary card shows the spectral type. The Stellar Analysis panel lists emission lines and absorption features. The Quality card states the reliability of each result.
- **Planetarium:** the card for a star lists its spectral type.

## Related pages

- [Processing tutorial](../user_interface/user_guides/Image_Processing_and_Analysis_Tutorial.md)
- [User manual](../user_interface/user_guides/User_Manual.md)
- [Plate solving](plate_solving.md)
