"""Purpose: The results of the `observatory.remote` calls.

Description: `observatory.remote.query_files`,
`download_frames` and `download_logs` each return a model that names its
fields. The results fill different fields in different cases (see the call's
description), and leave the others out when turned
into plain data, so the data keeps the keys the dictionary replies had
before.
"""

from pydantic import BaseModel, ConfigDict, JsonValue

from wayfindinglib.models.session.sparse_result import SparseResult

__all__ = [
    "FrameDownloadResult",
    "LogDownloadResult",
    "LogPlan",
    "RemoteFile",
]


class RemoteFile(BaseModel):
    """One FITS file on the observatory computer.

    Attributes
    ----------
    path : `str`
        The file's path inside its folder.
    size_bytes : `int`
        The file's size in bytes.
    """

    model_config = ConfigDict(frozen=True)

    path: str
    size_bytes: int


class FrameDownloadResult(SparseResult):
    """The result of `observatory.remote.download_frames`.

    Which fields are filled depends on the case:

    - every folder: `succeeded`, `failed`, `job_id`, `measurements`;
    - a local folder or chosen files: `success`, `target`, `measurements`;
    - a calibration folder: `success`, `remote_count`,
      `already_held_count`, `transferred_count`, `added_by_folder`;
    - one target: the plan (`target_id`, `remote_folder`, `remote_files`,
      `already_held`, `to_transfer`, `examples`) and, for a real run,
      `success`, `transferred`, `measurements` and `message`.

    `measurements` lists the summary of each frame measurement run the sync
    started, as plain data.
    """

    target_id: str | None = None
    target: str | None = None
    remote_folder: str | None = None
    remote_files: int | None = None
    already_held: int | None = None
    to_transfer: int | None = None
    examples: list[str] | None = None
    success: bool | None = None
    transferred: int | None = None
    message: str | None = None
    measurements: list[JsonValue] | None = None
    succeeded: JsonValue = None
    failed: JsonValue = None
    job_id: str | None = None
    remote_count: int | None = None
    already_held_count: int | None = None
    transferred_count: int | None = None
    added_by_folder: JsonValue = None


class LogPlan(BaseModel):
    """Which logs of one kind on the observatory computer are new.

    Attributes
    ----------
    supported : `bool`
        Whether the transfer driver can list this kind of log.
    remote_files : `int`, optional
        How many logs of this kind the observatory computer holds.
    to_download : `int`, optional
        How many of them are new.
    examples : `list` [`str`], optional
        A few of the new log names.
    """

    supported: bool
    remote_files: int | None = None
    to_download: int | None = None
    examples: list[str] | None = None


class LogDownloadResult(SparseResult):
    """The result of `observatory.remote.download_logs`.

    A dry run or a real run fills the plan (`dry_run`, `destination_dir`,
    `guide_logs`, `ekos_analyze_logs`) and a real run adds `ingested`, the
    summary of what was stored. A run without downloading holds only the
    summary fields of what was stored.
    """

    dry_run: bool | None = None
    destination_dir: str | None = None
    guide_logs: LogPlan | None = None
    ekos_analyze_logs: LogPlan | None = None
    ingested: JsonValue = None
