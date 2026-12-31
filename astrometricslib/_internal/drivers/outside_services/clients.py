"""Purpose: Build the network clients, and the only place that may.

Description: Every client that sends a request to an outside computer is
imported and built here: astroquery's SIMBAD, VizieR, Gaia archive, SkyBoT and
Astrometry.net classes, and the URL opener for downloads and for the
Open-Meteo cloud forecast. Each function below
asks one question through `call_service`, so the rate limit, the one try, the
server choice and the counters apply to it. No other module of
`astrometricslib` or `wayfindinglib` may import a network client; a test
(``test_outside_services_enforcement.py``) and the import-linter contract
check that.

SIMBAD needs special care. astroquery ships a module-level `Simbad` object
that callers change in place before each query (the row limit and the columns).
That makes it shared state on a library global. This module therefore never
uses it: each request builds its own `SimbadClass`, configures it and
queries it. No two requests share a client, so no lock is needed, and a slow
region question never makes a name lookup wait.
"""

import json
import re
import socket
import threading
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from http.client import HTTPException
from typing import Any

import astropy.units as u
import requests
from astropy.coordinates import SkyCoord
from astropy.table import Table

from astrometricslib._internal.drivers.outside_services.failures import NotATableError
from astrometricslib._internal.drivers.outside_services.gateway import (
    call_service,
    run_with_deadline,
    run_within_budget,
)
from astrometricslib._internal.drivers.outside_services.services import (
    ASTROMETRY_NET,
    DOWNLOADS,
    ESA_GAIA,
    GAIA_CATALOG_COPY,
    OPEN_METEO,
    SIMBAD,
    SIMBAD_REGION_TIMEOUT_SECONDS,
    SIRIL_GAIA_CATALOG,
    SKYBOT,
    VIZIER,
)
from astrometricslib.foundation.errors import ExternalServiceError
from astrometricslib.foundation.offline import require_online


def _install_request_timeout(client: Any, timeout_seconds: float) -> None:
    """Give a client's HTTP session a default request timeout.

    astroquery builds a `requests.Session` it never passes a timeout to.
    Wrapping `request` supplies one for every call made through that session,
    including the ones pyvo makes inside. (`SimbadClass.timeout` is no use: it
    only sets the run time of async jobs and is dropped on the synchronous
    path every query here takes.)

    Parameters
    ----------
    client : `object`
        A client with a ``_session`` attribute.
    timeout_seconds : `float`
        How long one HTTP request may take.
    """
    session = client._session
    original_request = session.request

    def request_with_timeout(*args: Any, **kwargs: Any) -> Any:
        kwargs.setdefault("timeout", timeout_seconds)
        return original_request(*args, **kwargs)

    session.request = request_with_timeout


def _build_simbad_client(timeout_seconds: float) -> Any:
    """Build a new SIMBAD client for one request.

    Parameters
    ----------
    timeout_seconds : `float`
        How long one HTTP request of this client may take.

    Returns
    -------
    client : `astroquery.simbad.SimbadClass`
        A client no other request uses.
    """
    from astroquery.simbad import SimbadClass

    client = SimbadClass()
    _install_request_timeout(client, timeout_seconds)
    return client


def _configure_simbad(client: Any, votable_fields: tuple[str, ...], row_limit: int | None) -> None:
    """Reset a SIMBAD client and ask it for some columns.

    Parameters
    ----------
    client : `astroquery.simbad.SimbadClass`
        The client.
    votable_fields : `tuple` [`str`]
        Columns beyond SIMBAD's defaults.
    row_limit : `int` or `None`
        The most rows to return; `None` leaves the limit alone.
    """
    # Reset first: astroquery adds up the columns asked for, so without this
    # each query would also return the previous caller's.
    client.reset_votable_fields()
    if row_limit is not None:
        client.ROW_LIMIT = row_limit
    if votable_fields:
        client.add_votable_fields(*votable_fields)


def _ask_simbad(
    query: Callable[[Any], Any],
    votable_fields: tuple[str, ...],
    row_limit: int | None,
    timeout_seconds: float = SIMBAD.timeout_seconds,
) -> Any:
    """Run one query on SIMBAD through the gateway.

    Parameters
    ----------
    query : `Callable`
        Runs the query on the configured client.
    votable_fields : `tuple` [`str`]
        Columns beyond SIMBAD's defaults.
    row_limit : `int` or `None`
        The most rows to return.
    timeout_seconds : `float`, optional
        How long one HTTP request may take; SIMBAD's usual limit by default.

    Returns
    -------
    result : `astropy.table.Table` or `None`
        The rows.
    """

    def ask(host: str) -> Any:
        """Query one SIMBAD host, within the run's SIMBAD time budget.

        Returns
        -------
        result : `astropy.table.Table` or `None`
            The rows.
        """

        def send(limit_seconds: float) -> Any:
            """Send the query with the given time limit.

            Returns
            -------
            result : `astropy.table.Table` or `None`
                The rows.
            """
            client = _build_simbad_client(limit_seconds)
            client.server = host
            _configure_simbad(client, votable_fields, row_limit)
            return query(client)

        return run_within_budget(SIMBAD, timeout_seconds, send)

    return call_service(SIMBAD, ask)


