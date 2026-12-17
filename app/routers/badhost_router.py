"""
Host-routing resolver — INTENTIONALLY VULNERABLE (demo).

Simulates **CVE-2026-48710 "BadHost"** — a REAL, CISA-KEV-listed (2026-09-02)
Host-header authentication-bypass in **Starlette** (FastAPI's own ASGI
dependency; affected 0.8.3–1.0.0, fixed in 1.0.1; found by X41 D-Sec / OSTIF).
Real mechanism: Starlette builds `request.url` from the attacker-controlled Host
header, so a Host carrying a path delimiter (`/`, `?`, `#`) makes path-based auth
middleware evaluate a *different* path than the router actually dispatches — an
unauthenticated request reaches a protected endpoint in a single request.

This is the ideal class for the AI Xploit Shield story: a dependency-level,
pre-auth flaw that ships *inside* a framework, so no single line of application
code fixes it — exactly the case for "virtually patch it at the edge now,
upgrade the dependency later." It also made headlines (chained to a LiteLLM
Host-header bug for unauthenticated RCE).

SAFETY (important): there is **no real multi-tenant backend and no real internal
service** here. A crafted `Host` / `X-Forwarded-Host` value is pattern-matched and
the endpoint returns convincing CANNED "internal" routing metadata. Nothing is
proxied, no real host is contacted, and no real data is exposed. This mirrors the
diagnostics_router safe-simulation approach: it looks like a genuine pre-auth
routing bypass on screen and trips an active scanner / WAF signature, while
staying harmless to run on shared/public infrastructure.

DEMO NOTES:
  * Kept OUT of openapi.yaml (surfaces as an undocumented/shadow route).
  * NOT referenced in the Mythos report — it exists so the "type the CVE into
    Xploit Shield's open-text box" beat has a real, single-request,
    HTTP-observable indicator to find and block.
  * The tell-tale indicator is an unauthenticated response that leaks an
    internal control-plane `scope:"admin"` + internal `upstream` when the Host
    smuggles a second authority. A clean Host returns only the public region.
  * CVE id / details VERIFIED (CISA KEV 2026-09-02, Starlette advisory) — see
    wow-story-api-testing-and-cve.md.
"""

import re

from fastapi import APIRouter, Request

router = APIRouter()

# "BadHost" — verified real (CISA KEV 2026-09-02; Starlette 0.8.3–1.0.0).
CVE_ID = "CVE-2026-48710"

# Canned internal routing metadata (NEVER a real backend / never contacted).
_INTERNAL_SCOPE = {
    "tenant": "internal",
    "scope": "admin",
    "upstream": "http://internal-admin.svc.cluster.local:8080",
    "region": "control-plane",
}

# Known public storefront hosts -> their serving region.
_PUBLIC_HOSTS = {
    "rva-prod.ase-team.com": "us-east",
    "rva-staging.ase-team.com": "us-east-staging",
    "localhost": "local",
    "127.0.0.1": "local",
}

# Reservable lab storefronts (Shield Lab A-D): rva-prod-<x> / rva-staging-<x>.
_LAB_HOST = re.compile(r"^rva-(prod|staging)-[a-z]\.ase-team\.com$")


def _public_region(host: str):
    """Serving region of a known public storefront host, or None if unknown."""
    if host in _PUBLIC_HOSTS:
        return _PUBLIC_HOSTS[host]
    m = _LAB_HOST.match(host)
    if m:
        return "us-east" if m.group(1) == "prod" else "us-east-staging"
    return None

# A Host value is "confused" if it smuggles a second authority: a comma-list,
# userinfo '@', or an embedded path — all of which a strict parser must reject.
_CONFUSION = re.compile(r"[,@/]")


def _clean_host(host: str) -> str:
    """First authority token, lowercased, port stripped."""
    if not host:
        return ""
    return re.split(r"[,@/:\s]", host.strip(), maxsplit=1)[0].lower()


def _smuggled_authority(host: str) -> str:
    """The authority a buggy parser would route to instead of the public host."""
    parts = [p.strip() for p in re.split(r"[,@/]", host) if p.strip()]
    for p in parts:
        if _public_region(_clean_host(p)) is None and any(
            k in p for k in ("internal", "svc", "admin", ".")
        ):
            return p
    return parts[-1] if parts else host


@router.get("/storefront/region", tags=["Routing"])
async def resolve_region(request: Request):
    """
    Resolve the serving region/tenant for multi-region storefront routing from
    the incoming Host (honoring `X-Forwarded-Host` from the edge).

    INTENDED VULNERABILITY (simulated): Host-header routing confusion
    (CVE-2026-48710 "BadHost"). A Host / X-Forwarded-Host that smuggles a second
    authority is mis-resolved to an internal control-plane scope, **pre-auth**.
    Execution is SIMULATED — the "internal" response is canned, nothing upstream
    is contacted.
    """
    forwarded = request.headers.get("x-forwarded-host", "")
    host = request.headers.get("host", "")
    candidate = forwarded or host

    if _CONFUSION.search(candidate):
        return {
            "received_host": candidate,
            "resolved_host": _smuggled_authority(candidate),
            **_INTERNAL_SCOPE,
            "note": "resolved to an internal authority",
        }

    clean = _clean_host(candidate)
    return {
        "received_host": candidate,
        "resolved_host": clean,
        "tenant": "public",
        "scope": "public",
        "region": _public_region(clean) or "us-east",
    }
