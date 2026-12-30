"""CSWSH Origin validation, SESSION_TOKEN verification, and Uvicorn token log redaction."""

from __future__ import annotations

import logging
import re
import secrets
from urllib.parse import urlparse

from fastapi import HTTPException, Request, status

ALLOWED_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1", "testserver"}


class TokenRedactFilter(logging.Filter):
    """Masks ?token=<value> in Uvicorn access logs."""

    _pattern = re.compile(r"([?&]token=)[^&\s\"']+")

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = self._pattern.sub(r"\1***", record.msg)
        if record.args:
            redacted_args = []
            for arg in record.args:
                if isinstance(arg, str):
                    redacted_args.append(self._pattern.sub(r"\1***", arg))
                else:
                    redacted_args.append(arg)
            record.args = tuple(redacted_args)
        return True


def install_log_redaction() -> None:
    access_logger = logging.getLogger("uvicorn.access")
    for flt in access_logger.filters:
        if isinstance(flt, TokenRedactFilter):
            return
    access_logger.addFilter(TokenRedactFilter())


def generate_session_token() -> str:
    return secrets.token_urlsafe(32)


def is_allowed_host(host: str | None) -> bool:
    """Block DNS rebinding by validating Host header against local loopback hosts."""
    if not host:
        return True
    parsed = urlparse(f"http://{host}")
    return (parsed.hostname or "").lower() in ALLOWED_LOCAL_HOSTS


def is_allowed_origin(origin: str | None) -> bool:
    if origin is None:
        return True
    parsed = urlparse(origin)
    return parsed.scheme in {"http", "https"} and (parsed.hostname or "").lower() in ALLOWED_LOCAL_HOSTS


def verify_api_session(request: Request) -> None:
    """Enforce Host/Origin allowlist and X-Session-Token on all /api/* routes (including GET)."""
    if not is_allowed_host(request.headers.get("host")):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden host.")

    origin = request.headers.get("origin")
    if not is_allowed_origin(origin):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden origin.")

    expected = getattr(request.app.state, "session_token", None)
    provided = request.headers.get("x-session-token")
    if not expected or not provided or not secrets.compare_digest(provided, expected):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired session token.")
