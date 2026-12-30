"""Purpose: Prove that lazily loaded packages work inside the built backend.

Description: PyInstaller builds this file as a second small program next to
the backend (see ``backend/backend.spec``). The build scripts run it after
the build. It builds a one-line spectrum with specutils, finds the asdf
extensions that specutils needs (asdf finds them through package metadata,
which a bundle can lose), and evaluates the CCM89 dust extinction law from
dust_extinction. It exits with status 0 and prints ``bundle check ok`` when
all of that works, and with status 1 and the reason when it does not.

With ``--telescope`` it also checks that PyIndi, which talks to the telescope,
is in the bundle. Without it the app would silently never connect.
"""

import sys


def run_checks() -> None:
    """Import and use specutils, asdf and dust_extinction.

    Raises
    ------
    RuntimeError
        If the asdf extensions that astropy needs were not found.
    """
    import asdf
    import astropy.units as u
    import numpy as np
    from dust_extinction.parameter_averages import CCM89
    from specutils import Spectrum

    spectrum = Spectrum(
        spectral_axis=np.array([4000.0, 5000.0, 6000.0]) * u.AA,
        flux=np.array([1.0, 2.0, 3.0]) * u.Jy,
    )
    extinction = CCM89(Rv=3.1)(spectrum.spectral_axis.to(u.micron))
    if not np.all(np.isfinite(extinction)):
        message = "CCM89 gave a non-finite extinction."
        raise RuntimeError(message)
    extension_names = [str(extension.extension_uri) for extension in asdf.get_config().extensions]
    if not any("astropy" in name for name in extension_names):
        message = "asdf found no astropy extension: package metadata is missing from the bundle."
        raise RuntimeError(message)


def check_telescope_connection() -> None:
    """Load PyIndi and make a client that connects to nothing.

    Raises
    ------
    RuntimeError
        If the client says it is connected to a server.
    """
    import PyIndi

    if PyIndi.BaseClient().isServerConnected():
        message = "PyIndi reports a server, but none was named."
        raise RuntimeError(message)


def main() -> int:
    """Run the checks and report.

    Returns
    -------
    status : `int`
        0 when every check passed, else 1.
    """
    try:
        run_checks()
        if "--telescope" in sys.argv:
            check_telescope_connection()
    except (ImportError, RuntimeError, ValueError, OSError) as error:
        print(f"bundle check failed: {error!r}")
        return 1
    print("bundle check ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
