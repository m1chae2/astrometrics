"""How much light the grating's other orders can add to a spectrum.

A grating sends light of wavelength L to a second position as well, the one
where first-order light of wavelength 2 x L lands (see
`instrument_response` for the full story). It also makes a faint mirror image
of the spectrum on the other side of the star, the negative first order. How
much second-order light arrives could not be measured from the library's
stacks (the estimates ranged from about 0% to 2% and could not be told apart
from zero). The values here say how bright a neighbor must be before its other
orders can matter in a star's spectrum.
"""

from astrometricslib.models.tuned_parameter import (
    EquipmentKind,
    EvidenceStatus,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)

# The most second-order light we cannot rule out, as a fraction of the
# first-order brightness at half the wavelength. Measured on 2026-09-23 by
# fitting the stored spectra of catalog-typed stars in the Albireo and Vega
# stacks: the estimates were between -0.7% and +2.0%, and almost every
# uncertainty range included zero. A pooled fit over five stacks was even
# less certain (4% to 8% half-widths, driven by giants matched to dwarf
# templates), so it gives no tighter limit. 2% is therefore the largest
# value seen, not a measured value. Validated on those two stacks only.
SECOND_ORDER_MAXIMUM_PLAUSIBLE_FRACTION = TunedParameter(
    name="spectroscopy.second_order_maximum_plausible_fraction",
    default=0.02,
    unit="fraction",
    description=(
        "The most second-order light that cannot be ruled out, as a "
        "fraction of first-order brightness at half the wavelength."
    ),
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.EQUIPMENT_PROFILE,
    equipment=frozenset({EquipmentKind.CAMERA, EquipmentKind.FILTER_OR_GRATING}),
    register_entry="SPE-26",
)

# The share of a wavelength's brightness that second-order light must be
# able to add before that wavelength is called risky. 10% is a judgement
# call, not a derived number: it is roughly where an added signal starts to
# change a spectrum's shape visibly. It is hardcoded (a design estimate, not
# validated against any data).
SECOND_ORDER_RISKY_SHARE_OF_BRIGHTNESS = TunedParameter(
    name="spectroscopy.second_order_risky_share_of_brightness",
    default=0.10,
    unit="fraction",
    description=(
        "The share of a wavelength's brightness that second-order light must add before it is called risky."
    ),
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="SPE-D18",
)

# How bright a bright star's negative first order is, as a fraction of its
# positive first order. The negative order is the mirror image of the spectrum
# on the other side of the zero order. Seen on 2026-12-18 on Mizar, Vega,
# Alhena, Deneb and gamma Cas, where it lay 380 to 740 px from the zero order
# at 3 to 5% of the positive order's peak. 3% is the low end of those five
# stars, so a neighbor is flagged only when it is bright enough to matter even
# then. Not measured on any other star.
NEGATIVE_ORDER_FRACTION_OF_FIRST_ORDER = TunedParameter(
    name="spectroscopy.negative_order_fraction_of_first_order",
    default=0.03,
    unit="fraction",
    description="A bright star's negative first order, as a fraction of its positive first order.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="SPE-D64",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("Mizar", "Vega", "Alhena", "Deneb", "gamma Cas", "2026-12-18"),
)
