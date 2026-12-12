# Plate solving and star catalogs

Plate solving determines where the telescope was pointing from a picture of the sky.

## What plate solving is

Every patch of sky has its own pattern of stars. Plate solving matches the stars in an image against a star catalog, a list of stars with known positions. A match gives:

- The sky position the image points to.
- The image scale (the amount of sky each pixel covers) and the rotation of the picture.

Position is given as right ascension (RA) and declination (Dec), which correspond to longitude and latitude on the sky.

## Uses

- **Centering a target.** A mount rarely lands exactly on the target. A solved short test image gives the offset, which is then used to correct the pointing.
- **Naming the stars.** Each star in a stack can be tied to a catalog entry.
- **Measuring brightness.** [Photometry](photometry.md) needs a plate solution to identify each star.

## Star catalogs

**Gaia** is a space telescope that mapped a vast number of stars. Astrometrics uses the Gaia catalog as its sky map, with precise positions and brightness values to compare with the image.

**SIMBAD** is an online database of the names of stars and other objects. A bright star may have a common name, such as Vega. A dim one may have only a long catalog number.

## Plate solving in Astrometrics

Astrometrics solves an image with the plate solver built into Siril, the program it also uses for stacking. The solver uses a Gaia catalog stored on the computer. It works best when the approximate image position is known, as with images taken at the telescope.

If an image has no starting position, Astrometrics can send it to the online astrometry.net service. This requires an API key, entered in Settings.

The app compares the solution with the Gaia stars to show how well the fit worked.

### Star naming in a stack

The star list is made for a stack, not for single frames. Astrometrics finds the stars in the stack, matches each to a Gaia star, and requests the most common name from SIMBAD. Offline, it uses the Gaia name.

Some detected stars have no catalog match, and some catalog stars are not found in the image. The app marks both cases and the matched stars so that they can be distinguished.

## Plate solving in the app

- **Image Processing view.** The Astrometry button shows or hides star names over the image. A circle marks a named star, a dashed circle marks a detected star with no catalog match, and a cross marks a catalog star the finder missed. Clicking a star opens its profile. If the stack is not solved, the app solves it first.
- **Analyze Target.** Runs astrometry, photometry and spectroscopy. Its menu can run Astrometry alone.
- **Observatory Manager.** In Telescope Control, Start Alignment centers the selected target by plate solving.
- **Planetarium.** If the Gaia catalog is missing or incomplete, the app shows a prompt with a command to install it.

## Related pages

- [Stacking](stacking.md)
- [Photometry](photometry.md)
- [User manual](../user_interface/user_guides/User_Manual.md)
