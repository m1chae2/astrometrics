"""Purpose: Add to the plan what only the apps need to show it.

Description: An observation that the night left behind carries one short
label, such as "Alignment failure" or "Skipped", that both apps show as a
chip. The library says why in the observation's ``reason``, as one of a few
fixed sentences, and this module turns those into the label. The library keeps
the cause in no field of its own, so the sentences are what is read.

The two classes add the label to the library's records in what the backend
sends. They keep the library's names, so the TypeScript types keep them too.
"""

from pydantic import Field

from wayfindinglib import Observation as LibraryObservation
from wayfindinglib import ObservationPackage as LibraryPackage

__all__ = ["Observation", "ObservationPackage", "label_observation", "label_package"]

_SKIPPED = "Skipped by you"
"""How the library's reason starts after Next target."""

_LEFT_OUT = "Left out tonight"
"""How the library's reason starts for a target the telescope gave up."""

_LABELS = {
    "could not be aligned.": "Alignment failure",
    "could not be focused.": "Focus failure",
    "could not be guided.": "Guiding failure",
    "could not be photographed.": "Failed",
    "which the filter wheel does not have.": "No filter",
    "and the wheel cannot be read.": "No filter",
    "stays outside the altitude limits.": "Too low",
    "has no position.": "No position",
}
"""The label by how the reason of a given up target ends."""


class Observation(LibraryObservation):
    """An observation as the apps read it."""

    left_out_label: str | None = Field(
        default=None,
        description='Why the night left it behind, in a word or two, such as "Skipped". `None` otherwise.',
    )


class ObservationPackage(LibraryPackage):
    """A night's package as the apps read it."""

    observations: list[Observation] = Field(default_factory=list)


def _left_out_label(observation: LibraryObservation) -> str | None:
    """Give the label of an observation.

    Returns
    -------
    label : `str` or `None`
        The label, or `None` when the night has not left it behind.
    """
    if observation.status != "incomplete":
        return None
    if observation.reason.startswith(_SKIPPED):
        return "Skipped"
    if not observation.reason.startswith(_LEFT_OUT):
        return None
    return next((label for end, label in _LABELS.items() if observation.reason.endswith(end)), "Left out")


def label_observation(observation: LibraryObservation) -> Observation:
    """Give an observation its label.

    Parameters
    ----------
    observation : `wayfindinglib.Observation`
        The library's record.

    Returns
    -------
    observation : `Observation`
        The same values, with ``left_out_label``.
    """
    values = {**dict(observation), "left_out_label": _left_out_label(observation)}
    return Observation.model_construct(**values)


def label_package(package: LibraryPackage) -> ObservationPackage:
    """Give every observation of a package its label.

    Parameters
    ----------
    package : `wayfindinglib.ObservationPackage`
        The library's record.

    Returns
    -------
    package : `ObservationPackage`
        The same values, with labeled observations.
    """
    values = dict(package)
    values["observations"] = [label_observation(item) for item in package.observations]
    return ObservationPackage.model_construct(**values)
