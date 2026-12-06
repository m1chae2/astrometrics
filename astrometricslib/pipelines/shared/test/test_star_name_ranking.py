"""Tests for the one ranking of star names and the SIMBAD naming step."""

from astropy.table import MaskedColumn, Table

from astrometricslib.pipelines.shared.catalog_star_identity import (
    familiarity_key,
    most_familiar_name,
    name_simbad_star,
    order_names_by_familiarity,
)
from astrometricslib.pipelines.shared.simbad_object_types import (
    normalize_name,
    simbad_row_identifiers,
    without_name_prefix,
)

VEGA_IDS = [
    "Gaia DR3 2097900186567046144",
    "TYC 3105-2070-1",
    "HIP 91262",
    "HD 172167",
    "* 3 Lyr",
    "* alf Lyr",
    "NAME Vega",
]


def test_a_proper_name_wins() -> None:
    """Vega is known as Vega before alf Lyr, 3 Lyr or any number."""
    assert most_familiar_name(VEGA_IDS) == "Vega"


def test_the_order_without_a_proper_name() -> None:
    """Each kind wins over every kind after it; SIMBAD's star mark stays."""
    assert most_familiar_name(VEGA_IDS[:-1]) == "* alf Lyr"
    assert most_familiar_name(VEGA_IDS[:-2]) == "* 3 Lyr"
    assert most_familiar_name(VEGA_IDS[:-3]) == "HD 172167"
    assert most_familiar_name(VEGA_IDS[:-4]) == "HIP 91262"
    assert most_familiar_name(VEGA_IDS[:-5]) == "TYC 3105-2070-1"
    assert most_familiar_name(VEGA_IDS[:1]) == "Gaia DR3 2097900186567046144"


def test_survey_names_rank_before_gaia_and_an_empty_list_has_no_name() -> None:
    """A survey name such as 2MASS ranks before a Gaia number.

    An empty list gives `None`.
    """
    assert familiarity_key("2MASS J18365633+3847012") < familiarity_key("Gaia DR3 1")
    assert most_familiar_name(["Gaia DR3 1", "2MASS J18365633+3847012"]) == "2MASS J18365633+3847012"
    assert most_familiar_name([]) is None
    assert most_familiar_name(["", "  "]) is None


def test_a_numbered_bayer_letter_is_a_bayer_name() -> None:
    """``* alf02 Lib`` is a Bayer name, ranked before Flamsteed."""
    assert most_familiar_name(["* 9 Lib", "* alf02 Lib"]) == "* alf02 Lib"


def test_the_answer_does_not_depend_on_the_order() -> None:
    """Two names of one kind give the first alphabetically, in any order."""
    assert most_familiar_name(["HD 9", "HD 10"]) == most_familiar_name(["HD 10", "HD 9"]) == "HD 10"


def test_order_keeps_the_found_order_for_equal_keys() -> None:
    """Names of equal rank keep their order.

    A variable-star name follows a Flamsteed one.
    """
    assert order_names_by_familiarity(["V* RR Lyr", "HD 2", "HD 1", "* 3 Lyr", "Vega"]) == [
        "Vega",
        "* 3 Lyr",
        "V* RR Lyr",
        "HD 2",
        "HD 1",
    ]


def test_a_simbad_star_listed_by_gaia_is_saved_under_its_gaia_number() -> None:
    """A star Gaia lists is saved under its Gaia number.

    Its name is the proper name and its aliases are familiar names only.
    """
    names = name_simbad_star("* alf Lyr", VEGA_IDS)
    assert names.record_id == "Gaia DR3 2097900186567046144"
    assert names.name == "Vega"
    assert names.gaia_source_id == 2097900186567046144
    assert names.aliases == ["* alf Lyr", "* 3 Lyr", "HD 172167", "HIP 91262"]


def test_a_simbad_star_without_a_gaia_number_keeps_its_main_id() -> None:
    """A star Gaia does not list is saved under SIMBAD's main identifier."""
    names = name_simbad_star("* alf CMa", ["* alf CMa", "NAME Sirius", "HD 48915"])
    assert (names.record_id, names.name, names.gaia_source_id) == ("* alf CMa", "Sirius", None)
    assert names.aliases == ["HD 48915"]


