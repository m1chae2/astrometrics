# Spectra

Spreading the light of a star into its colors shows what the star contains and how hot it is. This page explains the spectrum, the grating, absorption and emission lines, star classes, what the type of a star means in the software, dust reddening and shifts in wavelength.

## Spectrum

A spectrum shows how much light a star gives at each wavelength. Wavelength is the property of light that sets its color: blue light has a short wavelength and red light has a long one. Sunlight spread into a rainbow by a prism is a spectrum.

Learn more: [*Astronomy 2e*, 5.3 Spectroscopy in Astronomy](https://openstax.org/books/astronomy-2e/pages/5-3-spectroscopy-in-astronomy).

## Grating

A grating is a clear plate with many fine parallel lines. It bends light by an angle that depends on the color. The Star Analyzer 200 grating has 200 lines per millimeter. It is mounted in the filter wheel, in front of the camera.

With a grating, each star in the image makes two parts:

- The zero order, a point image of the star that is not bent.
- The first order, a short rainbow-colored spectrum trail beside it. This trail is the spectrum. Blue light lies nearer the point image and red light lies farther away.

Because no narrow slit is used, every star in the field makes its own spectrum at the same time. The spectrum trails are short and blurred, so this method shows the overall shape and the strongest lines, not fine detail. Fine detail needs a spectrograph with a narrow slit, which spreads the light of one star much farther.

Learn more: [*University Physics Volume 3*, 4.4 Diffraction Gratings](https://openstax.org/books/university-physics-volume-3/pages/4-4-diffraction-gratings).

## Absorption lines

The outer layers of a star contain cooler gas. Atoms in that gas absorb light at exact wavelengths. This leaves narrow dark dips in the spectrum, called absorption lines. Each kind of atom produces its own set of lines, so the lines show what the star contains.

Hot, thin gas does the opposite. It gives off light at the same exact wavelengths, which makes narrow bright peaks called emission lines. Glowing gas clouds, called nebulae, and some stars show emission lines. The software tests for both kinds of line. A glowing gas cloud, called a nebula, can also add its own emission lines to the light of a star that lies in front of or behind it. The software refuses an emission line as nebula light when the sky beside the spectrum shows the same line.

A line is described by its depth, how far the dip falls below the smooth spectrum, which is called the continuum. Its equivalent width is the width of a dark band, in Å, that would remove the same light. Unlike the depth, the equivalent width does not depend on the blur of the instrument. A line also gets a significance, which is the depth divided by its error bar, and a chance of noise, which is how often noise alone would give a dip this strong.

Learn more: [*Astronomy 2e*, 5.5 Formation of Spectral Lines](https://openstax.org/books/astronomy-2e/pages/5-5-formation-of-spectral-lines) and [*University Physics Volume 3*, 8.5 Atomic Spectra and X-rays](https://openstax.org/books/university-physics-volume-3/pages/8-5-atomic-spectra-and-x-rays).

## Star classes

The strength of the lines depends mainly on the temperature of the star. In the coolest stars, atoms can also join into molecules. Titanium oxide, for example, darkens broad bands of red light in M stars. In hotter stars this molecule breaks apart. Stars are sorted into classes by this pattern. The classes are O, B, A, F, G, K and M, from the hottest, which are blue, to the coolest, which are red. The Sun is class G.

Each class has a subclass from 0 to 9, such as G2. The software compares the measured spectrum with reference spectra of each class. It reports the closest match, the class letter only, because a low-resolution spectrum cannot tell neighboring subclasses apart. The type comes from the star's own spectrum and uses no catalog value. It can differ from the type that a catalog lists. The software compares the two and notes a large difference, but it does not change its own result.

The type is not exact, so the software also gives a likely range and a class probability. The likely range is the span of types, from earliest to latest, that probably holds the true type. A narrow range means the spectrum fits one type well; a wide range means several types fit almost as well. The class probability is the chance that the class letter is right. Both were checked against stars whose type a catalog lists. The range held the catalog type about as often as it claims, and stars given a higher class probability had the right letter more often.

Learn more: [*Astronomy 2e*, 17.3 The Spectra of Stars (and Brown Dwarfs)](https://openstax.org/books/astronomy-2e/pages/17-3-the-spectra-of-stars-and-brown-dwarfs).

## Dust reddening

Dust between a star and the telescope absorbs blue light more than red light, so the star looks redder than it is. This reddening makes a hot star look cooler. It is measured as the extra B−V color, called the color excess. The software finds a star's type from its spectrum as observed and does not remove the dust yet, so a star behind a lot of dust gets a cooler type than it has. A catalog value of the reddening is used only to check the results across many stars. The software does not report a reddening of its own, because the values it measured did not agree with the catalog values.

Learn more: [*Astronomy 2e*, 20.3 Cosmic Dust](https://openstax.org/books/astronomy-2e/pages/20-3-cosmic-dust).

## Redshift and velocity

A source that moves away from us shows all its lines at longer wavelengths. This is the redshift, the change in wavelength divided by the wavelength it would have at rest. The software does not measure the speeds of stars. A star moving at 30 km/s shifts the H-alpha line by only 0.65 Å, much less than the blur of a spectrum, which is tens of Å.

Learn more: [*Astronomy 2e*, 5.6 The Doppler Effect](https://openstax.org/books/astronomy-2e/pages/5-6-the-doppler-effect) and [*University Physics Volume 3*, 5.7 Doppler Effect for Light](https://openstax.org/books/university-physics-volume-3/pages/5-7-doppler-effect-for-light).

## Summary

- A spectrum shows how much light a star gives at each wavelength.
- A grating makes a spectrum for every star in the field at the same time.
- Absorption and emission lines show which atoms are in a star or a glowing gas cloud.
- The line pattern sorts stars into classes from O to M, and the software reports the closest match with a likely range and a class probability.
- Dust makes a star look redder, and the software does not measure stellar speeds.

## Sections

- [Spectroscopy](../pipelines/spectroscopy.md)
- [Brightness and variable stars](brightness.md)
- [Glossary](../Glossary.md)
