"""Purpose: The small HTTP routes a client uses before it can call RPC.

Description: ``/api/ready`` says whether start-up warm-up has finished, so
the desktop shell knows when to drop its splash screen.
``/api/session-token`` gives the full-access token to the app on this
computer only. ``/api/pairing-info`` tells a companion phone where to
connect, without any secret. ``/`` says the backend is running.
"""

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from backend import startup
from backend.container import container
from backend.services.infrastructure import session_auth
from backend.services.infrastructure.host_check import detect_lan_ip

router = APIRouter()


@router.get("/api/session-token")
async def session_token(request: Request) -> dict[str, str]:
    """Give the session token to the app on this computer.

    The token allows telescope control and settings changes, so only a
    connection from this computer gets it (see
    `backend.services.infrastructure.session_auth.may_read_token`). The CORS
    allow-list also keeps a browser from showing the reply to a page from an
    origin that is not listed.

    Parameters
    ----------
    request : `~fastapi.Request`
        The incoming HTTP request.

    Returns
    -------
    token : `dict`
        ``{"token": str}``, for the app to add to its WebSocket addresses.

    Raises
    ------
    fastapi.HTTPException
        With status 403 when the request is not from this computer.
    """
    peer_host = request.client.host if request.client else None
    if not session_auth.may_read_token(peer_host, request.headers.get("origin")):
        raise HTTPException(status_code=403, detail="The session token is for this computer only.")
    return {"token": session_auth.SESSION_TOKEN}


@router.get("/api/pairing-info")
async def pairing_info(request: Request) -> dict[str, Any]:
    """Tell a companion phone or browser where this backend is.

    Parameters
    ----------
    request : `~fastapi.Request`
        The incoming HTTP request.

    Returns
    -------
    info : `dict`
        The app name and version, the host and port, and the addresses of
        the RPC route and, while the phone's port is open, of its status
        WebSocket. It holds no secret.
    """
    host_header = request.headers.get("host", "")
    server = container.phone_server
    host = host_header.split(":")[0] if host_header else detect_lan_ip()
    port = request.url.port or 5000

    endpoints = {"rpc": f"http://{host}:{port}/api/rpc"}
    if server is not None and server.is_open:
        # The phone's own port, at the address a phone can reach.
        endpoints["ws_monitor"] = f"ws://{detect_lan_ip()}:{server.port}/ws/monitor"

    return {
        "app": "Astrometrics",
        "version": "0.2.0",
        "host": host,
        "port": port,
        "lan_ip": detect_lan_ip(),
        "endpoints": endpoints,
    }


@router.get("/api/ready")
async def readiness() -> JSONResponse:
    """Report whether start-up warm-up has finished.

    This differs from the ``/`` route: the backend answers requests as soon
    as it is listening, but the first Planetarium load stays slow until the
    star catalog is in memory.

    Returns
    -------
    response : `~fastapi.responses.JSONResponse`
        Status 200 with ``{"ready": true}`` once warm-up has finished,
        otherwise status 503 with ``{"ready": false}``.
    """
    if startup.sky_catalog_warmup_finished.is_set():
        return JSONResponse(status_code=200, content={"ready": True})
    return JSONResponse(status_code=503, content={"ready": False})


@router.get("/")
async def root() -> dict[str, str]:
    """Say that the backend is running.

    Returns
    -------
    message : `dict`
        ``{"message": "Astrometrics Backend Running"}``.
    """
    return {"message": "Astrometrics Backend Running"}