def simbad_query_region(
    coordinates: Any, radius: str, *, votable_fields: tuple[str, ...] = (), row_limit: int | None = None
) -> Any:
    """Ask SIMBAD for every object within a radius of a point.

    A region question may wait `SIMBAD_REGION_TIMEOUT_SECONDS` for the
    answer, longer than the other SIMBAD questions.

    Parameters
    ----------
    coordinates : `astropy.coordinates.SkyCoord`
        The center.
    radius : `str`
        The radius in a form astroquery accepts, such as ``"0.5d"``.
    votable_fields : `tuple` [`str`], optional
        Columns beyond SIMBAD's defaults.
    row_limit : `int`, optional
        The most rows to return.

    Returns
    -------
    result : `astropy.table.Table` or `None`
        The rows.
    """
    return _ask_simbad(
        lambda client: client.query_region(coordinates, radius=radius),
        votable_fields,
        row_limit,
        SIMBAD_REGION_TIMEOUT_SECONDS,
    )


def simbad_query_object(object_name: str, *, votable_fields: tuple[str, ...] = ()) -> Any:
    """Look one named object up in SIMBAD.

    Parameters
    ----------
    object_name : `str`
        The identifier, such as ``"M 13"``.
    votable_fields : `tuple` [`str`], optional
        Columns beyond SIMBAD's defaults.

    Returns
    -------
    result : `astropy.table.Table` or `None`
        The row, or `None` when the name did not resolve.
    """
    return _ask_simbad(lambda client: client.query_object(object_name), votable_fields, None)


def simbad_query_tap(adql_query: str) -> Any:
    """Run an ADQL query against SIMBAD's TAP service.

    Parameters
    ----------
    adql_query : `str`
        The query.

    Returns
    -------
    result : `astropy.table.Table` or `None`
        The rows.
    """

    def ask(host: str) -> Any:
        """Run the query on one SIMBAD host, within the run's time budget.

        Returns
        -------
        result : `astropy.table.Table` or `None`
            The rows.
        """

        def send(limit_seconds: float) -> Any:
            """Send the query with the given time limit.

            Returns
            -------
            result : `astropy.table.Table` or `None`
                The rows.
            """
            client = _build_simbad_client(limit_seconds)
            client.server = host
            return client.query_tap(adql_query)

        return run_within_budget(SIMBAD, SIMBAD.timeout_seconds, send)

    return call_service(SIMBAD, ask)


def vizier_query_region(
    center: SkyCoord,
    radius_degrees: float,
    *,
    catalog: str,
    columns: list[str],
    column_filters: dict[str, str] | None,
    row_limit: int,
    timeout_seconds: float,
) -> Any:
    """Ask VizieR for the rows of a catalog inside a circle.

    Parameters
    ----------
    center : `astropy.coordinates.SkyCoord`
        The circle's center.
    radius_degrees : `float`
        The radius.
    catalog : `str`
        The VizieR catalog name.
    columns : `list` [`str`]
        The columns to return.
    column_filters : `dict` [`str`, `str`] or `None`
        VizieR column filters.
    row_limit : `int`
        The most rows to return.
    timeout_seconds : `float`
        How long one server may take. Inside a run's VizieR time budget
        (`service_time_budget`) it is cut to the time left.

    Returns
    -------
    results : `astroquery.utils.TableList`
        The answer: one table for each catalog asked.

    Notes
    -----
    A reply that is not a table (a web page while the server is down) raises
    `NotATableError`, and VizieR is not asked again in the run.
    """
    from astroquery.exceptions import TableParseError
    from astroquery.vizier import Vizier

    def ask(host: str) -> Any:
        """Run the query on one VizieR host, within the run's time budget.

        Returns
        -------
        results : `astroquery.utils.TableList`
            The answer.
        """

        def send(limit_seconds: float) -> Any:
            """Send the query with the given time limit.

            Returns
            -------
            results : `astroquery.utils.TableList`
                The answer.

            Raises
            ------
            NotATableError
                If the reply was not a table.
            """
            vizier = Vizier(
                columns=columns,
                column_filters=column_filters or {},
                row_limit=int(row_limit),
                timeout=limit_seconds,
                vizier_server=host,
            )
            # astroquery's own reply cache is off: it also keeps error pages,
            # and would give one back for a week without asking the server.
            try:
                found = vizier.query_region(
                    center, radius=radius_degrees * u.deg, catalog=catalog, cache=False
                )
            except TableParseError as error:
                raise NotATableError(
                    f"VizieR's reply could not be read as a table: {str(error)[:200]}"
                ) from error
            # For a reply that is no table, astroquery gives None or text.
            if found is None or isinstance(found, str):
                raise NotATableError("VizieR answered with a web page instead of data.")
            return found

        return run_within_budget(VIZIER, timeout_seconds, send)

    return call_service(VIZIER, ask)


