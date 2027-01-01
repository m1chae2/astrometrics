"""Purpose: The gateway to every outside service the libraries ask.

Description: SIMBAD, VizieR, the ESA Gaia archive, SkyBoT,
Astrometry.net, file downloads, the Open-Meteo forecast and the server Siril
asks for Gaia stars are asked only through this package. It applies one rate
limit per host across
processes, backs a host off after 429, 503, a timeout or repeated
refusals, picks and falls back between a service's servers, and counts what
happened for the run. A run may also give a service a total time budget. The
rules are in ``gateway.py``. No module outside this package may import a
network client: an import-linter contract and a test check it.

To add a service, add its row to ``services.py`` and build its client in
``clients.py``.
"""

from astrometricslib._internal.drivers.outside_services.clients import (
    AstrometryNetSolver,
    GaiaArchive,
    check_siril_gaia_catalog_server,
    gaia_archive_query,
    get_cloud_cover,
    get_gaia_archive,
    open_download,
    read_gaia_catalog_copy,
    simbad_query_object,
    simbad_query_region,
    simbad_query_tap,
    skybot_cone_search,
    vizier_query_region,
)
from astrometricslib._internal.drivers.outside_services.failures import (
    DROPPED_CONNECTION_ERRORS,
    HTTP_PROTOCOL_ERRORS,
    Failure,
    FailureKind,
    NotATableError,
    ServiceBudgetSpentError,
    ServicePausedError,
    ServiceSilencedError,
    ServiceTimeoutError,
    classify_failure,
)
from astrometricslib._internal.drivers.outside_services.gateway import (
    ServiceEvent,
    budget_seconds_left,
    call_service,
    merge_identical_requests,
    record_service_events,
    run_with_deadline,
    run_within_budget,
    service_is_silent,
    service_time_budget,
)
from astrometricslib._internal.drivers.outside_services.services import (
    ASTROMETRY_NET,
    DOWNLOADS,
    ESA_AREA_TIMEOUT_SECONDS,
    ESA_GAIA,
    GAIA_CATALOG_COPY,
    OPEN_METEO,
    SERVICES,
    SIMBAD,
    SIRIL_GAIA_CATALOG,
    SKYBOT,
    VIZIER,
    OutsideService,
)

__all__ = [
    "ASTROMETRY_NET",
    "DOWNLOADS",
    "DROPPED_CONNECTION_ERRORS",
    "ESA_AREA_TIMEOUT_SECONDS",
    "ESA_GAIA",
    "GAIA_CATALOG_COPY",
    "HTTP_PROTOCOL_ERRORS",
    "OPEN_METEO",
    "SERVICES",
    "SIMBAD",
    "SIRIL_GAIA_CATALOG",
    "SKYBOT",
    "VIZIER",
    "AstrometryNetSolver",
    "Failure",
    "FailureKind",
    "GaiaArchive",
    "NotATableError",
    "OutsideService",
    "ServiceBudgetSpentError",
    "ServiceEvent",
    "ServicePausedError",
    "ServiceSilencedError",
    "ServiceTimeoutError",
    "budget_seconds_left",
    "call_service",
    "check_siril_gaia_catalog_server",
    "classify_failure",
    "gaia_archive_query",
    "get_cloud_cover",
    "get_gaia_archive",
    "merge_identical_requests",
    "open_download",
    "read_gaia_catalog_copy",
    "record_service_events",
    "run_with_deadline",
    "run_within_budget",
    "service_is_silent",
    "service_time_budget",
    "simbad_query_object",
    "simbad_query_region",
    "simbad_query_tap",
    "skybot_cone_search",
    "vizier_query_region",
]
