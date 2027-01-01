"""Build PyIndi for Windows and install it, so the app can reach a telescope.

PyIndi (the package ``pyindi-client``) is the Python binding to INDI's C++
client. On Linux it is built against the system's INDI library when it is
installed. Windows has no such library and PyPI has no Windows build, so this
script builds the client part of INDI first and then the same PyIndi version
that ``uv.lock`` pins for Linux. INDI's servers and drivers are not built:
they run on the telescope's computer.

`build/windows/setup_windows.ps1`, `build/windows/build_astrometrics.ps1` and
the Windows CI jobs run it. It needs Microsoft's Visual C++ Build Tools and
the ``build`` group of ``pyproject.toml`` (CMake, SWIG and setuptools).

Usage:
    python build/packaging/build_pyindi.py

The built package is kept in ``out/pyindi`` under a name made from every
version that went into it, so a second run only installs it.
"""

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import tarfile
import tomllib
import urllib.request
from pathlib import Path
from typing import NamedTuple

ROOT_DIR = Path(__file__).resolve().parents[2]
OUTPUT_DIR = ROOT_DIR / "out" / "pyindi"


class Source(NamedTuple):
    """A source archive and the checksum it must have."""

    url: str
    sha256: str


#: INDI, the version of its Ubuntu packages that Linux uses.
INDI = Source(
    "https://github.com/indilib/indi/archive/refs/tags/v2.2.6.1.tar.gz",
    "d256c88cf0fb8e44d378fe29adbc994444759b93d1c2ce3543fb9aece92b0ebc",
)
#: The compression library that INDI's client uses for pictures.
ZLIB = Source(
    "https://github.com/madler/zlib/releases/download/v1.3.1/zlib-1.3.1.tar.gz",
    "9a93b2b7dfdac77ceba5a558a580e74667dd6fede4585b91eefb60f03b72df23",
)


def pyindi_source() -> Source:
    """Read which PyIndi to build from ``uv.lock``.

    Returns
    -------
    source : `Source`
        The source archive that Linux builds too.

    Raises
    ------
    RuntimeError
        If ``uv.lock`` does not name it.
    """
    lock = tomllib.loads((ROOT_DIR / "uv.lock").read_text(encoding="utf-8"))
    for package in lock["package"]:
        if package["name"] == "pyindi-client":
            return Source(package["sdist"]["url"], package["sdist"]["hash"].removeprefix("sha256:"))
    raise RuntimeError("uv.lock names no pyindi-client.")


def build_key(sources: list[Source]) -> str:
    """Name a build by everything that went into it.

    Parameters
    ----------
    sources : `list` [`Source`]
        The source archives.

    Returns
    -------
    key : `str`
        It changes with a source, this script or the Python version.
    """
    parts = [source.sha256 for source in sources]
    # Git may have written this file with either kind of line ending.
    parts.append(Path(__file__).read_text(encoding="utf-8"))
    parts.append(sys.implementation.cache_tag or sys.version)
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()[:16]


def fetch(source: Source, folder: Path) -> Path:
    """Download an archive, check it and unpack it.

    Parameters
    ----------
    source : `Source`
        The archive.
    folder : `pathlib.Path`
        A new folder for its content.

    Returns
    -------
    path : `pathlib.Path`
        The archive's own top folder.

    Raises
    ------
    RuntimeError
        If the checksum is wrong.
    """
    with urllib.request.urlopen(source.url, timeout=120) as answer:
        content = answer.read()
    if hashlib.sha256(content).hexdigest() != source.sha256:
        raise RuntimeError(f"The checksum of {source.url} is wrong, so it is not used.")
    folder.mkdir(parents=True)
    archive = folder / "source.tar.gz"
    archive.write_bytes(content)
    with tarfile.open(archive) as opened:
        opened.extractall(folder, filter="data")
    return next(path for path in folder.iterdir() if path.is_dir())


def cmake_install(source: Path, prefix: Path, *options: str) -> None:
    """Build a C++ project and copy the result into a folder.

    Parameters
    ----------
    source : `pathlib.Path`
        The project.
    prefix : `pathlib.Path`
        Where its headers and libraries go.
    *options : `str`
        More options for CMake.
    """
    build_folder = source.parent / "build"
    cmake = str(Path(sys.executable).with_name("cmake.exe"))
    subprocess.run(
        [cmake, "-S", source, "-B", build_folder, f"-DCMAKE_INSTALL_PREFIX={prefix.as_posix()}", *options],
        check=True,
    )
    subprocess.run([cmake, "--build", build_folder, "--config", "Release", "--parallel"], check=True)
    subprocess.run([cmake, "--install", build_folder, "--config", "Release"], check=True)


