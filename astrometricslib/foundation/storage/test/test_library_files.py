"""Tests for the library file helpers, and the rule that writes use them.

The first tests use a real second process that holds the library claim (see
`test_library_claim.py`). The last tests read the source of astrometricslib
with `ast` and fail when a standard file-writing call appears outside the
helpers and the listed scratch and cache code.
"""

import ast
import os
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- a real second process is the point
import sys
from collections.abc import Callable, Generator
from pathlib import Path

import numpy as np
import pytest
from astropy.io import fits
from PIL import Image

import astrometricslib
from astrometricslib._internal.drivers.fits_access import update_first_header, write_library_image
from astrometricslib.exceptions import LibraryInUseError
from astrometricslib.foundation.storage import library_files
from astrometricslib.foundation.storage.test.test_library_claim import Holder
from astrometricslib.pipelines.shared.stack_sidecar import write_stamped_record
from astrometricslib.pipelines.stacking.post_processing.previous_stack import discard_previous_stack


@pytest.fixture
def other_program() -> Generator[Holder]:
    """Run a second process that holds the claim for the length of a test.

    Yields
    ------
    holder : `Holder`
        The running holder.
    """
    running = Holder()
    try:
        yield running
    finally:
        running.stop()


def _make_files(folder: Path) -> None:
    """Make the files and folders that the helpers act on."""
    (folder / "file.txt").write_text("old")
    (folder / "other.txt").write_text("other")
    (folder / "empty").mkdir()
    (folder / "tree").mkdir()
    (folder / "tree" / "inside.txt").write_text("x")
    fits.PrimaryHDU(np.zeros((2, 2), dtype=np.float32)).writeto(folder / "image.fits")


def _snapshot(folder: Path) -> dict[str, bytes | None]:
    """Describe a folder, so a test can see that nothing changed.

    Returns
    -------
    contents : `dict`
        Each path below the folder, with its bytes (`None` for a folder).
    """
    return {
        str(path.relative_to(folder)): path.read_bytes() if path.is_file() else None
        for path in sorted(folder.rglob("*"))
    }


def _open_and_write(folder: Path) -> None:
    """Write a text file with the helper."""
    with library_files.open_for_writing(folder / "new.txt", "w", encoding="utf-8") as handle:
        handle.write("text")


def _make_temporary(folder: Path) -> None:
    """Make a temporary file with the helper."""
    descriptor, _ = library_files.make_temporary_file(str(folder), "tmp_", ".tmp")
    os.close(descriptor)


def _update_fits(folder: Path) -> None:
    """Change a FITS header in place with the helper."""
    with library_files.open_fits_for_update(str(folder / "image.fits")) as hdu_list:
        hdu_list[0].header["NEWCARD"] = 1


HELPER_CALLS: dict[str, Callable[[Path], object]] = {
    "open_for_writing": _open_and_write,
    "replace": lambda f: library_files.replace(f / "file.txt", f / "other.txt"),
    "move": lambda f: library_files.move(str(f / "file.txt"), str(f / "moved.txt")),
    "copy_file": lambda f: library_files.copy_file(str(f / "file.txt"), str(f / "copy.txt")),
    "copy_file_with_metadata": lambda f: library_files.copy_file_with_metadata(
        str(f / "file.txt"), str(f / "copy.txt")
    ),
    "delete_file": lambda f: library_files.delete_file(f / "file.txt"),
    "delete_folder_tree": lambda f: library_files.delete_folder_tree(str(f / "tree"), ignore_errors=True),
    "delete_empty_folder": lambda f: library_files.delete_empty_folder(str(f / "empty")),
    "make_folder": lambda f: library_files.make_folder(str(f / "a" / "b"), exist_ok=True),
    "make_temporary_file": _make_temporary,
    "truncate_file": lambda f: library_files.truncate_file(str(f / "file.txt"), 1),
    "write_fits": lambda f: library_files.write_fits(fits.PrimaryHDU(), str(f / "new.fits")),
    "open_fits_for_update": _update_fits,
    "save_picture": lambda f: library_files.save_picture(Image.new("L", (2, 2)), str(f / "new.png")),
}


def test_every_helper_is_tried() -> None:
    """A new helper needs a case here."""
    assert sorted(HELPER_CALLS) == sorted(library_files.__all__)