# The start of the error astropy's VOTable reader raises when the reply is not
# XML at all, or not a VOTable: "1:0: syntax error", "1:0: no element found",
# "3:12: not well-formed (invalid token)", "None:2:0: E19: File does not appear
# to be a VOTABLE", "5:2: mismatched tag". The ESA Gaia archive sends its HTML
# home page (or an empty reply) instead of data while it is down.
_NOT_A_TABLE_REPLY = re.compile(
    r"^(\S+:)?\d+:\d+: (syntax error|no element found|not well-formed|mismatched tag|E19\b)"
)


def _reply_was_not_a_table(error: ValueError) -> bool:
    """Say whether a parse error means the archive sent no table at all.

    Parameters
    ----------
    error : `ValueError`
        What reading the archive's reply raised.

    Returns
    -------
    not_a_table : `bool`
        `True` when the reply was not XML or not a VOTable, such as a web
        page.
    """
    return bool(_NOT_A_TABLE_REPLY.match(str(error).strip()))


def gaia_archive_query(
    adql_query: str, *, asynchronous: bool = False, deadline_seconds: float | None = None
) -> Table:
    """Run one ADQL query on the ESA Gaia archive and wait for the rows.

    Parameters
    ----------
    adql_query : `str`
        The query.
    asynchronous : `bool`, optional
        Run it as an asynchronous job, which may return more than 2000 rows.
        By default it is a synchronous job.
    deadline_seconds : `float`, optional
        Stop waiting after this long. The deadline is kept inside the gateway
        call, so a hang counts as a timeout: the run's next query to the
        archive fails with no network use. Without it the query waits as long
        as astroquery does.

    Returns
    -------
    table : `astropy.table.Table`
        The rows. When the archive answers with a web page or an empty
        reply instead of a table (it does while it is down), a
        `NotATableError` saying so is raised and the archive is paused.
    """

    def ask(host: str) -> Table:
        """Send the query to the archive.

        Returns
        -------
        table : `astropy.table.Table`
            The rows.

        Raises
        ------
        NotATableError
            If the reply was not a table.
        ValueError
            If the reply was a table that could not be read.
        """
        from astroquery.gaia import Gaia

        launch = Gaia.launch_job_async if asynchronous else Gaia.launch_job

        def fetch() -> Table:
            """Run the job and read its rows.

            Returns
            -------
            table : `astropy.table.Table`
                The rows.
            """
            return launch(adql_query, dump_to_file=False).get_results()

        try:
            return fetch() if deadline_seconds is None else run_with_deadline(fetch, deadline_seconds)
        except ValueError as error:
            if not _reply_was_not_a_table(error):
                raise
            raise NotATableError(
                "The Gaia archive answered with a web page instead of data "
                f"(the archive is probably down; the reply could not be read: {error})"
            ) from error

    return call_service(ESA_GAIA, ask)


class _FinishedJob:
    """A finished archive query, with the interface of astroquery's job."""

    def __init__(self, table: Table) -> None:
        """Keep the rows.

        Parameters
        ----------
        table : `astropy.table.Table`
            The rows.
        """
        self._table = table

    def get_results(self) -> Table:
        """Give the rows.

        Returns
        -------
        table : `astropy.table.Table`
            The rows.
        """
        return self._table


