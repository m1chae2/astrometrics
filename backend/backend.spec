# -*- mode: python ; coding: utf-8 -*-
# PyInstaller recipe that bundles the backend as one program, dist/backend/backend.
# build/linux/build_astrometrics.sh and build/windows/build_astrometrics.ps1 run it
# from the repository root with an environment that uv.lock defines. PyInstaller
# resolves relative paths in a spec from the spec's own folder (SPECPATH), so
# every path below starts at ROOT.

import os

from PyInstaller.utils.hooks import collect_data_files, collect_submodules, copy_metadata

# specutils reads and writes spectra through asdf (a file format with
# extensions that asdf finds through the entry points of installed packages),
# so the bundle keeps each package's metadata and its schema files. Without
# the metadata asdf finds no extension at run time (#239).
SPECTRUM_PACKAGES = [
    'specutils',
    'asdf',
    'asdf_astropy',
    'asdf_standard',
    'asdf_transform_schemas',
    'asdf_coordinates_schemas',
    'asdf_wcs_schemas',
    'gwcs',
    'dust_extinction',
]
SPECTRUM_PACKAGE_FILES = []
for package_name in SPECTRUM_PACKAGES:
    SPECTRUM_PACKAGE_FILES += copy_metadata(package_name) + collect_data_files(package_name)


# asdf imports its extensions by name from entry points (for example
# asdf_astropy.integration and gwcs.extension), which PyInstaller cannot see
# in the code, so every submodule of these packages is listed as a hidden import.
SPECTRUM_HIDDEN_IMPORTS = []
for package_name in ('asdf', 'asdf_astropy', 'gwcs', 'specutils.io.asdf'):
    SPECTRUM_HIDDEN_IMPORTS += collect_submodules(package_name)

ROOT = os.path.dirname(SPECPATH)

a = Analysis(
    [os.path.join(ROOT, 'backend', 'main_backend.py')],
    pathex=[ROOT],  # so that 'backend', 'astrometricslib' and 'wayfindinglib' are found
    binaries=[],
    datas=[
        # Ship the tracked template, not a real astrometrics.config.toml: the
        # latter is gitignored (machine-specific frames_path plus an
        # astrometry.net API key), so referencing it fails the build on a
        # clean checkout and would bake a personal key into the binary. This
        # path had also been stale -- it named backend/, where no config has
        # ever lived.
        # The frozen app finds no astrometrics.config.toml next to itself and
        # so falls back to AppConfiguration._populate_defaults(); the
        # template travels alongside as the reference to copy from.
        (os.path.join(ROOT, 'astrometricslib', 'astrometrics.config.example.toml'), '.'),
        # Data files the code reads from its own folders (Path(__file__)), kept at the
        # same place inside the bundle: the spectroscopy reference spectra and
        # calibrations, the Planetarium's bright-star catalog and constellation lines, and
        # the scripts that set up the telescope computer.
        (os.path.join(ROOT, 'astrometricslib', 'pipelines', 'spectroscopy', 'data'),
         os.path.join('astrometricslib', 'pipelines', 'spectroscopy', 'data')),
        (os.path.join(ROOT, 'wayfindinglib', 'drivers', 'catalog', 'bright_star_catalog.sqlite'),
         os.path.join('wayfindinglib', 'drivers', 'catalog')),
        (os.path.join(ROOT, 'wayfindinglib', 'drivers', 'health_recorder.sh'),
         os.path.join('wayfindinglib', 'drivers')),
        (os.path.join(ROOT, 'wayfindinglib', 'drivers', 'telescope_setup'),
         os.path.join('wayfindinglib', 'drivers', 'telescope_setup')),
        (os.path.join(ROOT, 'backend', 'services', 'data', 'constellation_lines.json'),
         os.path.join('backend', 'services', 'data')),
    ] + collect_data_files('astroquery') + collect_data_files('photutils') +
        collect_data_files('astropy') + collect_data_files('scipy') +
        SPECTRUM_PACKAGE_FILES,
    hiddenimports=[
        'uvicorn.logging',
        'uvicorn.loops',
        'uvicorn.loops.auto',
        'uvicorn.protocols',
        'uvicorn.protocols.http',
        'uvicorn.protocols.http.auto',
        'uvicorn.protocols.websockets',
        'uvicorn.protocols.websockets.auto',
        'uvicorn.lifespan',
        'uvicorn.lifespan.on',
        'wayfindinglib.drivers.simulators.indi_simulator',

        'photutils.geometry.core',
        'specutils',
        'dust_extinction',
        'dust_extinction.parameter_averages',
    ] + SPECTRUM_HIDDEN_IMPORTS + [
        'email',
        'pydoc',
        'http.server',
        'xmlrpc.server'
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
pyz = PYZ(a.pure)

# A second small program in the same folder. The build scripts run it to
# prove that the spectrum packages work inside the bundle (it cannot be
# checked by starting the backend, which imports them lazily).
check_analysis = Analysis(
    [os.path.join(ROOT, 'build', 'packaging', 'bundle_check.py')],
    pathex=[ROOT],
    binaries=[],
    datas=SPECTRUM_PACKAGE_FILES + collect_data_files('astropy'),
    hiddenimports=['specutils', 'dust_extinction', 'dust_extinction.parameter_averages'] +
                  SPECTRUM_HIDDEN_IMPORTS,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
check_pyz = PYZ(check_analysis.pure)
check_exe = EXE(
    check_pyz,
    check_analysis.scripts,
    [],
    exclude_binaries=True,
    name='bundle_check',
    debug=False,
    strip=False,
    upx=True,
    console=True,
)

# On Windows a third program starts the backend, or the simulator in WSL
# (simulator/windows_launch.py). Its own fallback, a backend with no telescope,
# is imported only when it is needed, so PyInstaller must be told of it.
launcher_parts = []
if os.name == 'nt':
    launcher_analysis = Analysis(
        [os.path.join(ROOT, 'simulator', 'windows_launch.py')],
        pathex=[ROOT],
        binaries=[],
        datas=collect_data_files('astropy') + collect_data_files('simulator'),
        hiddenimports=['simulator.launch'],
        hookspath=[],
        hooksconfig={},
        runtime_hooks=[],
        excludes=[],
        noarchive=False,
    )
    launcher_exe = EXE(
        PYZ(launcher_analysis.pure),
        launcher_analysis.scripts,
        [],
        exclude_binaries=True,
        name='launcher',
        debug=False,
        strip=False,
        upx=True,
        console=True,
    )
    launcher_parts = [launcher_exe, launcher_analysis.binaries, launcher_analysis.datas]

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='backend',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=True, # Keep console for now to see logs
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    check_exe,
    check_analysis.binaries,
    check_analysis.datas,
    *launcher_parts,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='backend',
)