def build_wheel(sources: list[Source], work: Path) -> Path:
    """Build INDI's client and then PyIndi.

    Parameters
    ----------
    sources : `list` [`Source`]
        INDI, zlib and PyIndi.
    work : `pathlib.Path`
        An empty folder to work in.

    Returns
    -------
    wheel : `pathlib.Path`
        The package, ready to install. It needs no other library.
    """
    indi, zlib, pyindi = (fetch(source, work / str(number)) for number, source in enumerate(sources))
    prefix = pyindi / "libraries"
    cmake_install(zlib, prefix, "-DZLIB_BUILD_EXAMPLES=OFF")
    static_zlib = prefix / "lib" / "zlibstatic.lib"
    cmake_install(
        indi,
        prefix,
        "-DINDI_BUILD_SERVER=OFF",
        "-DINDI_BUILD_DRIVERS=OFF",
        "-DINDI_BUILD_EXAMPLES=OFF",
        "-DINDI_BUILD_XISF=OFF",
        "-DINDI_BUILD_SHARED=OFF",
        "-DINDI_BUILD_STATIC=ON",
        f"-DZLIB_INCLUDE_DIR={(prefix / 'include').as_posix()}",
        f"-DZLIB_LIBRARY={static_zlib.as_posix()}",
    )
    # PyIndi's own settings name the folders of a Linux system.
    (pyindi / "setup.cfg").write_text(
        "[build_ext]\n"
        "include_dirs = libraries/include/libindi\n"
        "library_dirs = libraries/lib\n"
        "libraries = indiclient zlibstatic ws2_32 advapi32\n"
        "swig_opts = -Ilibraries/include/libindi\n",
        encoding="utf-8",
    )
    environment = {
        **os.environ,
        # The swig program is in the same folder as this Python.
        "PATH": os.pathsep.join([str(Path(sys.executable).parent), os.environ["PATH"]]),
        # Options for the Visual C++ compiler, which reads them from here.
        "CL": "/std:c++17 /EHsc /DNOMINMAX",
    }
    subprocess.run([sys.executable, "setup.py", "bdist_wheel"], cwd=pyindi, env=environment, check=True)
    return next((pyindi / "dist").glob("*.whl"))


def built_wheel() -> Path:
    """Give the built package, building it only when there is none.

    Returns
    -------
    wheel : `pathlib.Path`
        The package in ``out/pyindi``.
    """
    sources = [INDI, ZLIB, pyindi_source()]
    folder = OUTPUT_DIR / build_key(sources)
    if wheels := list(folder.glob("*.whl")):
        print(f"PyIndi was built before: {wheels[0]}")
        return wheels[0]
    work = OUTPUT_DIR / "work"
    if work.exists():
        shutil.rmtree(work)
    wheel = build_wheel(sources, work)
    folder.mkdir(parents=True, exist_ok=True)
    kept = Path(shutil.copy2(wheel, folder))
    shutil.rmtree(work, ignore_errors=True)
    return kept


def install(wheel: Path) -> None:
    """Install the package into this Python and check that it loads.

    Parameters
    ----------
    wheel : `pathlib.Path`
        The package. The packages it names are left out: ``dbus-python``
        exists only on Linux, and PyIndi itself imports none of them.
    """
    uv = os.environ.get("UV") or shutil.which("uv") or str(Path.home() / ".local" / "bin" / "uv.exe")
    command = [uv, "pip", "install", "--python", sys.executable, "--no-deps", "--reinstall", str(wheel)]
    subprocess.run(command, check=True)
    subprocess.run([sys.executable, "-c", "import PyIndi; PyIndi.BaseClient()"], check=True)


def main() -> int:
    """Build and install PyIndi.

    Returns
    -------
    status : `int`
        0 when PyIndi is installed, else 1.
    """
    argparse.ArgumentParser(description="Build PyIndi for Windows and install it.").parse_args()
    if sys.platform != "win32":
        print("On Linux, install PyIndi with: uv pip install pyindi-client", file=sys.stderr)
        return 1
    try:
        install(built_wheel())
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        print(f"PyIndi could not be built: {error}", file=sys.stderr)
        return 1
    print("PyIndi is installed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
