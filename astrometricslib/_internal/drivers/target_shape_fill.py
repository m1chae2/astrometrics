"""Purpose: Fill the width and the angle of the targets of an older library.

Description: The library migration calls `fill_target_shapes` once, inside its
transaction, after it has added the two columns to the ``targets`` table. The
shapes come from the offline catalogs on the disk, so nothing is downloaded.
A new target gets its shape when it is made (`utilities/target_shape.py`).
"""

import sqlite3

from astrometricslib.models.target import Target, TargetCatalogValues
from astrometricslib.utilities.target_shape import target_shape


def fill_target_shapes(connection: sqlite3.Connection) -> int:
    """Store the width and the angle of every target that has a shape.

    Only ``minor_axis_arcmin`` and ``position_angle_deg`` are written. The
    call can be repeated. It does not commit.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        An open connection to a library that has the two columns.

    Returns
    -------
    count : `int`
        How many targets have a shape. Without the catalog files it is 0.
    """
    changes = []
    for target_id, object_type in connection.execute(
        "SELECT id, simbad_object_type FROM targets WHERE simbad_object_type IS NOT NULL"
    ).fetchall():
        shape = target_shape(Target(id=target_id, catalog=TargetCatalogValues(object_type=object_type)))
        if shape is not None:
            changes.append((shape.minor_axis_arcmin, shape.position_angle_deg, target_id))
    connection.executemany(
        "UPDATE targets SET minor_axis_arcmin = ?, position_angle_deg = ? WHERE id = ?", changes
    )
    return len(changes)
