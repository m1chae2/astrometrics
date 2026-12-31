"""Purpose: Name each outside service and state how fast it may be asked.

Description: Every question to a computer outside this one goes through the
gateway in this folder. This file holds the one table of those services. Each
`OutsideService` lists the host names it answers on, how many requests per
second one host may be sent, how long to wait for an answer, and how the
gateway backs off after trouble. The values are design estimates, and are
chosen below the figures the services publish, where they publish one.

Published policies, as far as they are known:

- SIMBAD (CDS Strasbourg, and its Harvard mirror): the SIMBAD documentation
  says that a client sending more than about 6 queries per second can be
  blacklisted. The limit here is 4 per second per host.
- VizieR (the same two CDS hosts): CDS runs one fair-use policy for its query
  services, so VizieR gets the same 4 per second. The VizieR page itself was
  not read for this value.
- ESA Gaia archive: no requests-per-second figure is published. The archive
  limits job size and run time instead. One request per second is a
  conservative estimate.
- SkyBoT (IMCCE), the Astrometry.net web service, the Open-Meteo forecast and
  file downloads: no figure
  is published; one request per second per host.
- STScI's public copy of Gaia on Amazon S3: Amazon publishes 5,500 reads a
  second for one folder. The limit here is 20 per second.
- The CDS TAP server that Siril asks for Gaia stars in a color calibration
  (``tapvizier.u-strasbg.fr``): the program only opens a connection to it, to
  learn whether Siril would wait for it, so the default figure applies. It is
  a separate service from VizieR: it is a different host name from the two
  VizieR hosts above, and pauses are kept for each host.

The numbers are plain constants, not tuned parameters: they limit how the
program behaves toward other people's servers, and they never change a result.
"""

from dataclasses import dataclass

from astrometricslib.foundation.config import SIMBAD_SERVER_CHOICES, VIZIER_SERVER_CHOICES

# Requests per second one SIMBAD or VizieR host may be sent. The published
# blacklisting threshold is about 6 per second; 4 leaves a margin for the
# extra request pyvo sends when it first reads a service's capabilities.
CDS_REQUESTS_PER_SECOND = 4.0

# Requests per second for every service with no published figure.
DEFAULT_REQUESTS_PER_SECOND = 1.0

# A service that fails is not asked again in the same run (see
# `foundation.service_run`), so no pause is needed after trouble. A server
# that says it was asked too often (429) is left alone by every run for the
# time it names in Retry-After, or for this long when it names none.
RATE_LIMIT_PAUSE_SECONDS = 60.0
# The longest Retry-After the gateway honors, in seconds. A longer request is
# cut to this, so a wrong header cannot silence a service for a day.
RETRY_AFTER_CAP_SECONDS = 3600.0

# How long one try waits for an answer, in seconds. There is one try, so the
# limit is what a silent server costs a run. Names and tables of listed stars
# are small answers; a question about a whole area of sky takes the server
# longer to build. requests applies no timeout of its own, so without one a
# stalled connection blocks the calling run forever.
SIMBAD_TIMEOUT_SECONDS = 10.0
SIMBAD_REGION_TIMEOUT_SECONDS = 30.0
# VizieR is only asked about areas of sky.
VIZIER_TIMEOUT_SECONDS = 30.0
ESA_TIMEOUT_SECONDS = 10.0
ESA_AREA_TIMEOUT_SECONDS = 30.0
SKYBOT_TIMEOUT_SECONDS = 30.0
# A solve on Astrometry.net's servers can run for minutes.
ASTROMETRY_NET_TIMEOUT_SECONDS = 300.0
DOWNLOAD_TIMEOUT_SECONDS = 60.0
# The download of the local Gaia catalog reads many small byte ranges from
# STScI's public copy on Amazon S3. Amazon publishes a limit of 5,500 reads
# a second for one folder, so 20 a second is far below it.
GAIA_CATALOG_COPY_REQUESTS_PER_SECOND = 20.0
GAIA_CATALOG_COPY_TIMEOUT_SECONDS = 60.0
# The cloud forecast is a small answer that only fills a panel, so a slow
# server is given up on quickly.
OPEN_METEO_TIMEOUT_SECONDS = 5.0
# Siril waited 2 min 24 s on this server when it did not answer (measured
# 2026-11-23), and held the one Siril slot meanwhile. A server that answers
# does so within a second, so a few seconds are enough to call it down.
SIRIL_GAIA_CATALOG_TIMEOUT_SECONDS = 5.0


@dataclass(frozen=True)
class OutsideService:
    """One outside service and the rules for asking it.

    Attributes
    ----------
    name : `str`
        The name used in messages and counters, such as ``"SIMBAD"``.
    hosts : `tuple` [`str`]
        The host names that serve it. They are one service: only one of them
        is asked, the preferred one. Rate limits and pauses are kept for each
        host.
    requests_per_second : `float`
        The most requests one host is sent each second.
    timeout_seconds : `float`
        How long one request may take.
    silent_after_failure : `bool`
        `True` (default) asks a service that failed no more in the same run.
        A download the user started is `False`: it carries on by itself.
    """

    name: str
    hosts: tuple[str, ...]
    requests_per_second: float = DEFAULT_REQUESTS_PER_SECOND
    timeout_seconds: float = 30.0
    silent_after_failure: bool = True


SIMBAD = OutsideService(
    "SIMBAD",
    SIMBAD_SERVER_CHOICES,
    CDS_REQUESTS_PER_SECOND,
    SIMBAD_TIMEOUT_SECONDS,
)
VIZIER = OutsideService("VizieR", VIZIER_SERVER_CHOICES, CDS_REQUESTS_PER_SECOND, VIZIER_TIMEOUT_SECONDS)
ESA_GAIA = OutsideService("ESA Gaia archive", ("gea.esac.esa.int",), timeout_seconds=ESA_TIMEOUT_SECONDS)
SKYBOT = OutsideService("SkyBoT", ("vo.imcce.fr",), timeout_seconds=SKYBOT_TIMEOUT_SECONDS)
ASTROMETRY_NET = OutsideService(
    "Astrometry.net", ("nova.astrometry.net",), timeout_seconds=ASTROMETRY_NET_TIMEOUT_SECONDS
)
DOWNLOADS = OutsideService(
    "Downloads", ("downloads",), timeout_seconds=DOWNLOAD_TIMEOUT_SECONDS, silent_after_failure=False
)
GAIA_CATALOG_COPY = OutsideService(
    "STScI Gaia copy",
    ("stpubdata.s3.amazonaws.com",),
    GAIA_CATALOG_COPY_REQUESTS_PER_SECOND,
    GAIA_CATALOG_COPY_TIMEOUT_SECONDS,
    silent_after_failure=False,
)
OPEN_METEO = OutsideService("Open-Meteo", ("api.open-meteo.com",), timeout_seconds=OPEN_METEO_TIMEOUT_SECONDS)
SIRIL_GAIA_CATALOG = OutsideService(
    "Siril Gaia catalog",
    ("tapvizier.u-strasbg.fr",),
    timeout_seconds=SIRIL_GAIA_CATALOG_TIMEOUT_SECONDS,
)

#: Every service by name.
SERVICES: dict[str, OutsideService] = {
    service.name: service
    for service in (
        SIMBAD,
        VIZIER,
        ESA_GAIA,
        SKYBOT,
        ASTROMETRY_NET,
        DOWNLOADS,
        GAIA_CATALOG_COPY,
        SIRIL_GAIA_CATALOG,
        OPEN_METEO,
    )
}