@pytest.mark.parametrize("name", sorted(HELPER_CALLS))
def test_helper_is_refused_and_changes_nothing(name: str, other_program: Holder, tmp_path: Path) -> None:
    """While another process holds the claim, no helper touches the disk."""
    folder = tmp_path / "work"
    folder.mkdir()
    _make_files(folder)
    before = _snapshot(folder)
    with pytest.raises(LibraryInUseError, match=f"process {other_program.process_id}"):
        HELPER_CALLS[name](folder)
    assert _snapshot(folder) == before


@pytest.mark.parametrize("name", sorted(HELPER_CALLS))
def test_helper_works_when_the_library_is_free(name: str, tmp_path: Path) -> None:
    """With no other holder, each helper does its work."""
    folder = tmp_path / "work"
    folder.mkdir()
    _make_files(folder)
    before = _snapshot(folder)
    HELPER_CALLS[name](folder)
    assert _snapshot(folder) != before


def test_helpers_work_in_a_child_of_the_holder(tmp_path: Path) -> None:
    """A worker process started by the holder may use the helpers."""
    child = (
        "import sys\n"
        "from astrometricslib.foundation.storage import library_files\n"
        "folder = sys.argv[1]\n"
        "library_files.make_folder(folder + '/made')\n"
        "with library_files.open_for_writing(folder + '/made/a.txt') as handle:\n"
        "    handle.write('a')\n"
        "library_files.replace(folder + '/made/a.txt', folder + '/made/b.txt')\n"
        "library_files.delete_file(folder + '/made/b.txt')\n"
        "library_files.delete_empty_folder(folder + '/made')\n"
        "print('child ok')\n"
    )
    parent = (
        "import subprocess, sys\n"
        "from astrometricslib.foundation.storage.process_locks import claim_library\n"
        "claim_library()\n"
        "result = subprocess.run([sys.executable, '-c', sys.argv[1], sys.argv[2]], "
        "capture_output=True, text=True)\n"
        "print(result.stdout.strip() or result.stderr.strip()[-500:])\n"
    )
    result = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true]
        [sys.executable, "-c", parent, child, str(tmp_path)],
        capture_output=True,
        text=True,
        env=os.environ.copy(),
        check=False,
    )
    assert "child ok" in result.stdout, result.stdout + result.stderr


@pytest.mark.usefixtures("other_program")
def test_real_writers_are_refused_outside_a_job(tmp_path: Path) -> None:
    """Library code that writes without a job is stopped by the helpers."""
    stack = tmp_path / "stack.fits"
    fits.PrimaryHDU(np.zeros((2, 2), dtype=np.float32)).writeto(stack)
    previous = tmp_path / "_previous"
    previous.mkdir()
    (previous / "stack.fits").write_text("old stack")
    before = _snapshot(tmp_path)

    with pytest.raises(LibraryInUseError):
        write_stamped_record(str(tmp_path / "sub" / "record.json"), str(stack), 1, "stamp", {})
    with pytest.raises(LibraryInUseError):
        discard_previous_stack(str(stack))
    with pytest.raises(LibraryInUseError):
        write_library_image(str(stack), np.ones((2, 2), dtype=np.float32))
    with pytest.raises(LibraryInUseError):
        update_first_header(str(stack), lambda header: header.set("NEWCARD", 1) is None)

    assert _snapshot(tmp_path) == before


@pytest.mark.usefixtures("other_program")
def test_scratch_record_takes_no_claim(tmp_path: Path) -> None:
    """A record in the scratch cache is written while another program runs."""
    image = tmp_path / "image.fits"
    fits.PrimaryHDU().writeto(image)
    saved = tmp_path / "cache" / "record.json"
    assert write_stamped_record(str(saved), str(image), 1, "stamp", {}, in_library=False)
    assert saved.is_file()


# ---------------------------------------------------------------------------
# The static rule: standard writing calls live only in the listed places.
# ---------------------------------------------------------------------------

PACKAGE_ROOT = Path(astrometricslib.__file__).parent

