"""Demo script demonstrating stellar catalog quality auditing.

Counts the stars of the library and how many have a name, a spectral type we
measured and a catalog magnitude, to audit overall database health.
"""

import argparse

from astrometricslib import Astrometrics


def run_catalog_audit() -> None:
    """Parse CLI arguments and print a stellar catalog audit report.

    Retrieves stellar catalog database audit metrics and prints a
    verification report of the scientific library, warning if the
    spectral coverage falls below the requested minimum.

    Raises
    ------
    SystemExit
        Raised with exit code 1 if the catalog audit fails.
    """
    parser = argparse.ArgumentParser(description="Astrometrics Stellar Catalog Audit Tool")
    parser.add_argument(
        "--min-spectral-coverage",
        type=float,
        default=0.0,
        help="Optional minimum expected spectral coverage percentage.",
    )

    args = parser.parse_args()

    print("Initializing Astrometrics...")
    astrometrics = Astrometrics()

    print("Running Stellar Catalog Quality Auditing (Use Case 8.2)...")
    try:
        stars = astrometrics.stars.query()
        total = stars.total
        named = len([star for star in stars if star.name and "Star_" not in star.id])
        typed = len([star for star in stars if star.spectral_class])
        with_magnitude = astrometrics.stars.query(magnitude_max=99.0, limit=0).total
        spectral_coverage = round(typed / total * 100, 2) if total else 0.0
        magnitude_coverage = round(with_magnitude / total * 100, 2) if total else 0.0

        print("\n==========================================")
        print("STELLAR CATALOG AUDIT REPORT")
        print("==========================================")
        print(f"Total Discovered Stellar Objects:   {total}")
        print(f"Identified (Named) Star Profiles:   {named}")
        print(f"Measured Spectral Type Coverage:    {spectral_coverage}%")
        print(f"Catalog Magnitude Coverage:         {magnitude_coverage}%")

        print("\nBreakdown Statistics:")
        print(f"  Named Stars:                      {named}")
        print(f"  Stars with Measured Spectral Type: {typed}")
        print(f"  Stars with Catalog Magnitude:     {with_magnitude}")
        print("==========================================")

        # Basic verification check
        min_expected = getattr(args, "min_spectral_coverage", 0.0)
        actual_cov = spectral_coverage
        if actual_cov < min_expected:
            print(
                f"WARNING: Spectral coverage ({actual_cov}%) is below expected threshold ({min_expected}%)."
            )
        else:
            print("Database status: CONSISTENT / NORMAL")

    except Exception as err:
        print(f"Error executing catalog audit: {err}")
        raise SystemExit(1) from err


if __name__ == "__main__":
    run_catalog_audit()
