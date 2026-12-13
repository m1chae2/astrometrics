"""Build the compiled spectrum trail fit, `_extractor_c`, on any system.

The spectrum extractor fits a bell curve (a Gaussian) to the trail's
cross-section with C code in `_extractor_c.c`. There is no Python fallback,
so the module must be built before spectra can be extracted. The Linux and
Windows setup scripts (`build/linux/setup_venv.sh`, `setup_windows.ps1`) and
the Windows CI job all build it with this script. It needs a C compiler:
Microsoft's Visual C++ Build Tools on Windows, gcc on Linux.

Usage:
    python build/packaging/build_extractor_c.py [--output-dir DIR]

By default the result (`_extractor_c.pyd` on Windows, `_extractor_c.so` on
Linux, with the interpreter's extension suffix) is written next to the C
source, where `spectrum_extractor.py` imports it. `--output-dir` writes it
somewhere else instead, for testing.
"""

import argparse
import sys
import tempfile
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[2]
SOURCE_PATH = (
    ROOT_DIR / "astrometricslib" / "pipelines" / "spectroscopy" / "pre_processing" / "_extractor_c.c"
)


def build(output_dir: Path) -> Path:
    """Compile `_extractor_c.c` and return the path of the built module.

    Parameters
    ----------
    output_dir : `pathlib.Path`
        The folder that receives the built module.

    Returns
    -------
    module_path : `pathlib.Path`
        The built extension module file.

    Raises
    ------
    RuntimeError
        When the source is missing, a build tool is missing, or the compile
        fails.
    """
    if not SOURCE_PATH.is_file():
        raise RuntimeError(f"The C source was not found: {SOURCE_PATH}")
    try:
        import numpy
        from setuptools import Extension, setup
    except ImportError as error:
        raise RuntimeError(
            f"A build tool is missing ({error}). Run build/linux/setup_venv.sh (Linux) or "
            "build/windows/setup_windows.ps1 (Windows), which install them."
        ) from error

    output_dir.mkdir(parents=True, exist_ok=True)
    optimize_flag = "/O2" if sys.platform == "win32" else "-O3"
    extension = Extension(
        "_extractor_c",
        sources=[str(SOURCE_PATH)],
        include_dirs=[numpy.get_include()],
        extra_compile_args=[optimize_flag],
    )
    with tempfile.TemporaryDirectory() as temporary_directory:
        try:
            setup(
                name="_extractor_c",
                ext_modules=[extension],
                py_modules=[],
                script_args=[
                    "build_ext",
                    "--build-lib",
                    str(output_dir),
                    "--build-temp",
                    temporary_directory,
                ],
            )
        except (SystemExit, Exception) as error:
            raise RuntimeError(f"Compiling _extractor_c.c failed: {error}") from error

    built = sorted(output_dir.glob("_extractor_c*.so")) + sorted(output_dir.glob("_extractor_c*.pyd"))
    if not built:
        raise RuntimeError(f"The compile finished but no module was written to {output_dir}")
    return built[0]


def main() -> int:
    """Run the build from the command line.

    Returns
    -------
    exit_code : `int`
        0 when the module was built, 1 when it was not.
    """
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=SOURCE_PATH.parent,
        help="Folder for the built module (default: next to the C source).",
    )
    arguments = parser.parse_args()
    try:
        module_path = build(arguments.output_dir)
    except RuntimeError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        print(
            "The spectrum fit needs this module. Windows needs the Visual Studio Build Tools "
            "(the 'Desktop development with C++' workload); Linux needs gcc and python3-dev.",
            file=sys.stderr,
        )
        return 1
    print(f"Built {module_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