# Functions of a module that change the disk. Any use of the name counts, so
# that storing the function in a variable does not get around the rule.
MODULE_WRITERS = {
    "os": {
        "link",
        "makedirs",
        "mkdir",
        "remove",
        "removedirs",
        "rename",
        "renames",
        "replace",
        "rmdir",
        "symlink",
        "truncate",
        "unlink",
    },
    "shutil": {
        "copy",
        "copy2",
        "copyfile",
        "copyfileobj",
        "copytree",
        "make_archive",
        "move",
        "rmtree",
        "unpack_archive",
    },
}
# Methods that change the disk, whatever object they are called on.
WRITER_METHODS = {
    "extractall",
    "hardlink_to",
    "imsave",
    "imwrite",
    "mkdir",
    "rmdir",
    "savefig",
    "savez",
    "savez_compressed",
    "symlink_to",
    "tofile",
    "touch",
    "unlink",
    "write_bytes",
    "write_text",
    "writeto",
}
# The library's own raw FITS writers, which take no claim.
RAW_WRITER_FUNCTIONS = {"write_image"}
TEMPORARY_MAKERS = {"mkdtemp", "mkstemp", "NamedTemporaryFile", "TemporaryDirectory", "TemporaryFile"}

HELPER_MODULE = "foundation/storage/library_files.py"

# (module, function) -> why it may write directly. "*" means the whole module.
ALLOWED: dict[tuple[str, str], str] = {
    ("_internal/drivers/frame_check_store.py", "_pack"): "to memory, for the database",
    ("foundation/config.py", "*"): "the settings file and its log folder",
    ("foundation/paths.py", "*"): "makes the cache, state, lock and backup folders",
    ("foundation/logging.py", "*"): "the log folder",
    ("foundation/jobs/runner.py", "*"): "job log folders; the job claims the library itself",
    ("foundation/storage/local_database.py", "*"): "database folder; the claim is taken when it opens",
    ("foundation/storage/process_locks.py", "*"): "the lock and holder files that make the claim",
    ("_internal/drivers/_staging_posix.py", "*"): "links frames into the Siril work folder",
    ("_internal/drivers/_staging_windows.py", "*"): "links frames into the Siril work folder",
    ("_internal/drivers/astrometry_net_client.py", "*"): "temporary folder for the upload",
    ("_internal/drivers/camera_profile_store.py", "backup_config_file"): "backups of the settings file",
    ("_internal/drivers/fits_access.py", "write_image"): "scratch pictures; library uses the other writer",
    ("_internal/drivers/fits_access.py", "write_table_file"): "writes into a handle the caller opened",
    ("_internal/drivers/local_catalogs/catalog_files.py", "*"): "catalog downloads",
    ("_internal/drivers/local_catalogs/column_cache.py", "*"): "catalog column cache",
    ("_internal/drivers/local_catalogs/gaia_catalog.py", "*"): "the Gaia catalog, in the cache folder",
    ("_internal/drivers/local_catalogs/gaia_download.py", "*"): "the Gaia catalog download",
    ("_internal/drivers/local_database.py", "*"): "database snapshots and backups",
    ("_internal/drivers/program_setup.py", "*"): "downloads and unpacks outside programs",
    ("_internal/drivers/siril/astrometry/plate_solve.py", "*"): "Siril work folder",
    ("_internal/drivers/siril/astrometry/sequence_solve.py", "*"): "Siril work folder",
    ("_internal/drivers/siril/core/_pipes_posix.py", "*"): "pipes to Siril",
    ("_internal/drivers/siril/core/_pipes_windows.py", "*"): "pipes to Siril",
    ("_internal/drivers/siril/core/catalog_setup.py", "*"): "Siril catalog download",
    ("_internal/drivers/siril/core/script_run.py", "*"): "script file in the Siril work folder",
    ("_internal/drivers/siril/core/session.py", "SirilSession.read_output"): "copies with no library folder",
    ("_internal/drivers/siril/core/settings.py", "*"): "Siril's private settings folder",
    ("_internal/drivers/siril/preview/starnet.py", "*"): "StarNet work folder",
    ("_internal/drivers/siril/stacking/calibration_masters.py", "build_calibration_masters"): "work folder",
    ("_internal/drivers/siril/stacking/group_registration.py", "*"): "Siril work folder",
    ("_internal/drivers/siril/stacking/imaging_stacker.py", "*"): "Siril logs and work folder",
    ("_internal/drivers/siril/stacking/partial_stacks.py", "*"): "Siril work folder",
    ("_internal/drivers/siril/stacking/staging.py", "*"): "Siril staging and master cache",
    ("_internal/drivers/siril/stacking/star_lists.py", "*"): "Siril work folder",
    ("_internal/drivers/siril/stacking/star_count.py", "*"): "Siril work folder",
    ("pipelines/photometry/batch.py", "measure_run"): "temporary folder for the calibration masters",
    ("pipelines/photometry/pre_processing/run_frame_measurement.py", "*"): "temporary files for workers",
    ("pipelines/photometry/pre_processing/stack_frame_maps.py", "*"): "temporary files for workers",
    ("pipelines/spectroscopy/pipeline.py", "*"): "temporary files for workers",
    ("pipelines/shared/stack_sidecar.py", "write_stamped_record"): "raw only for the scratch cache",
    ("pipelines/shared/image_conversions.py", "_saved_preview_picture"): "picture into a memory buffer",
    ("pipelines/shared/image_conversions.py", "_draw_png_picture"): "picture into a memory buffer",
    ("pipelines/shared/image_conversions.py", "_render_piece"): "picture into a memory buffer",
    ("pipelines/astrometry/processing/detections.py", "_prune_cache"): "scratch cache of star lists",
    ("pipelines/shared/unsaved_library.py", "*"): "the temporary library of a run with save=False",
    ("pipelines/stacking/noise_curve.py", "measure_target_noise_curve"): "makes the Siril work folder",
    ("pipelines/stacking/processing/spectral_frame_alignment.py", "align_calibrated_frames"): "work folder",
    ("pipelines/stacking/stack_runner.py", "_line_up_spectral_groups"): "scratch copies of group stacks",
    ("pipelines/stacking/post_processing/color_from_other_stack.py", "_run_starnet"): "scratch folder",
    ("pipelines/stacking/post_processing/color_from_other_stack.py", "write_color_preview"): "scratch folder",
    ("pipelines/stacking/post_processing/masked_stretch.py", "apply_masked_stretch_in_file"): "scratch",
    ("pipelines/stacking/post_processing/preview_cosmic_clarity.py", "*"): "Cosmic Clarity work folders",
    ("pipelines/stacking/post_processing/preview_graxpert.py", "*"): "GraXpert work folder",
    ("pipelines/stacking/post_processing/preview_sharpen.py", "*"): "StarNet and Siril work folder",
    ("pipelines/stacking/post_processing/sky_levelling.py", "level_sky_in_file"): "scratch picture",
    ("pipelines/stacking/post_processing/sky_plane.py", "subtract_sky_plane_in_file"): "scratch picture",
    ("pipelines/stacking/post_processing/stack_crop.py", "crop_file"): "raw only for a scratch copy",
    ("pipelines/stacking/post_processing/stack_preview.py", "_remove_stale_scratch_folders"): "scratch",
    ("pipelines/stacking/post_processing/stack_preview.py", "write_stack_preview"): "scratch folder",
    (
        "pipelines/stacking/post_processing/star_tone.py",
        "tone_stars_in_file",
    ): "scratch picture",
    ("pipelines/stacking/post_processing/star_width_match.py", "match_star_widths_in_file"): "scratch",
    ("pipelines/stacking/post_processing/sun_like_balance.py", "balance_sun_like_stars_in_file"): "scratch",
}


