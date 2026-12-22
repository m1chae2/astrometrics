"""Purpose: Give the backend's tests an observatory configuration to look up.

Description: A stack names its equipment by the id of a configuration. A test
whose screens show the camera or the focal length needs one with that id.
"""

from types import SimpleNamespace


def make_configuration(
    configuration_id: str, camera: str, focal_length_mm: float, telescope: str = ""
) -> SimpleNamespace:
    """Build a stand-in for a stored observatory configuration.

    Parameters
    ----------
    configuration_id : `str`
        Its id.
    camera : `str`
        The camera's name.
    focal_length_mm : `float`
        The telescope's focal length.
    telescope : `str`, optional
        The telescope's name.

    Returns
    -------
    configuration : `types.SimpleNamespace`
        The parts of an `ObservatoryConfiguration` the backend reads, with no
        filters.
    """
    return SimpleNamespace(
        id=configuration_id,
        configuration_key=f"{camera}@{round(focal_length_mm)}mm",
        camera=SimpleNamespace(name=camera, aliases=[]),
        telescope=SimpleNamespace(name=telescope, focal_length_mm=focal_length_mm),
        filters=[],
    )
