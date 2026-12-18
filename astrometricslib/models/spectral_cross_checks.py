"""Data structure for the reddening record that sits beside a spectral type.

The template classifier compares the overall shape of a spectrum with
reference spectra. At low resolution that shape is mostly the continuum
slope, which mixes a star's temperature with the reddening from dust and with
small errors in the instrument response.

`ReddeningRecord` keeps Gaia's colour excess (E(B-V)) and where it came from,
beside the type measured from the observed spectrum. When Gaia gives a value,
a copy of the spectrum is also dereddened with it and classified again, and
the record keeps that best type and how far it lies from the observed one.
Both come from Gaia's catalog value, not from a fit to this spectrum. The
record is for comparison only; it never changes the reported type.
"""

from pydantic import BaseModel, ConfigDict, Field

__all__ = ["ReddeningRecord"]


class ReddeningRecord(BaseModel):
    """Gaia's reddening of a star, recorded beside its measured type.

    Dust between us and a star dims blue light more than red light and tilts
    the spectrum toward the red. The colour excess E(B-V) measures how much,
    in magnitudes. The pipeline classifies the observed spectrum for the
    reported type. When Gaia gives E(B-V) for a star, this record keeps it,
    removes that dust from a copy of the spectrum, classifies the copy again
    and keeps the best type and the shift. These are catalog-based: they use
    Gaia's E(B-V), not one fitted from the spectrum.
    """

    model_config = ConfigDict(populate_by_name=True)

    # The colour excess E(B-V) used, in magnitudes. Zero means no dust.
    ebv: float = Field(alias="ebv")
    # Where the number came from, for example "Gaia DR3 GSP-Phot E(BP-RP)
    # divided by 1.339". Names the catalog and the conversion.
    ebv_source: str = Field(alias="ebvSource")
    # The Gaia DR3 source id the number was looked up with, as text (the id
    # is longer than a JavaScript number can hold exactly). Empty when the
    # source was not Gaia.
    gaia_source_id: str = Field(default="", alias="gaiaSourceId")
    # The best template type for the spectrum as observed, before any
    # dereddening. Empty when the observed spectrum could not be classified.
    observed_best_type: str = Field(default="", alias="observedBestType")
    # The best template type after dereddening with Gaia's E(B-V) (a catalog
    # value). Empty when the dereddened spectrum could not be classified.
    dereddened_best_type: str = Field(default="", alias="dereddenedBestType")
    # Dereddened position minus observed position on the O-to-M ladder, in
    # subtype steps (ten per letter class). Negative means dereddening moved
    # the type toward hotter. `None` when either type is missing or not on
    # the ladder.
    type_shift_steps: float | None = Field(default=None, alias="typeShiftSteps")
