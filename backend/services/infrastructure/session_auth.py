"""WebSocket authorization for the high-level interface backend.

CORS does not protect WebSocket endpoints -- browsers do not apply the
same-origin policy to the WebSocket handshake, and no preflight is sent.
A `CORSMiddleware` allowlist therefore leaves `/ws/events` (which streams
observatory telemetry) and `/ws/rpc` (which runs backend methods) reachable
from any page the user happens to visit while the backend is running. This
module supplies the two checks the handshake needs instead: an explicit
`Origin` allowlist and a shared session token.

The token is the load-bearing half. A hostile page cannot read it,
because the only ways to obtain it are a CORS-protected HTTP request
(the browser refuses to expose the response body to a disallowed
origin) or the ``ASTROMETRICS_SESSION_TOKEN`` environment variable that
a local launcher such as Electron passes to its own renderer. The
origin check is defense in depth for the ordinary browser case.

The token allows telescope control and settings changes, so
``/api/session-token`` gives it to this computer only (`is_loopback_peer` and
`may_read_token`). A phone uses its own view-only key instead (see
`backend.services.infrastructure.phone_access`).
"""

import ipaddress
import os
import secrets
from urllib.parse import urlsplit

from backend.services.infrastructure.host_check import detect_lan_ip


def _resolve_session_token() -> str:
    """Return the process-wide session token, generating one if needed.

    Honors ``ASTROMETRICS_SESSION_TOKEN`` so a launcher that starts the
    backend as a subprocess (Electron's `backend_manager.js`) can mint
    the token itself and hand it to its renderer out of band, rather
    than round-tripping through the HTTP endpoint.

    Returns
    -------
    session_token : `str`
        The token every WebSocket client must present.
    """
    configured_token = os.environ.get("ASTROMETRICS_SESSION_TOKEN")
    if configured_token:
        return configured_token
    return secrets.token_urlsafe(32)


SESSION_TOKEN = _resolve_session_token()

#: The origins the app's own windows are served from. The CORS middleware
#: and the WebSocket origin check both use this list.
ALLOWED_ORIGINS: list[str] = [
    "http://localhost:5173",  # Vite dev server
    "http://127.0.0.1:5173",
    "http://localhost:5174",
    "http://127.0.0.1:5174",
    "http://localhost:5175",
    "http://127.0.0.1:5175",
    "http://localhost:8000",  # Development server
    "http://127.0.0.1:8000",
    "http://localhost:5000",  # Backend server
    "http://127.0.0.1:5000",
    "http://localhost:3000",
    "app://.",  # Electron
]

#: Other origins the CORS middleware allows: this computer and the local
#: network (for a companion phone), plus the Capacitor phone app.
LAN_ORIGIN_REGEX = (
    r"^https?://(localhost|127\.0\.0\.1|192\.168\.\d+\.\d+|10\.\d+\.\d+\.\d+|172\.(1[6-9]|2\d|3[01])\.\d+\.\d+)(:\d+)?$|"
    r"^capacitor://localhost$"
)


def is_origin_allowed(origin: str | None, allowed_origins: list[str]) -> bool:
    """Report whether a WebSocket handshake's `Origin` is acceptable.

    A missing header means a non-browser client (a script, `curl`, the
    test suite); the literal string ``"null"`` means an opaque origin,
    which is what a `file://` page or a sandboxed iframe sends. Neither
    can be resolved against the allowlist, so both are deferred to the
    token check rather than being rejected outright -- a `file://`
    Electron renderer is legitimate, and a sandboxed iframe still has
    no way to learn the token.

    Parameters
    ----------
    origin : `str` or `None`
        The handshake's ``Origin`` header, if it sent one.
    allowed_origins : `list` of `str`
        The origins the application serves its own UI from.

    Returns
    -------
    is_allowed : `bool`
        `True` if the origin check passes.
    """
    if origin is None or origin == "null":
        return True
    return origin in allowed_origins


#: The private (RFC 1918 and IPv6 unique local) and link-local networks. The
#: list is explicit: `ipaddress.is_private` also counts other ranges.
_LOCAL_NETWORKS = tuple(
    ipaddress.ip_network(network)
    for network in (
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "169.254.0.0/16",
        "fc00::/7",
        "fe80::/10",
    )
)


def _peer_address(peer_host: str | None) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """Read a connection's address, with an IPv4-mapped one as plain IPv4.

    Returns
    -------
    address : `ipaddress.IPv4Address`, `ipaddress.IPv6Address` or `None`
        The address, or `None` when the text is not one.
    """
    try:
        address = ipaddress.ip_address(peer_host or "")
    except ValueError:
        return None
    return getattr(address, "ipv4_mapped", None) or address


def is_loopback_peer(peer_host: str | None) -> bool:
    """Report whether a connection comes from this computer itself.

    Give it the address of the connection, never a value from a header: a
    caller can write anything into a header.

    Parameters
    ----------
    peer_host : `str` or `None`
        The other end's address, ``request.client.host``.

    Returns
    -------
    is_loopback : `bool`
        `True` for 127.0.0.0/8, ``::1`` and the IPv4-mapped form of the
        former.
    """
    address = _peer_address(peer_host)
    return address is not None and address.is_loopback


def is_local_peer(peer_host: str | None) -> bool:
    """Report whether a connection comes from this computer or its network.

    Give it the address of the connection, never a value from a header.

    Parameters
    ----------
    peer_host : `str` or `None`
        The other end's address.

    Returns
    -------
    is_local : `bool`
        `True` for a loopback, private or link-local address, also in its
        IPv4-mapped form. Public addresses and 100.64.0.0/10 are not local.
    """
    address = _peer_address(peer_host)
    if address is None:
        return False
    return address.is_loopback or any(address in network for network in _LOCAL_NETWORKS)


def may_read_token(peer_host: str | None, origin: str | None) -> bool:
    """Report whether a request may be given the session token.

    The connection must come from this computer. When a web page sends it,
    the page must be one of the app's own or be served by this computer: the
    CORS rules also let pages from other computers on the local network read
    replies, and such a page opened here has a loopback address.

    Parameters
    ----------
    peer_host : `str` or `None`
        The other end's address, ``request.client.host``.
    origin : `str` or `None`
        The request's ``Origin`` header, if it sent one.

    Returns
    -------
    is_allowed : `bool`
        `True` if the token may be sent.
    """
    if not is_loopback_peer(peer_host):
        return False
    if is_origin_allowed(origin, ALLOWED_ORIGINS):
        return True
    page_host = urlsplit(origin or "").hostname
    # `run_astrometrics.sh --lan` loads the window from this computer's own
    # network address.
    return page_host == "localhost" or is_loopback_peer(page_host) or page_host == detect_lan_ip()


def is_token_valid(token: str | None) -> bool:
    """Report whether a client-supplied token matches this process's.

    Parameters
    ----------
    token : `str` or `None`
        The token the client presented, typically as a ``token`` query
        parameter on the WebSocket URL.

    Returns
    -------
    is_valid : `bool`
        `True` if `token` matches the session token.
    """
    if not token:
        return False
    return secrets.compare_digest(token, SESSION_TOKEN)