def _is_write_mode(mode: ast.expr | None) -> bool:
    """Say whether an `open` mode argument writes (or cannot be read).

    Returns
    -------
    writes : `bool`
        `False` with no mode or a reading mode.
    """
    if mode is None:
        return False
    if isinstance(mode, ast.Constant) and isinstance(mode.value, str):
        return bool(set("wax+") & set(mode.value))
    return True


def _open_mode(call: ast.Call, position: int) -> ast.expr | None:
    """Find the mode argument of an `open` call.

    Returns
    -------
    mode : `ast.expr` or `None`
        The argument at ``position`` or the ``mode`` keyword.
    """
    for keyword in call.keywords:
        if keyword.arg == "mode":
            return keyword.value
    return call.args[position] if len(call.args) > position else None


def _written_name(node: ast.AST, uses_pillow: bool) -> str | None:
    """Name the writing operation a syntax node stands for, if any.

    Returns
    -------
    name : `str` or `None`
        Such as ``"os.remove"`` or ``"open for writing"``.
    """
    if isinstance(node, ast.ImportFrom) and node.module in MODULE_WRITERS:
        found = [alias.name for alias in node.names if alias.name in MODULE_WRITERS[node.module]]
        return f"from {node.module} import {', '.join(found)}" if found else None
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
        if node.attr in MODULE_WRITERS.get(node.value.id, ()):
            return f"{node.value.id}.{node.attr}"
    if not isinstance(node, ast.Call):
        return None
    function = node.func
    if isinstance(function, ast.Name):
        if function.id == "open" and _is_write_mode(_open_mode(node, 1)):
            return "open for writing"
        return function.id if function.id in RAW_WRITER_FUNCTIONS else None
    if not isinstance(function, ast.Attribute):
        return None
    receiver = ast.unparse(function.value)
    if receiver in ("library_files", *MODULE_WRITERS):
        # The helpers are the allowed way; os and shutil are handled above.
        return None
    if function.attr == "open":
        # io.open and fits.open take the mode second, Path.open first.
        position = 1 if receiver in ("io", "fits", "gzip") else 0
        return f"{receiver}.open for writing" if _is_write_mode(_open_mode(node, position)) else None
    if function.attr in TEMPORARY_MAKERS:
        # Without ``dir`` the file goes to the system's temporary folder.
        return function.attr if any(keyword.arg == "dir" for keyword in node.keywords) else None
    if function.attr in WRITER_METHODS:
        return f".{function.attr}"
    if receiver in ("np", "numpy") and function.attr == "save":
        return "np.save"
    if uses_pillow and function.attr == "save":
        return "picture .save"
    if function.attr in ("replace", "rename") and len(node.args) == 1 and not node.keywords:
        # `Path.replace` and `Path.rename`; `str.replace` takes two values.
        return f"Path.{function.attr}"
    return None


