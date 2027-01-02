"""HTTPS checks for what VAIVOX gets from GitHub."""

from __future__ import annotations

import ssl
import sys


def tls_context() -> ssl.SSLContext:
    """Return a verifying context that trusts only the Windows root certificates.

    Python also loads the intermediate certificates Windows has cached. An expired one, such as
    the ``ISRG Root X2`` of 2025, then wins over the valid one GitHub sends, and the check fails.
    """
    if sys.platform != "win32":
        return ssl.create_default_context()
    roots = b"".join(
        certificate
        for certificate, encoding, trust in ssl.enum_certificates("ROOT")
        if encoding == "x509_asn"
        and (trust is True or (trust and ssl.Purpose.SERVER_AUTH.oid in trust))
    )
    return ssl.create_default_context(cadata=roots) if roots else ssl.create_default_context()