def test_the_name_mark_is_removed_only_at_the_start() -> None:
    """``NAME`` marks a common name; elsewhere in a name it stays."""
    assert without_name_prefix("NAME  Vega") == "Vega"
    assert without_name_prefix("HD  172167") == "HD 172167"
    assert without_name_prefix("Cl NAME 5") == "Cl NAME 5"
    assert normalize_name("NAME  vega") == "VEGA"


def test_a_simbad_row_gives_its_main_id_and_identifiers() -> None:
    """The list is split on ``|``.

    A row without a list (here a masked one) gives its main id.
    """
    table = Table({
        "main_id": ["* alf Lyr", "HD 1"],
        "ids": MaskedColumn(["NAME Vega|HD 172167|", "x"], mask=[False, True]),
    })
    assert simbad_row_identifiers(table[0]) == ("* alf Lyr", ["NAME Vega", "HD 172167"])
    assert simbad_row_identifiers(table[1]) == ("HD 1", ["HD 1"])


def test_an_ap_survey_name_ranks_with_the_survey_names() -> None:
    """An ``AP J`` name ranks as a survey name, so the 2MASS name wins.

    Both list orders give the 2MASS name.
    """
    ap_name = "AP J16391052+3538299"
    two_mass_name = "2MASS J16391052+3538299"
    assert familiarity_key(ap_name)[0] == 3
    assert most_familiar_name([ap_name, two_mass_name]) == two_mass_name
    assert most_familiar_name([two_mass_name, ap_name]) == two_mass_name


def test_other_names_that_begin_with_ap_are_not_survey_names() -> None:
    """``APM 08279+5255`` and similar names are ordinary catalog names."""
    assert familiarity_key("APM 08279+5255")[0] == 2
    assert familiarity_key("APG 123")[0] == 2


def test_a_tic_name_is_a_survey_name() -> None:
    """``TIC 424008312`` is a survey name; ``TICK 5`` is not."""
    assert familiarity_key("TIC 424008312")[0] == 3
    assert familiarity_key("TICK 5")[0] == 2


def test_an_ap_name_ranks_after_the_other_survey_names_but_before_gaia() -> None:
    """TYC, 2MASS and TIC win over ``AP J``, in any list order."""
    ap_name = "AP J00401679+4152270"
    for other in ("TYC 2805-992-1", "2MASS J00401679+4152270", "TIC 424008312"):
        assert most_familiar_name([ap_name, other]) == other
        assert most_familiar_name([other, ap_name]) == other
    assert familiarity_key(ap_name) < familiarity_key("Gaia DR3 1")
    assert most_familiar_name([ap_name, "Gaia DR3 1"]) == ap_name


def test_an_older_gaia_release_never_beats_gaia_dr3() -> None:
    """Every Gaia release name has the Gaia rank, and DR3 comes first."""
    assert familiarity_key("Gaia DR1 5")[0] == familiarity_key("Gaia DR3 5")[0] == 4
    assert familiarity_key("Gaia DR3 5") < familiarity_key("Gaia DR1 5")
    assert most_familiar_name(["Gaia DR1 5", "Gaia DR3 7"]) == "Gaia DR3 7"
    assert most_familiar_name(["Gaia DR2 5", "TYC 1-2-1"]) == "TYC 1-2-1"


def test_a_single_letter_bayer_name_is_a_bayer_name() -> None:
    """``* P Cyg`` and ``* b02 Cyg`` are Bayer names, ahead of Flamsteed."""
    assert familiarity_key("* P Cyg") == familiarity_key("* alf Lyr") == (0, 1)
    assert familiarity_key("* b02 Cyg") == (0, 1)
    assert familiarity_key("* 28 Cyg") == (0, 2)
    assert most_familiar_name(["* 34 Cyg", "* P Cyg"]) == "* P Cyg"
    assert most_familiar_name(["* 28 Cyg", "* b02 Cyg"]) == "* b02 Cyg"


def test_a_letter_code_is_not_a_proper_name() -> None:
    """``GMR F`` is a catalog code, so ``V* V1229 Ori`` beats it."""
    assert familiarity_key("GMR F")[0] == 2
    assert most_familiar_name(["GMR F", "V* V1229 Ori"]) == "V* V1229 Ori"
    assert familiarity_key("Vega")[0] == familiarity_key("Albireo")[0] == 0
    assert familiarity_key("Alcor B")[0] == 0
