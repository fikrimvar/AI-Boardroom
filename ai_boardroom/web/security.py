"""Loopback-only Host/Origin/CSRF and session-token guards for the local web UI."""
from __future__ import annotations

import secrets
from urllib.parse import urlparse

from fastapi import Request
from fastapi.responses import JSONResponse


_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "[::1]"})


def generate_session_token() -> str:
    return secrets.token_urlsafe(32)


def _host_and_port(host_header: str | None) -> tuple[str, int | None] | None:
    if not host_header:
        return None
    raw = host_header.strip().lower()
    if raw.startswith("[::1]"):
        rest = raw[5:]
        if rest == "":
            return "::1", None
        if rest.startswith(":") and rest[1:].isdigit():
            return "::1", int(rest[1:])
        return None
    parts = raw.split(":")
    if len(parts) == 1:
        return parts[0], None
    if len(parts) == 2 and parts[1].isdigit():
        return parts[0], int(parts[1])
    return None


def is_loopback_host(host_header: str | None) -> bool:
    parsed = _host_and_port(host_header)
    return bool(parsed and parsed[0] in _LOOPBACK_HOSTS)


def is_matching_loopback_origin(origin_header: str | None, host_header: str | None) -> bool:
    if not origin_header:
        return True
    try:
        parsed = urlparse(origin_header.strip())
    except ValueError:
        return False
    if parsed.scheme not in ("http", "https"):
        return False
    origin_host = (parsed.hostname or "").lower()
    if origin_host not in _LOOPBACK_HOSTS:
        return False
    req_hp = _host_and_port(host_header)
    if req_hp is not None and req_hp[1] is not None and parsed.port is not None:
        if parsed.port != req_hp[1]:
            return False
    return True


def mask_api_key(key: str | None) -> str:
    cleaned = (key or "").strip()
    if not cleaned:
        return ""
    if len(cleaned) <= 8:
        return "••••••••"
    return f"{cleaned[:5]}••••••{cleaned[-4:]}"


def verify_api_request(request: Request, expected_token: str) -> JSONResponse | None:
    """Validate Host, Origin, and session token for `/api/*` requests."""
    host = request.headers.get("host")
    if not is_loopback_host(host):
        return JSONResponse(
            {"code": "forbidden_host", "message": "Yalnızca yerel 127.0.0.1 erişimine izin verilir."},
            status_code=403,
        )
    origin = request.headers.get("origin")
    if origin and not is_matching_loopback_origin(origin, host):
        return JSONResponse(
            {"code": "forbidden_origin", "message": "Geçersiz istek kaynağı (Origin)."},
            status_code=403,
        )
    provided = request.headers.get("x-boardroom-token") or ""
    if not provided and request.url.path == "/api/events":
        provided = request.query_params.get("token") or ""
    if not provided or not secrets.compare_digest(provided, expected_token):
        return JSONResponse(
            {"code": "unauthorized", "message": "Geçersiz veya eksik oturum belirteci."},
            status_code=401,
        )
    return None
