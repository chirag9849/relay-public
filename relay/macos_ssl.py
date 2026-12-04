"""macOS: make HTTPS work on a python.org Python that ships without a CA bundle (CERTIFICATE_VERIFY_FAILED).

ensure_ca() is cheap and silent and never raises. It does nothing off macOS, nothing when SSL_CERT_FILE is already set,
and nothing when Python already has a usable CA file or folder. Otherwise it points SSL_CERT_FILE at macos_ca.pem
next to this file (the installer exports Apple's system roots there), if that file exists. Standard library only."""
from __future__ import annotations

import os
import ssl
import sys
from pathlib import Path

CA_NAME = "macos_ca.pem"


def _has_certs(paths) -> bool:
    cafile = paths.cafile
    if cafile and os.path.isfile(cafile):
        return True
    capath = paths.capath
    try:
        return bool(capath and os.path.isdir(capath) and any(os.scandir(capath)))
    except OSError:
        return False


def ensure_ca(folder=None, platform: str | None = None) -> bool:
    """True when SSL_CERT_FILE was set by this call."""
    try:
        if (platform or sys.platform) != "darwin" or os.environ.get("SSL_CERT_FILE"):
            return False
        if _has_certs(ssl.get_default_verify_paths()):
            return False
        pem = Path(folder or Path(__file__).resolve().parent) / CA_NAME
        if not pem.is_file():
            return False
        os.environ["SSL_CERT_FILE"] = str(pem)
        return True
    except Exception:
        return False
