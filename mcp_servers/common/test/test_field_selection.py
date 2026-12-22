"""Purpose: Tests for choosing the fields of the records a tool returns.

Description: Uses small fake records (pydantic models and a plain property)
and fake stack entries to check the field paths, the list of
readable properties, the refusal of any other property, the paging of the
star lists, the reply-budget cut and the arguments a reflected tool adds.
"""

import asyncio
from types import SimpleNamespace

import pytest
from astropy.wcs import WCS
from pydantic import BaseModel

from astrometricslib.exceptions import InvalidArgumentError
from astrometricslib.models.page import Page
from mcp_servers.common.field_selection import (
    DEFAULT_LIST_LIMIT,
    FieldSelection,
    ListWindow,
    pop_selection_arguments,
    select_fields,
    serialize_field_objects,
    serialize_field_stars,
    serialize_plain_property,
    serialize_stack_wcs,
)
from mcp_servers.common.reflection import ClientLimits, register_reflected_tools
from mcp_servers.common.tool_registry import ToolRegistry


class FakeStacking(BaseModel):
    """A fake stacking record with one stack entry."""

    stacked_image: str = ""
    frame_count: int = 0

    @property
    def stacks(self) -> list[SimpleNamespace]:
        """Give two fake stack entries; the first has a WCS and 450 stars."""
        wcs = WCS(naxis=2)
        wcs.wcs.crpix = [10.0, 20.0]
        wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]
        stars = [
            SimpleNamespace(name=f"S{index}", x=float(index), y=2.0, star_id=index) for index in range(450)
        ]
        return [
            SimpleNamespace(wcs=wcs, field_stars=stars, pictures=["a_processed.fits"]),
            SimpleNamespace(wcs=None, field_stars=stars[:3], pictures=[]),
        ]


class FakeTarget(BaseModel):
    """A fake target: fields plus a plain property that is not a field."""

    id: str
    stacking: FakeStacking = FakeStacking()
    hidden_note: str = "x"

    @property
    def other(self) -> str:
        """A property that is not on the list."""
        return "no"


STARS = "stacking.stacks.*.field_stars"
SELECTION = FieldSelection({
    STARS: serialize_field_stars,
    "stacking.stacks.*.wcs": serialize_stack_wcs,
    "stacking.stacks.*.pictures": serialize_plain_property,
})


def _select(paths: list[str], *, offset: int = 0, limit: int = 200, budget: int = 36_000) -> object:
    """Select ``paths`` from one fake target.

    Parameters
    ----------
    paths : `list` [`str`]
        Paths after ``id``.
    offset : `int`, optional
        The ``list_offset``.
    limit : `int`, optional
        The ``list_limit``.
    budget : `int`, optional
        The reply budget in characters.

    Returns
    -------
    reply : `object`
        The selected reply.
    """
    return select_fields(FakeTarget(id="M 1"), ["id", *paths], SELECTION, ListWindow(offset, limit), budget)


def test_fields_keep_the_record_layout_and_id() -> None:
    """Only the chosen paths come back, nested like the record, with the id."""
    reply = _select(["stacking.stacked_image"])
    assert reply == {"id": "M 1", "stacking": {"stacked_image": ""}}


def test_a_page_keeps_its_totals() -> None:
    """A page is returned with each item selected and its paging fields."""
    page = Page.of([FakeTarget(id="A"), FakeTarget(id="B")], limit=1)
    reply = select_fields(page, ["id", "stacking.frame_count"], SELECTION, ListWindow(0, 200))
    assert reply == {"items": [{"id": "A", "stacking": {"frame_count": 0}}], "total": 2, "next_offset": 1}


def test_the_listed_properties_are_serialized_and_paged() -> None:
    """A ``*`` reads each stack entry: stars in a window, WCS, pictures."""
    reply = _select([
        STARS,
        "stacking.stacks.*.wcs",
        "stacking.stacks.*.pictures",
    ])
    entry = reply["stacking"]["stacks"][0]
    assert len(entry["field_stars"]) == 200
    assert entry["field_stars"][0] == {"name": "S0", "x": 0.0, "y": 2.0, "star_id": 0}
    assert entry["wcs"]["CRPIX1"] == pytest.approx(10.0)
    assert entry["pictures"] == ["a_processed.fits"]
    assert reply["list_paging"]["cut_lists"][0]["total"] == 450
    assert reply["list_paging"]["next_list_offset"] == 200
    assert "list_offset=200" in reply["list_paging"]["note"]