class GaiaArchive:
    """The ESA Gaia archive as the rest of the program sees it.

    It has the one method callers used on astroquery's ``Gaia`` object,
    ``launch_job``, and every call goes through the gateway.
    """

    def launch_job(self, query: str, dump_to_file: bool = False) -> _FinishedJob:
        """Run a query and give the finished job.

        Parameters
        ----------
        query : `str`
            The ADQL query.
        dump_to_file : `bool`, optional
            Ignored; the rows always come back in memory.

        Returns
        -------
        job : `_FinishedJob`
            The job; ``get_results()`` gives the rows.
        """
        del dump_to_file
        return _FinishedJob(gaia_archive_query(query))

    def launch_job_async(self, query: str, dump_to_file: bool = False) -> _FinishedJob:
        """Run a query as an asynchronous job and give the finished job.

        Parameters
        ----------
        query : `str`
            The ADQL query.
        dump_to_file : `bool`, optional
            Ignored; the rows always come back in memory.

        Returns
        -------
        job : `_FinishedJob`
            The job; ``get_results()`` gives the rows.
        """
        del dump_to_file
        return _FinishedJob(gaia_archive_query(query, asynchronous=True))


def get_gaia_archive() -> GaiaArchive:
    """Give the connection to the ESA Gaia archive.

    Every query passes through the gateway, so the archive's rate limit and
    its one try in a run apply.

    Returns
    -------
    archive : `GaiaArchive`
        An object with ``launch_job(query)`` and ``launch_job_async(query)``;
        ``get_results()`` on the result gives the rows.
    """
    return GaiaArchive()


def skybot_cone_search(
    coordinate: SkyCoord, radius: Any, epoch: Any, *, location: str, position_error: Any, client: Any = None
) -> Any:
    """Ask SkyBoT for the known asteroids in a cone at a time.

    Parameters
    ----------
    coordinate : `astropy.coordinates.SkyCoord`
        The center.
    radius : `astropy.units.Quantity`
        The radius.
    epoch : `astropy.time.Time`
        The time.
    location : `str`
        The observatory code.
    position_error : `astropy.units.Quantity`
        The position error to allow.
    client : `object`, optional
        A stand-in for astroquery's ``Skybot``, for a test.

    Returns
    -------
    table : `astropy.table.Table` or `None`
        The asteroids.
    """
    require_online("SkyBoT")
    if client is None:
        from astroquery.imcce import Skybot

        client = Skybot
    return call_service(
        SKYBOT,
        lambda host: client.cone_search(
            coordinate, radius, epoch, location=location, position_error=position_error
        ),
    )


class AstrometryNetSolver:
    """The online Astrometry.net solver, asked through the gateway.

    Parameters
    ----------
    api_key : `str`, optional
        The service's API key.
    """

    def __init__(self, api_key: str | None = None) -> None:
        """Build the astroquery client.

        Parameters
        ----------
        api_key : `str`, optional
            The service's API key.
        """
        from astroquery.astrometry_net import AstrometryNet

        self._client = AstrometryNet()
        if api_key:
            self._client.api_key = api_key

    def solve_from_source_list(self, x: list, y: list, width: int, height: int, **kwargs: Any) -> Any:
        """Solve from the star positions.

        Returns
        -------
        header : `astropy.io.fits.Header` or `None`
            The solution.
        """
        return call_service(
            ASTROMETRY_NET,
            lambda host: self._client.solve_from_source_list(x, y, width, height, **kwargs),
            not_found_is_answer=True,
        )

    def solve_from_image(self, image_path: str, **kwargs: Any) -> Any:
        """Solve from an uploaded image.

        Returns
        -------
        header : `astropy.io.fits.Header` or `None`
            The solution.
        """
        return call_service(
            ASTROMETRY_NET,
            lambda host: self._client.solve_from_image(image_path, **kwargs),
            not_found_is_answer=True,
        )


def open_download(url: str, *, timeout_seconds: float | None = None) -> Any:
    """Open a file download, as one request to the file's host.

    Parameters
    ----------
    url : `str`
        An ``https://`` address.
    timeout_seconds : `float`, optional
        How long to wait for the host; the downloads' default otherwise.

    Returns
    -------
    response : `http.client.HTTPResponse`
        The open reply, to read in chunks and close.
    """
    host = urllib.parse.urlparse(url).hostname or "downloads"
    service = replace(DOWNLOADS, hosts=(host,))
    timeout = DOWNLOADS.timeout_seconds if timeout_seconds is None else timeout_seconds
    return call_service(
        service,
        lambda _host: urllib.request.urlopen(url, timeout=timeout),  # ruff: ignore[suspicious-url-open-usage] -- the caller checks https
        not_found_is_answer=True,
    )


# One kept-open connection per thread, so that the many small reads of one
# catalog download do not each open a new one.
_catalog_copy_connections = threading.local()


