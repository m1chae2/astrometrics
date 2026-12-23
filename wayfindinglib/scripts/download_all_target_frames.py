"""Batch download of frames for every telescope target, known and new.

Thin command-line wrapper around `observatory.remote.download_frames()` with no
target, which downloads every remote folder on the telescope: calibration
folders (Bias/Dark/Flat) go into the calibration library, and every
catalogued target plus every remote folder with no matching local target
goes through the target catalog.
"""

import logging
import sys

from astrometricslib import configure_logging
from wayfindinglib import Wayfinder


def run_full_frame_download() -> None:
    """Download frames for every remote folder on the telescope.

    Confirms the remote telescope host is reachable, then hands the full
    sync to `observatory.remote.download_frames()`.

    Notes
    -----
    Exceptions raised while downloading an individual folder are
    caught and recorded by `observatory.remote.download_frames` rather than
    propagated, so that a single failing download does not halt the
    batch run.
    """
    configure_logging("download_all_target_frames", level=logging.INFO, log_dir="", console_stream=sys.stdout)

    print("Initializing Wayfinder...")
    wayfinder = Wayfinder()

    print("Checking remote telescope connection...")
    remote = wayfinder.observatory.get_status(parts=["remote"]).remote
    if not remote.reachable:
        print(remote.reason)
        return

    print("Syncing all remote folders...")
    result = wayfinder.observatory.remote.download_frames()

    print("\n==========================================")
    print("FRAME DOWNLOAD RUN COMPLETE")
    if result.job_id:
        print(f"Job id: {result.job_id} (see astrometrics_log.db / the job manager for full history)")
    print(f"Successful folders: {len(result.succeeded)}")
    print(f"Failed folders: {len(result.failed)}")
    if result.failed:
        print("\nFailed Folders Summary:")
        for folder_name, reason in result.failed:
            print(f"  - {folder_name}: {reason}")
    print("==========================================")


if __name__ == "__main__":
    run_full_frame_download()