def find_raw_writes(source: str) -> list[tuple[str, int, str]]:
    """List the writing operations in a module's source.

    Parameters
    ----------
    source : `str`
        The module's Python text.

    Returns
    -------
    writes : `list` [`tuple`]
        ``(function, line, operation)``; the function is the dotted name of
        the classes and functions around the line, or empty at module level.
    """
    tree = ast.parse(source)
    uses_pillow = any(isinstance(node, ast.ImportFrom) and node.module == "PIL" for node in ast.walk(tree))
    writes: list[tuple[str, int, str]] = []

    def visit(node: ast.AST, names: tuple[str, ...]) -> None:
        """Check a node and everything inside it."""
        operation = _written_name(node, uses_pillow)
        if operation is not None:
            writes.append((".".join(names), getattr(node, "lineno", 0), operation))
        for child in ast.iter_child_nodes(node):
            inner = names
            if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                inner = (*names, child.name)
            visit(child, inner)

    visit(tree, ())
    return writes


def test_raw_writes_stay_in_the_helpers_and_the_scratch_list() -> None:
    """A new direct write needs a helper, or a reason in `ALLOWED`."""
    used: set[tuple[str, str]] = set()
    unexpected: list[str] = []
    for path in sorted(PACKAGE_ROOT.rglob("*.py")):
        relative = path.relative_to(PACKAGE_ROOT)
        if {"test", "scripts"} & set(relative.parts) or relative.name == "conftest.py":
            continue
        module = relative.as_posix()
        if module == HELPER_MODULE:
            continue
        for function, line, operation in find_raw_writes(path.read_text(encoding="utf-8")):
            keys = [key for key in ((module, function), (module, "*")) if key in ALLOWED]
            if keys:
                used.add(keys[0])
            else:
                unexpected.append(f"{module}:{line} in {function or '<module>'}: {operation}")
    assert not unexpected, (
        "Write library files with astrometricslib.foundation.storage.library_files "
        "(scratch and cache code goes in ALLOWED):\n" + "\n".join(unexpected)
    )
    stale = sorted(set(ALLOWED) - used)
    assert not stale, f"These ALLOWED entries match no write any more: {stale}"


@pytest.mark.parametrize(
    "source",
    [
        "os.remove(path)",
        "copy = shutil.copy",
        "from shutil import move",
        "open(path, 'w')",
        "path.open('ab')",
        "fits.open(path, mode='update')",
        "hdu.writeto(path)",
        "write_image(path, data)",
        "tempfile.mkstemp(dir=folder)",
        "path.replace(other)",
        "from PIL import Image\nImage.new('L', (1, 1)).save(path)",
    ],
)
def test_the_scan_sees_writes(source: str) -> None:
    """The scan finds each way of writing that it claims to."""
    assert find_raw_writes(source)


@pytest.mark.parametrize(
    "source",
    [
        "open(path)",
        "open(path, 'rb')",
        "fits.open(path)",
        "text.replace('a', 'b')",
        "library_files.move(a, b)",
    ],
)
def test_the_scan_ignores_reads(source: str) -> None:
    """Reading and the helpers themselves are not writes."""
    assert not find_raw_writes(source)
