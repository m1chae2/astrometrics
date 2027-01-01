"""Purpose: Say each validation notebook equation with one star's numbers.

Description: For every step of the notebook this gives one or two sentences
with the emission star's numbers, followed by how the equation is checked.
The numbers are worked from the run's files the way the equation says, so a
sentence changes when the run does.
"""

import json
from pathlib import Path

import numpy as np
from astropy import constants

from documentation.notebooks.astrometrics.scripts import validation_reader as reader

_SIGMA_PER_FWHM = 1.0 / 2.3548
_BLUR_A = 46.0  # full width at half maximum, measured at H-alpha
_GAIN, _READ_E, _BIAS_ADU, _FRAMES = 0.783, 3.8, 394.85, 8
_BOX_SIGMAS, _TRAIL_FWHM_PX = 2.5, 3.7
_WINDOW_A, _BAND_END_A = 69.0, 144.0  # half widths at H-beta: 1.5 stored blurs, and 75 A more


class Sentence:
    """A few sentences, shown as text."""

    def __init__(self, text: str) -> None:
        """Keep the text."""
        self.text = text

    def _repr_markdown_(self) -> str:
        """Give the text as the notebook shows it.

        Returns
        -------
        markdown : `str`
            The text.
        """
        return self.text


class Worked:
    """The emission star's numbers for each step."""

    def __init__(self, data: Path) -> None:
        """Read a run's files.

        Parameters
        ----------
        data : `pathlib.Path`
            The folder of the run's notebook data.
        """
        self.stars = reader.table(data, "stars")
        self.checks = reader.table(data, "checks")
        self.lines = reader.lines(data)
        self.run = reader.results(data)
        self.story = reader.arrays(data, "story")
        self.cutouts = reader.arrays(data, "cutouts")
        self.extras = json.loads((data / "extras.json").read_text(encoding="utf-8"))
        self.labels = {str(row["key"]): str(row["label"]) for row in reader.table(data, "equations")}
        saved = {star["id"]: star for star in self.run["stars"]}
        # Each role's first star, as the figures show it; a role can have more.
        self.saved = {}
        for row in self.stars:
            key = f"{row['role']} {row['source_id']}"
            if key in self.run["tested"]:
                self.saved.setdefault(str(row["role"]), saved[self.run["tested"][key]])
        self.emitter = self.stars[self.stars["role"] == "emission"][0]
        self.spectrum = self.saved["emission"]["spectrum"]
        self.wavelength = np.asarray(self.spectrum["wavelength"], float)
        flux = np.asarray(self.spectrum["flux"], float)
        scale = np.nanmean(flux[(self.wavelength > 5450) & (self.wavelength < 5550)])
        self.flux = flux / scale
        self.error = np.asarray(self.spectrum["error"], float) / scale
        self.features = {f["name"].split("(")[-1][:-1]: f for f in self.spectrum["features"]}

    def _say(self, key: str, text: str) -> Sentence:
        """Add how the equation is checked.

        Returns
        -------
        sentence : `Sentence`
            The text with its label in italics.
        """
        return Sentence(f"{text}\n\n*{self.labels[key].rstrip('.')}.*")

    def _at(self, name: str, wavelength: float) -> float:
        """Read one piece of the emission star's story at a wavelength.

        Returns
        -------
        value : `float`
            In ADU.
        """
        return float(np.interp(wavelength, self.story["emission_wavelength"], self.story[f"emission_{name}"]))

    def _check(self, name: str) -> tuple[float, float]:
        """Find one of the generator's checks.

        Returns
        -------
        found, expected : `float`
            What the equation gives and what it was compared with.
        """
        row = self.checks[self.checks["check"] == name][0]
        return float(row["found"]), float(row["expected"])

    def planck(self) -> Sentence:
        """Work Planck's law for the star's temperature.

        Returns
        -------
        sentence : `Sentence`
            The ratio of blue to green light.
        """
        temperature = float(self.emitter["temperature_k"])
        h, c, k = constants.h.value, constants.c.value, constants.k_B.value

        def light(angstrom: float) -> float:
            """Apply Planck's law.

            Returns
            -------
            light : `float`
                Per steradian and meter of wavelength.
            """
            wavelength = angstrom * 1e-10
            return 2 * h * c**2 / wavelength**5 / np.expm1(h * c / (wavelength * k * temperature))

        return self._say(
            "planck",
            f"The emission star has $T$ = {temperature:.0f} K. A surface at that temperature gives off "
            f"{light(4600) / light(5500):.2f} times as much light at 4600 Å as at 5500 Å.",
        )

    def atmosphere(self) -> Sentence:
        """Say how far a real A star is from one temperature.

        Returns
        -------
        sentence : `Sentence`
            The model's ratio beside a published spectrum's.
        """
        found, published = self._check("A star continuum, 4600 A over 5500 A")
        return Sentence(
            f"For the emission star that ratio becomes {found:.2f}. A published spectrum of a real A2 star, "
            f"from A. J. Pickles, 1998, has {published:.2f}."
        )

    def balmer(self) -> Sentence:
        """Work Balmer's formula for the three lines.

        Returns
        -------
        sentence : `Sentence`
            The wavelengths in empty space.
        """
        rydberg = constants.Ryd.value * constants.m_p.value / (constants.m_p.value + constants.m_e.value)
        values = [1e10 / (rydberg * (0.25 - 1 / n**2)) for n in (3, 4, 5)]
        return self._say(
            "balmer",
            "In empty space H-alpha, H-beta and H-gamma come out at "
            f"{values[0]:.2f}, {values[1]:.2f} and {values[2]:.2f} Å.",
        )

    def air(self) -> Sentence:
        """Work the air's shortening of the wavelengths.

        Returns
        -------
        sentence : `Sentence`
            The wavelengths in air beside the laboratory values.
        """
        pairs = [self._check(f"{name} wavelength in air") for name in ("H-alpha", "H-beta", "H-gamma")]
        found = ", ".join(f"{a:.2f}" for a, _ in pairs)
        measured = ", ".join(f"{b:.2f}" for _, b in pairs)
        return self._say("air", f"In air they are {found} Å. Laboratories measure {measured} Å.")

    def equivalent_width(self) -> Sentence:
        """Say the widths put into the emission star.

        Returns
        -------
        sentence : `Sentence`
            The three widths.
        """
        star = self.emitter
        return self._say(
            "equivalent_width",
            f"The emission star gets dark lines of {star['hbeta_ew']:.1f} Å at H-beta and "
            f"{star['hgamma_ew']:.1f} Å at H-gamma. Its H-alpha is bright: $W$ = {star['halpha_ew']:.0f} Å.",
        )

    def line(self) -> Sentence:
        """Work the depth of the bell for two lines.

        Returns
        -------
        sentence : `Sentence`
            The depths of H-beta and H-alpha.
        """
        star = self.emitter
        beta, alpha = (
            float(star[f"{name}_ew"] / (np.pi * star[f"{name}_hwhm"])) for name in ("hbeta", "halpha")
        )
        return self._say(
            "line",
            f"H-beta has $g$ = {star['hbeta_hwhm']:.0f} Å, so $D$ = {beta:.2f}: at its center "
            f"{beta:.0%} of the light is missing. H-alpha has $D$ = {alpha:.2f}: its center is "
            f"{1 - alpha:.1f} times as bright as the light beside it.",
        )

    def grating(self) -> Sentence:
        """Work the grating's angle for H-beta.

        Returns
        -------
        sentence : `Sentence`
            The angle.
        """
        angle = np.degrees(np.arcsin(4861.38 / 50000.0))
        return self._say("grating", f"H-beta leaves the grating at {angle:.2f} degrees.")

    def position(self) -> Sentence:
        """Work where H-beta lands.

        Returns
        -------
        sentence : `Sentence`
            The distance in pixels.
        """
        pixels = 16.49 * np.tan(np.arcsin(4861.38 / 50000.0)) / 3.76e-3
        return self._say("position", f"H-beta lands {pixels:.1f} pixels from the star.")

    def photons(self) -> Sentence:
        """Say how many electrons the star gives.

        Returns
        -------
        sentence : `Sentence`
            The electrons at 5500 angstroms.
        """
        electrons = self._at("ideal_px", 5500) * _GAIN
        passed = np.interp([4861, 5500], self.story["emission_fine"], self.story["emission_sensitivity"])
        return self._say(
            "photons",
            f"Without losses in the air and camera, one 8 s picture would hold {electrons:.0f} electrons in "
            f"the pixel row at 5500 Å. The air and camera pass {passed[0] / passed[1]:.2f} times as large a "
            "share at 4861 Å as at 5500 Å.",
        )

    def blur(self) -> Sentence:
        """Work what the blur does to the bright line.

        Returns
        -------
        sentence : `Sentence`
            The line's width before and after.
        """
        before = 2.0 * float(self.emitter["halpha_hwhm"])
        # The width at half height of a Lorentz line blurred by a bell
        # (J. J. Olivero and R. L. Longbothum, 1977).
        after = float(0.5346 * before + np.sqrt(0.2166 * before**2 + _BLUR_A**2))
        return self._say(
            "blur_keeps_width",
            f"The bright H-alpha line is {before:.0f} Å wide at half its height before the blur and "
            f"{after:.0f} Å after it. Its $W$ stays {self.emitter['halpha_ew']:.0f} Å.",
        )

    def _middle_pixel(self) -> tuple[float, float]:
        """Give the electrons of the trail's middle pixel at 5500 angstroms.

        Returns
        -------
        star, total : `float`
            The star's electrons and all electrons, in one picture.
        """
        row = (self._at("ideal_px", 5500) + self._at("sensitivity_air", 5500)) * _GAIN
        middle = 0.254 * row  # the middle pixel holds about a quarter of a row's light
        return middle, middle + 8.8 * 8 * _GAIN + 0.001 * 8

    def pixel_expectation(self) -> Sentence:
        """Work the electrons one pixel expects.

        Returns
        -------
        sentence : `Sentence`
            The middle pixel at 5500 angstroms.
        """
        star, total = self._middle_pixel()
        return self._say(
            "pixel_expectation",
            f"The middle pixel of the trail at 5500 Å expects {total:.0f} electrons: {star:.0f} from the "
            f"star and {total - star:.0f} from the sky.",
        )

    def pixel_mean(self) -> Sentence:
        """Turn the pixel's electrons into counts.

        Returns
        -------
        sentence : `Sentence`
            The mean value.
        """
        _, total = self._middle_pixel()
        return self._say(
            "pixel_mean",
            f"With $g$ = {_GAIN} electrons per count and $C_0$ = {_BIAS_ADU:.0f} counts, its value is "
            f"{total / _GAIN + _BIAS_ADU:.0f} ADU on average.",
        )

    def _pixel_scatter(self) -> float:
        """Give the scatter of the middle pixel in one picture.

        Returns
        -------
        scatter : `float`
            In ADU.
        """
        star, total = self._middle_pixel()
        return float(np.sqrt(total + _READ_E**2 + (0.012 * star) ** 2) / _GAIN)

    def pixel_variance(self) -> Sentence:
        """Work the pixel's scatter.

        Returns
        -------
        sentence : `Sentence`
            The scatter of one picture.
        """
        return self._say(
            "pixel_variance",
            f"Here $\\sigma_R$ = {_READ_E} electrons and $\\sigma_s$ is 1.2 % of the star's electrons. The "
            f"pixel scatters by {self._pixel_scatter():.0f} ADU from one picture to the next.",
        )

    def stacking(self) -> Sentence:
        """Work what averaging leaves.

        Returns
        -------
        sentence : `Sentence`
            The scatter after eight pictures.
        """
        left = self._pixel_scatter() / np.sqrt(_FRAMES)
        text = f"After {_FRAMES} pictures are averaged, {left:.0f} ADU of scatter are left."
        return self._say("stacking", text)

    def _box(self) -> dict:
        """Lay the pipeline's box across the trail at H-beta.

        Returns
        -------
        box : `dict`
            The pixel values with their sky, the shares, the box's total, the
            sky per pixel and the box's half width.
        """
        column = int(np.argmin(np.abs(self.cutouts["wavelength"] - 4861)))
        values = self.cutouts[str(self.emitter["source_id"])][:, column] + self.extras["stack_sky"]
        half = _BOX_SIGMAS * _TRAIL_FWHM_PX * _SIGMA_PER_FWHM
        offsets = np.arange(values.size) - values.size // 2
        share = np.clip(np.minimum(offsets + 0.5, half) - np.maximum(offsets - 0.5, -half), 0, 1)
        side = (np.abs(offsets) > half + 1) & (np.abs(offsets) <= half + 6)
        total = float(np.sum(share * values))
        sky = float(np.median(values[side]))
        return {"values": values, "share": share, "total": total, "sky": sky, "half": half}

    def box_sum(self) -> Sentence:
        """Work the box sum at H-beta.

        Returns
        -------
        sentence : `Sentence`
            The box and its total.
        """
        box = self._box()
        return self._say(
            "box_sum",
            f"At H-beta the box reaches {box['half']:.1f} pixels to each side and holds $U$ = "
            f"{box['total']:.0f} ADU.",
        )

    def sky(self) -> Sentence:
        """Work the sky step at H-beta.

        Returns
        -------
        sentence : `Sentence`
            The sky and what is left.
        """
        box = self._box()
        left = box["total"] - box["sky"] * float(np.sum(box["share"]))
        return self._say(
            "sky",
            f"The sky beside the box is $b$ = {box['sky']:.0f} ADU per pixel, which leaves $S$ = "
            f"{left:.0f} ADU of starlight.",
        )

    def box_variance(self) -> Sentence:
        """Work the error of the sum at H-beta.

        Returns
        -------
        sentence : `Sentence`
            The relative error beside the pipeline's.
        """
        box = self._box()
        left = box["total"] - box["sky"] * float(np.sum(box["share"]))
        variance = (np.clip(box["values"], 0, None) / _GAIN + (_READ_E / _GAIN) ** 2) / _FRAMES
        scatter = float(np.sqrt(np.sum(box["share"] ** 2 * variance)))
        nearest = int(np.nanargmin(np.abs(self.wavelength - 4861)))
        return self._say(
            "box_variance",
            f"Photons and reading give $S$ an error of {scatter:.0f} ADU, {scatter / left:.1%}. The "
            f"pipeline states {self.error[nearest] / self.flux[nearest]:.1%} at that place.",
        )

    def wavelength_of_pixel(self) -> Sentence:
        """Turn H-beta's pixel back into a wavelength.

        Returns
        -------
        sentence : `Sentence`
            The wavelength.
        """
        pixels = float(16.49 * np.tan(np.arcsin(4861.38 / 50000.0)) / 3.76e-3)
        value = 50000.0 * np.sin(np.arctan(pixels * 3.76e-3 / 16.49))
        return self._say("wavelength", f"A dip {pixels:.1f} pixels from the star lies at {value:.0f} Å.")

    def response(self) -> Sentence:
        """Divide the camera's response out at H-beta.

        Returns
        -------
        sentence : `Sentence`
            The corrected ratio beside the pipeline's.
        """
        seen = self._at("recorded", 4861) / self._at("recorded", 5500)
        ratio = self.extras["response_ratio"]
        given = float(np.interp(4861, self.wavelength, self.flux))
        return self._say(
            "response",
            f"The picture holds {seen:.2f} times as much at 4861 Å as at 5500 Å, and the camera and grating "
            f"pass {ratio:.2f} times as large a share there. Dividing gives {seen / ratio:.2f}; the "
            f"pipeline's spectrum has {given:.2f}.",
        )

    def _width(self, center: float) -> dict:
        """Apply the parabola and the sum around one center.

        Returns
        -------
        parts : `dict`
            The width, and the pieces its error needs.
        """
        x = self.wavelength - center
        window = np.abs(x) <= _WINDOW_A
        bands = (np.abs(x) > _WINDOW_A) & (np.abs(x) <= _BAND_END_A) & np.isfinite(self.flux)
        fit = np.polyfit(x[bands], self.flux[bands], 2)
        continuum = np.polyval(fit, x[window])
        spacing = np.gradient(self.wavelength[window])
        width = float(np.sum(spacing * (1 - self.flux[window] / continuum)))
        parts = {"x": x, "window": window, "bands": bands, "fit": fit}
        return {**parts, "continuum": continuum, "spacing": spacing, "width": width}

    def continuum(self) -> Sentence:
        """Say the parabola's value at H-beta.

        Returns
        -------
        sentence : `Sentence`
            The dip's center and the continuum there.
        """
        center = self.features["H-beta"]["measured_wavelength"]
        value = float(np.polyval(self._width(center)["fit"], 0))
        dip = float(np.interp(center, self.wavelength, self.flux))
        return self._say(
            "continuum",
            f"The dip found near H-beta lies at {center:.0f} Å. There the parabola gives {value:.2f}, "
            f"and the spectrum itself has {dip:.2f}.",
        )

    def measured_width(self) -> Sentence:
        """Work the width of H-beta as the pipeline does.

        Returns
        -------
        sentence : `Sentence`
            The width, with the effect of the center.
        """
        beta = self.features["H-beta"]
        at_dip = self._width(beta["measured_wavelength"])["width"]
        at_rest = self._width(4861.0)["width"]
        return self._say(
            "measured_width",
            f"For H-beta $\\hat W$ = {at_dip:.1f} Å. The pipeline's table has "
            f"{beta['equivalent_width']:.1f} Å, and {self.emitter['hbeta_ew']:.1f} Å were put in. "
            f"Centered on 4861 Å instead, the same sum gives {at_rest:.1f} Å.",
        )

    def width_error(self) -> Sentence:
        """Work the error of that width.

        Returns
        -------
        sentence : `Sentence`
            The parts from the window and the bands.
        """
        beta = self.features["H-beta"]
        parts = self._width(beta["measured_wavelength"])
        x, window, bands = parts["x"], parts["window"], parts["bands"]
        design = np.vander(x[bands], 3)
        weights = parts["spacing"] * self.flux[window] / parts["continuum"] ** 2
        band_weights = design @ np.linalg.pinv(design.T @ design) @ (np.vander(x[window], 3).T @ weights)
        from_window = float(np.sum((parts["spacing"] / parts["continuum"] * self.error[window]) ** 2))
        from_bands = float(np.sum((band_weights * self.error[bands]) ** 2))
        return self._say(
            "width_error",
            f"For H-beta the window gives {np.sqrt(from_window):.1f} Å and the bands "
            f"{np.sqrt(from_bands):.1f} Å, together {np.sqrt(from_window + from_bands):.1f} Å. The pipeline "
            f"also counts noise that neighbors share and states {beta['equivalent_width_err']:.1f} Å.",
        )

    def line_test(self) -> Sentence:
        """Work the score of the H-beta dip.

        Returns
        -------
        sentence : `Sentence`
            The score, its parts and the verdict.
        """
        e = self.extras
        beta = self.features["H-beta"]
        return self._say(
            "line_test",
            f"For H-beta $D$ = {e['depth']:.3f}, $m_c$ = {e['nearby_depth']:.3f}, $\\sigma_r$ = "
            f"{e['ripple']:.3f} and $\\sigma_D$ = {e['depth_noise']:.3f}, so $z$ = {e['score']:.1f}. That is "
            f"above {e['score_limit']:.2f}: the line is {beta['verdict'].replace('_', ' ')}. The score is "
            "rebuilt here from the stored spectrum; the run keeps only the chance that noise made the dip, "
            f"{beta['p_value']:.6f}.",
        )

    def class_probability(self) -> Sentence:
        """Say the classes found.

        Returns
        -------
        sentence : `Sentence`
            The emission star's class and one with a probability.
        """
        own = self.spectrum["classification"]
        other = self.saved["a_star"]["spectrum"]["classification"]
        first, last = own["spectral_type_range"]
        return self._say(
            "class_probability",
            f"The emission star is given the type {own['spectral_type']}, somewhere from {first} to {last}, "
            "without a probability, because its bright line spoils the comparison. The star with the model "
            f"atmosphere is given {other['spectral_type']} with a probability of "
            f"{other['class_probability']:.2f}.",
        )

    def pull(self) -> Sentence:
        """Work the pull of the H-beta width.

        Returns
        -------
        sentence : `Sentence`
            The pull.
        """
        beta = self.features["H-beta"]
        row = self.lines[
            (self.lines["source_id"] == self.emitter["source_id"]) & (self.lines["line"] == "H-beta")
        ]
        perfect = float(row[0]["exact_w"])
        value = (beta["equivalent_width"] - perfect) / beta["equivalent_width_err"]
        return self._say(
            "pull",
            f"For the H-beta width of the emission star, ({beta['equivalent_width']:.1f} − {perfect:.1f}) / "
            f"{beta['equivalent_width_err']:.1f} = {value:+.1f}.",
        )
