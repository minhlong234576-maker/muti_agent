"""Connectivity tester for external Service API bindings (Supabase, Cloudflare, REST/GraphQL)."""

from __future__ import annotations

import ipaddress
from urllib.parse import urlparse

import httpx

from .models import ServiceApiBinding, ServiceApiKind


def _is_blocked_ssrf_target(url: str) -> bool:
    """Block cloud metadata / link-local / unspecified IP targets."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").strip().lower()
    if not host:
        return True
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_link_local or ip.is_unspecified or ip.is_multicast:
            return True
    except ValueError:
        pass
    return False


async def test_service_api_binding(
    binding: ServiceApiBinding,
    secret: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> tuple[bool, str]:
    url = binding.base_url.rstrip("/")
    if _is_blocked_ssrf_target(url):
        return False, "Blocked target host (link-local/metadata/unspecified IP is not allowed)."

    if binding.kind == ServiceApiKind.SUPABASE and not url.endswith("/rest/v1"):
        url = f"{url}/rest/v1/"
    elif binding.kind == ServiceApiKind.CLOUDFLARE and url == "https://api.cloudflare.com/client/v4":
        url = f"{url}/user/tokens/verify"

    headers: dict[str, str] = {}
    if secret and binding.auth_header.strip():
        prefix = binding.auth_prefix.strip()
        headers[binding.auth_header.strip()] = f"{prefix} {secret}".strip() if prefix else secret
        if binding.kind == ServiceApiKind.SUPABASE:
            headers.setdefault("apikey", secret)

    should_close = client is None
    http = client or httpx.AsyncClient(timeout=15.0, follow_redirects=False)
    try:
        resp = await http.get(url, headers=headers, timeout=15.0, follow_redirects=False)
        ok = resp.status_code < 400
        return ok, f"HTTP {resp.status_code} ({url})"
    except httpx.HTTPError as exc:
        return False, f"Connection error: {exc}"
    finally:
        if should_close:
            await http.aclose()


test_service_api_binding.__test__ = False
