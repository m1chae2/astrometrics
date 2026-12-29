"""Purpose: Tests for the check of what a request sends.

Description: A request is refused when it holds a parameter the method does
not take, lacks one it needs, or holds one of a wrong type. The message
names the parameter.
"""

from collections.abc import Callable
from typing import Any, Literal

import pytest

from astrometricslib.exceptions import InvalidArgumentError
from backend.container import Container
from backend.routers.rpc_router import HANDLERS, rpc_registry
from backend.rpc_inputs import SERVICE_CLASSES, check_inputs, describe_inputs, handler_function
from wayfindinglib import DitherConfig


def _handler(
    target_id: str,
    count: int = 1,
    kind: Literal["imaging", "spectral"] | None = None,
    dither: DitherConfig | None = None,
    on_finished: Callable[[str], None] | None = None,
) -> None:
    """Take one input of each sort."""


@pytest.mark.parametrize(
    ("params", "name"),
    [
        ({"target_id": "M 13", "cuont": 2}, "cuont"),
        ({"count": 2}, "target_id"),
        ({"target_id": 13}, "target_id"),
        ({"target_id": "M 13", "count": "many"}, "count"),
        ({"target_id": "M 13", "kind": "radio"}, "kind"),
        ({"target_id": "M 13", "dither": {"enabled": "maybe"}}, "dither"),
        ({"target_id": "M 13", "on_finished": None}, "on_finished"),
    ],
)
def test_a_wrong_input_is_refused_by_name(params: dict[str, Any], name: str) -> None:
    """The error says which input and which method."""
    with pytest.raises(InvalidArgumentError, match=f"'{name}'") as refusal:
        check_inputs("test:method", _handler, params)
    assert refusal.value.details == {"parameter": name, "method": "test:method"}


def test_a_wrong_value_inside_an_input_is_named() -> None:
    """The message says where in the input the fault is."""
    with pytest.raises(InvalidArgumentError, match=r"'dither'.* enabled: "):
        check_inputs("test:method", _handler, {"target_id": "M 13", "dither": {"enabled": "maybe"}})


def test_right_inputs_arrive_as_their_types() -> None:
    """An input left out is left to the handler's default."""
    values = check_inputs("test:method", _handler, {"target_id": "M 13", "dither": {"enabled": True}})
    assert values == {"target_id": "M 13", "dither": DitherConfig(enabled=True)}


def test_a_method_that_takes_others_gets_them() -> None:
    """The browser log sends whatever goes with a message."""

    def handler(level: str, **extra: Any) -> None:
        """Take a level and anything else."""

    params = {"level": "info", "componentStack": "App"}
    assert check_inputs("test:method", handler, params) == params


@pytest.mark.anyio
async def test_the_router_refuses_an_unknown_input() -> None:
    """A misspelled optional input is no longer dropped."""
    with pytest.raises(InvalidArgumentError, match="'log_file'"):
        await rpc_registry.execute("processing:stack", {"target_id": "M 13", "log_file": "x"})


def test_the_described_class_is_the_one_that_serves(initialized_container: Container) -> None:
    """Each service in the container is of the class that is described."""
    served = {name: type(getattr(initialized_container, name)) for name in SERVICE_CLASSES}
    assert served == SERVICE_CLASSES


@pytest.mark.parametrize("method", sorted(HANDLERS))
def test_every_input_can_be_checked(method: str) -> None:
    """Each type is one a JSON value can be checked against."""
    for declared in describe_inputs(handler_function(HANDLERS[method])).named.values():
        assert declared.adapter is not None