def test_a_star_over_a_list_reads_every_entry_in_order() -> None:
    """A ``*`` over the stack list gives a list in the record's order."""
    reply = _select(["stacking.stacks.*.pictures"], limit=200)
    assert [entry["pictures"] for entry in reply["stacking"]["stacks"]] == [["a_processed.fits"], []]


def test_the_last_page_has_no_next_offset() -> None:
    """When the window reaches the end, nothing is left to page."""
    reply = _select([STARS], offset=400, limit=200)
    entry = reply["stacking"]["stacks"][0]
    assert len(entry["field_stars"]) == 50
    assert "list_paging" not in reply


def test_a_property_not_on_the_list_is_refused() -> None:
    """A non-field path is refused and the message names the readable ones."""
    with pytest.raises(InvalidArgumentError, match=r"stacks\.\*\.field_stars"):
        _select(["other"])
    with pytest.raises(InvalidArgumentError, match="not a field"):
        _select(["missing.path"])


def test_the_reply_budget_cuts_the_star_list_and_says_how_to_page() -> None:
    """A small budget halves the list; the note says how to resume."""
    reply = _select([STARS], limit=400, budget=3_000)
    entry = reply["stacking"]["stacks"][0]
    assert 0 < len(entry["field_stars"]) < 200
    paging = reply["list_paging"]
    assert "reply budget of 3,000 characters" in paging["note"]
    assert "stacking.stacks.0.field_stars" in paging["note"]
    assert paging["next_list_offset"] == len(entry["field_stars"])


def test_selection_arguments_are_checked_and_removed() -> None:
    """Limits are checked, ``id`` comes first, the arguments leave."""
    kwargs = {"fields": ["stacking.stacked_image", "id"], "list_limit": 5, "text": "m"}
    paths, window = pop_selection_arguments("target_query", kwargs)
    assert paths == ["id", "stacking.stacked_image"]
    assert (window.offset, window.limit) == (0, 5)
    assert kwargs == {"text": "m"}
    assert pop_selection_arguments("t", {})[1].limit == DEFAULT_LIST_LIMIT
    with pytest.raises(InvalidArgumentError):
        pop_selection_arguments("t", {"fields": ["id"], "list_limit": 1001})
    with pytest.raises(InvalidArgumentError):
        pop_selection_arguments("t", {"list_offset": 3})


def test_a_reflected_tool_offers_and_applies_fields() -> None:
    """The schema documents the arguments; the method never sees them."""

    class FakeTargets:
        """A fake sub-API."""

        def query(self, text: str | None = None) -> Page[FakeTarget]:
            """List fake targets.

            Parameters
            ----------
            text : `str`, optional
                A filter.

            Returns
            -------
            page : `Page` [`FakeTarget`]
                The targets.
            """
            return Page.of([FakeTarget(id="A"), FakeTarget(id="B")])

    registry = ToolRegistry()
    limits = {"target_query": ClientLimits(field_selection=SELECTION)}
    register_reflected_tools(
        registry, SimpleNamespace(targets=FakeTargets()), {"targets": "target"}, limits=limits
    )
    schema = registry.tools["target_query"]["tool_def"].input_schema
    assert {"fields", "list_limit", "list_offset"} <= set(schema["properties"])
    assert STARS in schema["properties"]["fields"]["description"]
    reply = asyncio.run(registry.execute("target_query", {"fields": ["stacking.stacked_image"]}))
    assert '"stacked_image"' in reply[0].text
    assert "hidden_note" not in reply[0].text


def test_field_objects_are_plain_json_and_the_core_server_allows_them() -> None:
    """Objects are plain values, and ``target_query`` may read them."""
    import json

    import numpy as np

    from mcp_servers.astrometrics_core.definition import TARGET_READABLE_PROPERTIES

    seen = SimpleNamespace(
        name="NGC 7331", simbad_id="NGC  7331", category="galaxy", x=np.float64(50.0), y=np.float64(40.0),
        major_axis_px=np.float64(30.0), minor_axis_px=np.float64(12.0), angle_deg=np.float64(25.0),
        ra_deg=339.27, dec_deg=34.41, major_axis_arcmin=10.5, minor_axis_arcmin=3.7,
        shape_assumed=np.bool_(False), members=["NGC 1", "NGC 2"],
    )  # fmt: skip

    (plain,) = serialize_field_objects([seen], ListWindow(0, 200), "objects")

    assert json.loads(json.dumps(plain)) == plain
    assert type(plain["x"]) is float
    assert plain["shape_assumed"] is False
    assert plain["members"] == ["NGC 1", "NGC 2"]
    assert (plain["simbad_id"], plain["category"]) == ("NGC  7331", "galaxy")
    assert TARGET_READABLE_PROPERTIES["stacks.*.field_objects"] is serialize_field_objects
