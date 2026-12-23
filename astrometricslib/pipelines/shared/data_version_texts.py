"""Purpose: The owner of ``targets.get_record_versions``.

Description: A program that keeps a result worked out from the target records
needs a cheap way to ask which of them changed. `get_target_record_versions`
gives one opaque text for each: two calls give equal texts exactly when the
record is the same.
"""

import hashlib

from astrometricslib.foundation.config import AppConfiguration
from astrometricslib.foundation.errors import StorageError
from astrometricslib.foundation.storage import data_versions
from astrometricslib.models.catalog_queries import TargetRecordVersions

__all__ = ["get_target_record_versions"]


def get_target_record_versions(config: AppConfiguration) -> TargetRecordVersions:
    """Give a text for each target that changes when its stored record does.

    It reads every stored record once and decodes none, so a result built
    from every target's frame records can read again only the targets whose
    record changed. The texts hold no storage details.

    Parameters
    ----------
    config : `AppConfiguration`
        The settings, which give the library folder.

    Returns
    -------
    versions : `TargetRecordVersions`
        The text of each stored target, by id. Empty when nothing is stored.

    Raises
    ------
    StorageError
        If the library cannot be read.
    """
    signs = data_versions.get_target_document_signs(config)
    if signs is None:
        raise StorageError("The versions of the target records could not be read from the library.")
    return TargetRecordVersions(
        versions={
            target_id: hashlib.sha256(repr(sign).encode("utf-8")).hexdigest()[:32]
            for target_id, sign in signs.items()
        }
    )
