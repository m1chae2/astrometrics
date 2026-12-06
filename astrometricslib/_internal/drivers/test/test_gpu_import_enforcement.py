"""Purpose: Prove that only the GPU probe imports CuPy.

Description: CuPy is optional. `build/linux/setup_venv.sh` installs it only on
a machine with an NVIDIA card, so a module that imported it by itself would
fail to load everywhere else. `astrometricslib/_internal/drivers/gpu.py` is the
one place that imports it, with the `HAS_CUPY` pattern, and kernel code gets
the module from it. This test reads every non-test source file of the
libraries, the backend, the MCP servers and the simulator, and fails when any
other file imports `cupy`. (The import-linter cannot check this: it refuses to
run when a package it is told about is not installed, and CuPy is not.)
"""

import ast
from pathlib import Path

REPOSITORY = Path(__file__).resolve().parents[4]
SCANNED_FOLDERS = ("astrometricslib", "wayfindinglib", "backend", "mcp_servers", "simulator")
PROBE = REPOSITORY / "astrometricslib" / "_internal" / "drivers" / "gpu.py"


def imports_cupy(source: str) -> bool:
    """Say whether some source text imports `cupy`, anywhere in the file.

    Parameters
    ----------
    source : `str`
        Python source.

    Returns
    -------
    found : `bool`
        `True` for ``import cupy``, ``import cupy.x`` and
        ``from cupy... import``, including imports inside functions.
    """
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            if any(alias.name == "cupy" or alias.name.startswith("cupy.") for alias in node.names):
                return True
        elif isinstance(node, ast.ImportFrom) and node.module:
            if node.module == "cupy" or node.module.startswith("cupy."):
                return True
    return False


def test_the_checker_sees_every_form_of_import() -> None:
    """The scanner finds every form of import and ignores other names."""
    assert imports_cupy("import cupy")
    assert imports_cupy("import cupy.cuda")
    assert imports_cupy("from cupy.cuda import runtime")
    assert imports_cupy("def f():\n    import cupy as cp\n")
    assert not imports_cupy("import cupyx_like\nfrom numpy import cupy_name")


def test_only_the_gpu_probe_imports_cupy() -> None:
    """No source file but the probe imports CuPy."""
    offenders = []
    for folder in SCANNED_FOLDERS:
        for path in sorted((REPOSITORY / folder).rglob("*.py")):
            relative = path.relative_to(REPOSITORY)
            if "test" in relative.parts or ".venv" in relative.parts or path == PROBE:
                continue
            if imports_cupy(path.read_text(encoding="utf-8")):
                offenders.append(str(relative))

    assert not offenders, f"Only {PROBE.name} may import cupy, but these do: {offenders}"
    assert imports_cupy(PROBE.read_text(encoding="utf-8"))