def read_gaia_catalog_copy(url: str, byte_range: tuple[int, int] | None = None) -> bytes:
    """Read a file, or some bytes of it, from STScI's public copy of Gaia.

    Parameters
    ----------
    url : `str`
        An ``https://`` address on the copy's host.
    byte_range : `tuple` [`int`, `int`], optional
        The first and the last byte wanted (both counted). Default: the whole
        reply.

    Returns
    -------
    content : `bytes`
        The bytes asked for.

    Raises
    ------
    ExternalServiceError
        If the server did not send the bytes asked for.
    """
    headers = {} if byte_range is None else {"Range": f"bytes={byte_range[0]}-{byte_range[1]}"}

    def ask(_host: str) -> tuple[int, bytes]:
        """Send the request on this thread's connection.

        Returns
        -------
        status, content : `tuple` [`int`, `bytes`]
            The reply's status, which is not an error, and its bytes.
        """
        session = getattr(_catalog_copy_connections, "session", None)
        if session is None:
            session = _catalog_copy_connections.session = requests.Session()
        timeout = GAIA_CATALOG_COPY.timeout_seconds
        with session.get(url, headers=headers, timeout=timeout, stream=True) as response:
            response.raise_for_status()
            # Large pieces: `response.content` reads 10 kB at a time, which
            # costs much more processor time.
            return response.status_code, b"".join(response.iter_content(chunk_size=1 << 20))

    status, content = call_service(GAIA_CATALOG_COPY, ask, not_found_is_answer=True)
    if byte_range is not None:
        wanted = byte_range[1] - byte_range[0] + 1
        if status != 206 or len(content) != wanted:
            raise ExternalServiceError(
                f"{GAIA_CATALOG_COPY.name} sent {len(content)} bytes where {wanted} were asked for."
            )
    return content


def get_cloud_cover(
    latitude_deg: float, longitude_deg: float, *, days: int
) -> list[tuple[datetime, float | None]]:
    """Ask Open-Meteo how cloudy each hour will be at one place.

    Only the latitude and longitude leave the computer, rounded to two
    decimals (about 1 km). The answer starts with yesterday, so that a night
    that began before midnight UTC is whole.

    Parameters
    ----------
    latitude_deg : `float`
        Degrees, north positive.
    longitude_deg : `float`
        Degrees, east positive.
    days : `int`
        How many days to ask for, counted from today, from 1 to 16.

    Returns
    -------
    hours : `list` [`tuple` [`~datetime.datetime`, `float` or `None`]]
        Each hour in order, with the share of the sky under cloud from 0 to
        100, or `None` where the forecast has no value.

    Raises
    ------
    ExternalServiceError
        If no forecast was had. The message does not name the place.
    """
    query = urllib.parse.urlencode({
        "latitude": f"{latitude_deg:.2f}",
        "longitude": f"{longitude_deg:.2f}",
        "hourly": "cloud_cover",
        "timezone": "UTC",
        "past_days": 1,
        "forecast_days": days,
    })
    request = urllib.request.Request(
        f"https://{OPEN_METEO.hosts[0]}/v1/forecast?{query}", headers={"User-Agent": "forecast-client"}
    )

    def ask(_host: str) -> Any:
        """Send the request and read the answer.

        Returns
        -------
        answer : `dict`
            The reply, read from JSON.
        """
        with urllib.request.urlopen(request, timeout=OPEN_METEO.timeout_seconds) as reply:  # ruff: ignore[suspicious-url-open-usage] -- a fixed https address
            return json.load(reply)

    try:
        hourly = call_service(OPEN_METEO, ask)["hourly"]
        return [
            (datetime.fromisoformat(time).replace(tzinfo=UTC), None if cover is None else float(cover))
            for time, cover in zip(hourly["time"], hourly["cloud_cover"], strict=True)
        ]
    except ExternalServiceError, HTTPException, OSError, KeyError, TypeError, ValueError:
        # The request's address holds the place, so the cause is not passed on.
        raise ExternalServiceError("Open-Meteo gave no forecast.") from None


def check_siril_gaia_catalog_server() -> None:
    """Prove that the server Siril asks for Gaia stars answers.

    Opens a TCP connection to the server and closes it at once. After a
    failure, later calls of the same run raise `ServicePausedError` without
    sending anything. An offline launch raises
    `OfflineModeError`, and a failed or timed-out connection raises `OSError`.
    """

    def ask(host: str) -> None:
        """Connect to one host and close the connection."""
        with socket.create_connection((host, 80), timeout=SIRIL_GAIA_CATALOG.timeout_seconds):
            pass

    call_service(SIRIL_GAIA_CATALOG, ask)
