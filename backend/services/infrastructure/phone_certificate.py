"""Purpose: Keep the certificate that encrypts the phone's connection.

Description: The phone's port speaks TLS with a certificate this computer
signs itself. It is made once and kept in ``phone_certificate.pem``, with its
private key, beside the phone key file and readable by the owner only. A new
phone key keeps it. The phone trusts exactly this certificate, by its
fingerprint from the QR code, so the names inside it are never checked. The
private key is never logged.
"""

import base64
import os
import ssl
import tempfile
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from backend.launch_contract import choice_file_path

#: Name of the file that holds the certificate and its private key.
CERTIFICATE_FILE_NAME = "phone_certificate.pem"

#: How long a certificate is good for. A phone trusts it by fingerprint, so
#: it should outlive the computer: 20 years.
VALID_DAYS = 20 * 365


def certificate_path(environ: Mapping[str, str] | None = None) -> Path:
    """Give the path of the certificate file.

    Returns
    -------
    path : `pathlib.Path`
        ``<settings folder>/astrometrics/phone_certificate.pem``.
    """
    return choice_file_path(environ).with_name(CERTIFICATE_FILE_NAME)


def _new_certificate() -> bytes:
    """Make a self-signed EC P-256 certificate and its key, as PEM.

    Returns
    -------
    pem : `bytes`
        The private key followed by the certificate.
    """
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Astrometrics phone link")])
    start = datetime.now(UTC) - timedelta(days=1)
    certificate = (
        x509
        .CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(start)
        .not_valid_after(start + timedelta(days=VALID_DAYS))
        .sign(key, hashes.SHA256())
    )
    private = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    return private + certificate.public_bytes(serialization.Encoding.PEM)


def _is_usable(path: Path) -> bool:
    """Say whether the file holds a certificate and the key that fits it.

    Returns
    -------
    usable : `bool`
        `False` when the file is missing or damaged.
    """
    try:
        ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER).load_cert_chain(path)
    except OSError, ssl.SSLError:
        return False
    return True


def ensure_certificate(environ: Mapping[str, str] | None = None) -> Path:
    """Give the certificate file, making it if there is none.

    The file is written beside its final place and then moved there. It is
    readable by its owner only from the moment it exists. A folder that
    cannot be written raises `OSError`.

    Returns
    -------
    path : `pathlib.Path`
        The file with the private key and the certificate.
    """
    path = certificate_path(environ)
    if _is_usable(path):
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    # mkstemp creates the file with mode 0600.
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=".phone_certificate-", suffix=".tmp")
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(_new_certificate())
        Path(temporary).replace(path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
    return path


def fingerprint(environ: Mapping[str, str] | None = None) -> str | None:
    """Give the fingerprint a phone checks the certificate with.

    Returns
    -------
    fingerprint : `str` or `None`
        SHA-256 of the certificate's DER bytes, base64url without padding, or
        `None` when there is no certificate yet.
    """
    try:
        certificate = x509.load_pem_x509_certificate(certificate_path(environ).read_bytes())
    except OSError, ValueError:
        return None
    digest = certificate.fingerprint(hashes.SHA256())
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")
