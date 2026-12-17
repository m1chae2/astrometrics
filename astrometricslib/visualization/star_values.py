"""Purpose: Read the values the charts draw from a star's records.

Description: The charts draw a star's pixel position, its type label, its
light curve and its spectrum. All of these come from the star's own records:

* the pixel position and circle size come from the ``detections`` table of
  the stack the image shows (`StarPixels`), by star id;
* the type label is the type our own best spectrum gives
  (``star.spectrum.classification.spectral_type``);
* the light curve is ``star.light_curve`` and the spectrum is
  ``star.spectrum.data``;
* the extraction box and the dispersion angle are in
  ``star.spectrum.extraction``.

The functions here only read; none of them measures anything.
"""

from datetime import datetime
from typing import Any

import astropy.units as u
import numpy as np

__all__ = [
    "StarPixels",
    "dispersion_values",
    "light_curve_values",
    "spectral_type_label",
    "spectrum_values",
]


class StarPixels:
    """The pixel centers and circle sizes of stars on one stack's image.

    A star's center is read from the ``detections`` table of the stack (the
    star finder's result, counted from 0 as Astropy counts). Dragging a star
    in the interactive view moves its center here and writes the new center
    through to the same table, so the stack's detections stay the one place
    a position lives.

    Parameters
    ----------
    detections : `astropy.table.QTable` or `None`
        The stack's detections table (``star_id``, ``xcentroid``,
        ``ycentroid``, ...), or `None` for no detections.
    radii : `dict` [`str`, `float`], optional
        The circle radius in pixels of each star, by star id.
    """

    def __init__(self, detections: Any | None, radii: dict[str, float | None] | None = None) -> None:
        self._detections = detections
        self._radii = {star_id: radius for star_id, radius in (radii or {}).items() if radius}
        self._centers: dict[str, list[float]] = {}
        if detections is not None and len(detections) > 0:
            columns = np.asarray(detections["xcentroid"].to_value(u.pix), dtype=float)
            rows = np.asarray(detections["ycentroid"].to_value(u.pix), dtype=float)
            for star_id, column, row in zip(detections["star_id"], columns, rows, strict=True):
                if np.isfinite(column) and np.isfinite(row):
                    self._centers[str(star_id)] = [float(column), float(row)]

    @classmethod
    def from_stack(
        cls, stack: Any | None, storage: Any | None = None, star_ids: list[str] | None = None
    ) -> StarPixels:
        """Read the pixels of the stars detected on a stack.

        Parameters
        ----------
        stack : `StackConfigurationResult` or `None`
            The stack whose image is drawn.
        storage : `AbstractCatalogAccess`, optional
            The catalog storage, to read each star's circle radius from. Left
            out, every circle has the default size.
        star_ids : `list` [`str`], optional
            The stars to read a radius for.

        Returns
        -------
        pixels : `StarPixels`
            The centers (and radii) of the stars on the stack.
        """
        detections = None if stack is None else stack.detections
        radii = storage.read_star_radii(list(star_ids)) if storage is not None and star_ids else None
        return cls(detections, radii)

    def center(self, star_id: str) -> tuple[float, float] | None:
        """Give a star's pixel center.

        Parameters
        ----------
        star_id : `str`
            The star's id.

        Returns
        -------
        center : `tuple` [`float`, `float`] or `None`
            Column and row counted from 0, or `None` when the stack has no
            detection of the star.
        """
        found = self._centers.get(star_id)
        return None if found is None else (found[0], found[1])

    def radius(self, star_id: str, default_radius: float) -> float:
        """Give the radius of a star's circle.

        Parameters
        ----------
        star_id : `str`
            The star's id.
        default_radius : `float`
            The radius to use when the star has no measured size.

        Returns
        -------
        radius : `float`
            The star's radius in pixels when it has one, else the default.
        """
        return float(self._radii.get(star_id) or default_radius)

    def move(self, star_id: str, column: float, row: float) -> None:
        """Move a star's center, and write it to the stack's detections.

        Parameters
        ----------
        star_id : `str`
            The star's id.
        column, row : `float`
            The new center, counted from 0.
        """
        self._centers[star_id] = [float(column), float(row)]
        table = self._detections
        if table is None:
            return
        matches = np.flatnonzero(np.asarray(table["star_id"]) == star_id)
        if matches.size:
            table["xcentroid"][matches[0]] = column * u.pix
            table["ycentroid"][matches[0]] = row * u.pix


def spectral_type_label(star: Any) -> str:
    """Give the spectral type to print beside a star's name.

    Parameters
    ----------
    star : `StellarObject`
        The star.

    Returns
    -------
    label : `str`
        The type our own best spectrum gives, or an empty string when the
        star has no classified spectrum. The catalog's type is not used.
    """
    spectrum = star.spectrum
    return "" if spectrum is None else spectrum.classification.spectral_type or ""


def spectrum_values(star: Any) -> dict[str, Any]:
    """Give a star's best spectrum as plain lists to draw.

    Parameters
    ----------
    star : `StellarObject`
        The star.

    Returns
    -------
    values : `dict`
        ``"wavelengths_angstrom"`` and ``"intensities"`` (the star's
        calibrated flux), and ``"response_corrected_intensities"`` (the same
        flux: the stored spectrum is already corrected for the camera's
        response). Empty when the star has no spectrum.
    """
    spectrum = star.spectrum
    if spectrum is None:
        return {}
    wavelengths = np.asarray(spectrum.data.spectral_axis.to_value(u.AA), dtype=float)
    flux = np.asarray(spectrum.data.flux.value, dtype=float)
    if wavelengths.size == 0:
        return {}
    return {
        "wavelengths_angstrom": wavelengths.tolist(),
        "intensities": flux.tolist(),
        "response_corrected_intensities": flux.tolist(),
    }


def light_curve_values(star: Any) -> tuple[list[datetime] | None, list[float] | None]:
    """Give a star's light curve as times and flux to draw.

    Parameters
    ----------
    star : `StellarObject`
        The star.

    Returns
    -------
    times : `list` [`datetime.datetime`] or `None`
        The time of each point, or `None` when the star has no light curve.
    flux : `list` [`float`] or `None`
        The detrended flux of each point; the normalized flux where the
        detrended flux is not a number.
    """
    light_curve = star.light_curve
    if light_curve is None or len(light_curve) == 0:
        return None, None
    flux = np.asarray(light_curve["detrended_flux"].value, dtype=float)
    normalized = np.asarray(light_curve["normalized_flux"].value, dtype=float)
    flux = np.where(np.isfinite(flux), flux, normalized)
    return list(light_curve.time.to_datetime()), flux.tolist()


def dispersion_values(star: Any) -> tuple[float, list[float] | None]:
    """Give the angle and extraction box of a star's spectrum.

    Parameters
    ----------
    star : `StellarObject`
        The star.

    Returns
    -------
    angle : `float`
        The tilt of the spectrum trail in degrees (0 when unknown).
    rectangle : `list` [`float`] or `None`
        The extraction box as ``[center x, center y, width, height]``, or
        `None` when the star has no spectrum or no box.
    """
    spectrum = star.spectrum
    if spectrum is None:
        return 0.0, None
    extraction = spectrum.extraction
    rectangle = extraction.rectangle
    return float(extraction.dispersion_angle_deg or 0.0), None if rectangle is None else list(rectangle)
