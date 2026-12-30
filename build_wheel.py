"""Build the PyIndi wheel with the Visual C++ compiler."""

import os
import pathlib
import subprocess
import sys

source = pathlib.Path("pyindi-client").resolve()
vcpkg = pathlib.Path(os.environ["VCPKG_INSTALLATION_ROOT"]) / "installed" / "x64-windows-static-md"
headers = next((source / "indi-install").rglob("baseclient.h")).parent
library = next((source / "indi-install").rglob("indiclient*.lib"))
zlib = next(p for p in (vcpkg / "lib").glob("z*.lib") if p.stem in {"zlib", "zlibstatic", "zs", "z"})
relative = headers.relative_to(source).as_posix()
print("headers", headers, "library", library, "zlib", zlib)
(source / "setup.cfg").write_text(
    f"[build_ext]\ninclude_dirs = {relative}\nlibraries = {library.stem} {zlib.stem} ws2_32 advapi32\n"
    f"swig_opts = -I{relative}\n"
)
environment = os.environ | {
    "CL": "/std:c++17 /EHsc /DNOMINMAX /D_CRT_SECURE_NO_WARNINGS",
    "LIB": f"{library.parent};{zlib.parent};{os.environ['LIB']}",
    "INCLUDE": f"{headers.parent};{vcpkg / 'include'};{os.environ['INCLUDE']}",
    "DISTUTILS_USE_SDK": "1",
    "MSSdk": "1",
}
sys.exit(
    subprocess.call([sys.executable, "-m", "build", "--wheel", "--no-isolation"], cwd=source, env=environment)
)
