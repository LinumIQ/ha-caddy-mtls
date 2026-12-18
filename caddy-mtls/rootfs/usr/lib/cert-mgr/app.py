"""
Caddy mTLS Proxy - certificate management web UI.

Runs on the Home Assistant ingress port (8099), reachable via the
Supervisor's ingress proxy at 172.30.32.2 - and, for the paths below
/integration/ only, by the companion integration in Home Assistant Core with
its token (integration_api.py, integration_status.py; PanelGuard keeps the
two apart). Provides a dashboard with the
state of the public (Let's Encrypt) server certificate (public_cert.py,
refreshed every 30 s), the connection to Home Assistant (upstream.py: does
it accept forwarded requests, are visitor addresses passed on; refreshed
every 30 s, "Check again"), the local-network HTTPS port (on or off), the
CA and client certificate metadata, client
bundle downloads and each bundle's password (since 3.1.0, one per bundle,
revealed on the client's card; the page is never cached), regenerating or
revoking individual client certs, and
(with a typed confirmation) regenerating the entire CA (the mTLS CA - the
public server certificate is Caddy's).

All mutations:
  1. Run the matching shell helper inside the existing cert-helpers.sh
     library so behaviour is identical to the s6 init oneshot.
  2. Refresh /data/state.json so sensors and the UI stay in sync.
  3. Trigger `caddy reload` against the local admin API so the new
     allowlist / certs are picked up without dropping connections.

The app is intentionally dependency-light (FastAPI + Jinja2 only) and
keeps shell-out calls explicit so they can be audited.

At the start (lifespan) the panel loads or creates the integration token
(/data/integration_token) and announces itself to the Supervisor for
discovery by the integration (integration_api.start_announcer, in the
background; nothing without SUPERVISOR_TOKEN).
"""
from __future__ import annotations

import json
import logging
import os
import re
import shlex
import stat
import subprocess
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from fastapi import FastAPI, Form, HTTPException, Request, status
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
    Response,
)
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

import caddyctl
import customconf
import headerauth
import integration_api
import integration_status
import public_cert
import upstream

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

LOG = logging.getLogger("cert-mgr")
logging.basicConfig(
    level=os.environ.get("CERT_MGR_LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)

CERT_DIR = Path(os.environ.get("CERT_DIR", "/data/certs"))
STATE_FILE = Path(os.environ.get("STATE_FILE", "/data/state.json"))
CADDY_ADMIN = os.environ.get("CADDY_ADMIN", "127.0.0.1:2019")
CADDY_BIN = os.environ.get("CADDY_BIN", "/usr/bin/caddy")
CADDYFILE = Path(os.environ.get("CADDYFILE", "/etc/caddy/Caddyfile"))
HELPER_SCRIPT = Path("/etc/s6-overlay/scripts/lib/cert-helpers.sh")
STATE_SCRIPT = Path("/etc/s6-overlay/scripts/lib/state.sh")

# Home Assistant Supervisor's ingress proxy IP - and nothing else by default.
# Loopback is deliberately NOT allowed (since 3.0.0): uvicorn runs with
# --no-proxy-headers, so every request Caddy proxies inside the container
# arrives from 127.0.0.1 - a site routed back to 127.0.0.1:8099 (an
# upstream_host of 127.0.0.1 with upstream_port 8099, or a custom snippet)
# would serve the certificate manager to its visitors. Nothing in the
# container needs a panel route on loopback: the Docker HEALTHCHECK asks
# /_health, which PanelGuard answers for every peer. The container
# environment is not user-configurable under Supervisor; the variable only
# exists for running the image outside it (the smoke tests: 127.0.0.1).
DEFAULT_ALLOWED_INGRESS_IPS = "172.30.32.2"
ALLOWED_CLIENT_IPS = {
    s.strip()
    for s in os.environ.get("ALLOWED_INGRESS_IPS", DEFAULT_ALLOWED_INGRESS_IPS).split(",")
    if s.strip()
}

# The integration API (paths below /integration/): Home Assistant Core
# (172.30.32.1) with the token, and nothing else. INTEGRATION_CLIENTS and
# INTEGRATION_TOKEN_FILE exist for tests and the harness only (the container
# environment is not user-configurable under Supervisor). An address in
# INTEGRATION_CLIENTS never reaches the panel, even if it is also in
# ALLOWED_INGRESS_IPS: the two worlds do not mix.
INTEGRATION_CLIENTS = integration_api.clients_from_env()
INTEGRATION_TOKEN_FILE = integration_api.token_file_from_env()
PANEL_PORT = integration_api.DEFAULT_PORT
#: Set at the start (lifespan); "" until then or when the token file could
#: not be written - then the integration API serves nothing (503).
_integration_token = ""

# Templates / static
HERE = Path(__file__).parent
templates = Jinja2Templates(directory=str(HERE / "templates"))


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _bash_invoke(snippet: str) -> tuple[int, str, str]:
    """Run a bash snippet that has cert-helpers.sh + state.sh sourced.

    The current process environment (CERT_DIR, CA_*, OPENSSL_CA_CNF,
    DOMAIN, ...) is inherited so the helpers see the same config as the
    init oneshot. Neither the snippet nor what the helpers print ever holds
    a bundle password (they write it to its file only): both may be logged.
    """
    full = (
        "set -e\n"
        f"source {shlex.quote(str(HELPER_SCRIPT))}\n"
        f"source {shlex.quote(str(STATE_SCRIPT))}\n"
        f"{snippet}\n"
    )
    LOG.debug("bash: %s", snippet)
    proc = subprocess.run(
        ["bash", "-c", full],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        LOG.warning(
            "bash failed (rc=%d): stdout=%s stderr=%s",
            proc.returncode,
            proc.stdout.strip(),
            proc.stderr.strip(),
        )
    return proc.returncode, proc.stdout, proc.stderr


def _read_state() -> dict[str, Any]:
    if not STATE_FILE.exists():
        return {"version": 1, "ca": None, "server": None, "clients": []}
    try:
        return json.loads(STATE_FILE.read_text())
    except (json.JSONDecodeError, OSError) as exc:
        LOG.error("Failed to read state: %s", exc)
        return {"version": 1, "ca": None, "server": None, "clients": []}


def _caddy_reload() -> caddyctl.ReloadResult:
    """Reload Caddy via the admin API (caddyctl.reload_detailed).

    The `caddy` CLI converts the Caddyfile to JSON and POSTs it to /load on
    the admin endpoint. Before that, caddyctl regenerates the list of active
    client certificates from the ``active/`` folder (the header
    authentication gate, 2.3.0); if that fails, Caddy is reloaded all the
    same (with the previous list: revocation must not depend on it) and the
    result is "not ok" with a message that says so. See caddyctl.py for what
    a reload re-reads (the custom snippets only as the copies checked at the
    start; files they refer to are read again, and if Caddy cannot reload
    with them any more the custom files are dropped for this run so that the
    change takes effect: ``result.dropped``).

    ``--force`` is required: client changes never change the Caddyfile (the
    leaf verifier only names the ``active/`` folder, whose files Caddy reads
    when the config is loaded), and Caddy skips an unchanged config ("config
    is unchanged") - without it, added clients were refused and revoked ones
    still accepted until the app restarted.
    """
    return caddyctl.reload_detailed(caddy_bin=CADDY_BIN, caddyfile=CADDYFILE, admin=CADDY_ADMIN)


def _applied(request: Request, ok: str, result: caddyctl.ReloadResult) -> RedirectResponse:
    """The redirect after a change Caddy applied: the ok banner, and beside
    it as an error banner that the custom files were dropped to apply it
    (caddyctl, 2.3.0)."""
    return _redirect_home(request, ok=ok, error=result.dropped or None)


def _reload_problem(message: str) -> str:
    """The end of a "..., but ..." flash message after a reload that was not
    ok: what caddyctl reports when only the list of active certificates
    failed (Caddy did reload), else that reloading failed."""
    if message.startswith("the list of active client certificates"):
        text = message if len(message) <= 600 else message[:597] + "..."
        return f"{text}. Check the app logs."
    return "reloading Caddy failed. Check the app logs."


def _validate_client_name(name: str) -> str:
    """Validate and normalise a client name.

    Allowed characters keep the cert filename safe and predictable.
    """
    err = _client_name_error(name)
    if err:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, err)
    return (name or "").strip()


#: Client names: 1-64 characters - letters, digits, ".", "_", "-" - not
#: starting with a dot. That rules out "." and ".." (browsers drop such path
#: segments, so the client's revoke / regenerate / download URLs would never
#: reach it) and hidden files. The same rule as the client_names option's
#: schema (config.yaml) and init-caddy (client_name_valid in cert-helpers.sh).
CLIENT_NAME_RE = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9._-]{0,63}")


def _client_name_error(name: str) -> str | None:
    """Return a human-readable error if the name is invalid, else None."""
    name = (name or "").strip()
    if not name:
        return "Client name is required."
    if len(name) > 64:
        return "Client name is too long (max 64 characters)."
    if CLIENT_NAME_RE.fullmatch(name):
        return None
    if name.startswith("."):
        return "Client name must not start with a dot."
    return (
        "Client name may only contain letters, digits, dash, underscore "
        "and dot."
    )


#: A client's bundle password (since 3.1.0): cert-helpers.sh makes one for
#: every new bundle and keeps it beside the bundle in CERT_DIR, in the file
#: mTLS-client-<name> + BUNDLE_PASSWORD_SUFFIX (mode 600): 20 of the 31
#: symbols in four groups of five joined by hyphens, and a line break. The
#: same constants as cert-helpers.sh (BUNDLE_PASSWORD_SUFFIX,
#: BUNDLE_PASSWORD_SYMBOLS; tests/unit/test_bundle_passwords.py compares
#: them).
BUNDLE_PASSWORD_SUFFIX = ".p12.password"
BUNDLE_PASSWORD_SYMBOLS = "abcdefghjkmnpqrstuvwxyz23456789"
BUNDLE_PASSWORD_RE = re.compile(
    rf"[{BUNDLE_PASSWORD_SYMBOLS}]{{5}}(?:-[{BUNDLE_PASSWORD_SYMBOLS}]{{5}}){{3}}"
)


def _bundle_password(name: str) -> str | None:
    """The password of a client's bundle, read as openssl reads it (the
    first line of its password file), or None without a usable one: no
    file, not a regular file (a link is not followed), or a first line that
    is not a password of the format above. The value is shown on the
    client's card only - never logged, never in a URL or an error text."""
    if not CLIENT_NAME_RE.fullmatch(name or ""):
        return None
    path = CERT_DIR / f"mTLS-client-{name}{BUNDLE_PASSWORD_SUFFIX}"
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        data = os.read(fd, 64)
    except OSError:
        return None
    finally:
        os.close(fd)
    line = data.split(b"\n", 1)[0]
    try:
        text = line.decode("ascii")
    except UnicodeDecodeError:
        return None
    return text if BUNDLE_PASSWORD_RE.fullmatch(text) else None


def _find_client(state: dict[str, Any], name: str) -> dict[str, Any] | None:
    """The state.json entry of a client, or None."""
    return next(
        (
            c
            for c in state.get("clients", [])
            if isinstance(c, dict) and c.get("name") == name
        ),
        None,
    )


class FlashError(Exception):
    """User-facing error that should be shown as a banner on the dashboard.

    Mutation handlers raise this instead of HTTPException so the user sees
    a styled message in the iframe rather than a raw JSON payload. The
    matching exception handler converts it to a 303 redirect back to ``/``
    with the message in the query string.
    """

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


# ---------------------------------------------------------------------------
# Application
# ---------------------------------------------------------------------------

def _start_integration() -> None:
    """Load or create the integration token and announce the app to the
    Supervisor (background thread; nothing without SUPERVISOR_TOKEN). The
    token is never logged. Without a token file the integration API stays
    off; the panel works as before."""
    global _integration_token
    try:
        _integration_token = integration_api.load_or_create_token(INTEGRATION_TOKEN_FILE)
    except OSError as exc:
        LOG.error(
            "Integration API off: the token file %s could not be written (%s).",
            INTEGRATION_TOKEN_FILE,
            exc.strerror or type(exc).__name__,
        )
        return
    integration_api.start_announcer(integration_status.DISCOVERY_SERVICE, _integration_token, PANEL_PORT)


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    _start_integration()
    yield


# No /docs, /redoc or /openapi.json: the panel is not an API for others.
app = FastAPI(
    title="Caddy mTLS - Cert Manager",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
    lifespan=_lifespan,
)


@app.exception_handler(FlashError)
async def _flash_error_handler(request: Request, exc: FlashError) -> RedirectResponse:
    """Convert a FlashError into a 303 redirect to the dashboard with a banner."""
    return _redirect_home(request, error=exc.message)



PANEL_FORBIDDEN = "Forbidden: cert manager is only reachable via Home Assistant ingress."


def _peer(scope: dict[str, Any]) -> str:
    """The TCP peer's address of an ASGI scope (as the server reports it)."""
    client = scope.get("client")
    try:
        return str(client[0] or "") if client else ""
    except (TypeError, IndexError, KeyError):
        return ""


class PanelGuard:
    """Pure ASGI middleware in front of everything (routes and static files).

    It decides from the ASGI scope alone - ``scope["client"]``,
    ``scope["path"]``, ``scope["method"]`` - never from ``request.url``
    (Starlette rebuilds it from the Host header: GHSA-86qp-5c8j-p5mr) or a
    forwarding header. ``scope["client"]`` is the TCP peer because the run
    script starts uvicorn with ``--no-proxy-headers`` (without it uvicorn
    takes the client from X-Forwarded-For for connections from 127.0.0.1;
    tests/unit/test_integration.py checks the flag):

    0. Normalise first: runs of leading slashes are collapsed (Home
       Assistant's ingress proxy can forward ``GET //`` for the iframe root,
       which would otherwise miss the routes). Every decision below is taken
       on that path, the one the router sees: ``GET //integration/...`` is
       an integration request, not a panel one.
    1. ``/integration`` and below: the integration API
       (``integration_api.check``: a peer in INTEGRATION_CLIENTS, the bearer
       token, a known path, GET or HEAD). The request goes on marked as
       checked (the status route answers nothing else); every other one is
       refused there (403/401/404/405/503, one log line).
    2. ``/_health``: from anywhere (the container's HEALTHCHECK).
    3. Everything else is the panel: only peers in ALLOWED_INGRESS_IPS (the
       ingress proxy; not loopback, where Caddy's own proxied requests
       arrive), never a peer of the integration API; websockets are
       refused (the panel has none). The request goes on marked as not
       checked.
    """

    def __init__(self, app_: Any) -> None:
        self.app = app_

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)  # lifespan
            return
        scope = integration_api.normalize_scope(scope)
        path = scope.get("path", "")
        if integration_api.is_integration_path(path):
            decision = integration_api.check(scope, _integration_token, INTEGRATION_CLIENTS)
            if not decision.allowed:
                await integration_api.refuse(scope, send, decision, LOG)
                return
            await self.app(integration_api.mark(scope, True), receive, send)
            return
        scope = integration_api.mark(scope, False)
        if scope["type"] == "http" and path == "/_health":
            await self.app(scope, receive, send)
            return
        peer = _peer(scope)
        if peer not in ALLOWED_CLIENT_IPS or integration_api.peer_allowed(scope, INTEGRATION_CLIENTS):
            LOG.warning(
                "Rejecting request from %s for %s",
                integration_api.sanitize_text(peer or "-", 64),
                integration_api.sanitize_text(path, 120),
            )
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1008})
                return
            await PlainTextResponse(PANEL_FORBIDDEN, status_code=status.HTTP_403_FORBIDDEN)(scope, receive, send)
            return
        if scope["type"] != "http":
            await send({"type": "websocket.close", "code": 1008})
            return
        await self.app(scope, receive, send)


app.add_middleware(PanelGuard)

if (HERE / "static").is_dir():
    app.mount("/static", StaticFiles(directory=str(HERE / "static")), name="static")


# ---------------------------------------------------------------------------
# Routes - read-only
# ---------------------------------------------------------------------------

@app.get("/_health", response_class=PlainTextResponse)
async def health() -> str:
    return "ok"


_NO_STORE = {"Cache-Control": "no-store"}


@app.api_route(integration_api.STATUS_PATH, methods=["GET", "HEAD"], include_in_schema=False)
def integration_status_route(request: Request) -> Response:
    """The integration API's status document (integration_status.py).

    PanelGuard lets a request through to here only after
    integration_api.check allowed it (Home Assistant Core with the token)
    and marks it so; this handler answers nothing else - the second lock,
    so that no routing detail can open it from the panel side."""
    if not integration_api.passed_check(request.scope):
        LOG.warning("Integration status requested without the integration check: refused.")
        return PlainTextResponse("Not found.", status_code=status.HTTP_404_NOT_FOUND, headers=_NO_STORE)
    try:
        payload = integration_status.build()
    except Exception as exc:  # noqa: BLE001 - one line, never a file's content
        LOG.error("Integration status failed: %s", type(exc).__name__)
        return PlainTextResponse("Internal error.", status_code=500, headers=_NO_STORE)
    return JSONResponse(payload, headers=_NO_STORE)


def _public_cert_context() -> dict[str, Any]:
    """Template variables of the "Public certificate" card."""
    status = public_cert.current_status(probe=True)
    return {
        "pc": status,
        "pc_checklist": public_cert.checklist(status),
        "pc_retry_hint": public_cert.retry_hint(status),
        "pc_time": public_cert.local_time,
    }


def _upstream_context() -> dict[str, Any]:
    """Template variables of the "Home Assistant connection" card."""
    settings = upstream.Settings.load()
    return {"hc": upstream.card_context(settings, upstream.load_state(settings) if settings else None)}


def _runtime_json() -> dict[str, Any] | None:
    """runtime.json as it is (the facts of this start; never a secret)."""
    try:
        data = json.loads(public_cert.RUNTIME_FILE.read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


# Sync (def) routes run in the thread pool: they read files and call openssl.
@app.get("/", response_class=HTMLResponse)
def index(request: Request) -> Any:
    """The dashboard. It shows the active clients' bundle passwords (each
    behind a click): never stored by the browser or a cache (no-store)."""
    state = _read_state()
    ca_crt_exists = (CERT_DIR / "mTLS-CA.crt").exists()
    crl_exists = (CERT_DIR / "mTLS-CA.crl").exists()
    flash_error = request.query_params.get("error") or None
    flash_ok = request.query_params.get("ok") or None
    runtime = public_cert.read_runtime()
    bundle_passwords = {
        c["name"]: _bundle_password(c["name"])
        for c in state.get("clients") or []
        if isinstance(c, dict) and c.get("status") == "active" and isinstance(c.get("name"), str)
    }
    return templates.TemplateResponse(
        request,
        "index.html",
        {
            "state": state,
            "ca_crt_exists": ca_crt_exists,
            "crl_exists": crl_exists,
            "flash_error": flash_error,
            "flash_ok": flash_ok,
            # The active clients' bundle passwords (None: no usable file).
            "bundle_passwords": bundle_passwords,
            **_public_cert_context(),
            **_upstream_context(),
            # The facts of this start: the "Local network" card, the
            # app's configuration folder (the certificate copies).
            "lan_rt": runtime,
            "rt": runtime,
            # The "Header authentication" card (name, key length - never
            # the key).
            "ha": headerauth.card_context(_runtime_json()),
            # The "Custom Caddy configuration" card (only when files
            # counted or were ignored).
            "cc": customconf.card_context(customconf.read_state()),
        },
        headers=_NO_STORE,
    )


@app.get("/public-cert", response_class=HTMLResponse)
def public_cert_card(request: Request) -> Any:
    """The "Public certificate" card alone (the dashboard reloads it every
    30 s)."""
    return templates.TemplateResponse(request, "_public_cert.html", _public_cert_context())


@app.get("/upstream", response_class=HTMLResponse)
def upstream_card(request: Request) -> Any:
    """The "Home Assistant connection" card alone (reloaded every 30 s)."""
    return templates.TemplateResponse(request, "_upstream.html", _upstream_context())


@app.get("/api/upstream")
def api_upstream() -> dict[str, Any]:
    settings = upstream.Settings.load()
    state = upstream.load_state(settings) if settings else None
    return {
        "card": upstream.card_state(settings, state) if settings else "unknown",
        "option": settings.option if settings else None,
        "target": settings.target if settings else None,
        "state": None if state is None else {
            "result": state.result,
            "decisive": state.decisive,
            "mode": state.mode,
            "running": state.running_mode,
            "applied": state.applied,
            "reload_error": state.reload_error,
            "hidden_at_runtime": state.hidden_at_runtime,
            "reachable": state.reachable,
            "source_address": state.source_address,
            "checked_at": state.checked_at,
            "error": state.error,
        },
    }


@app.get("/api/public-cert")
def api_public_cert() -> dict[str, Any]:
    status = public_cert.current_status(probe=True)
    cert = status.certificate
    err = status.last_error
    return {
        "state": status.state,
        "domain": status.domain,
        "certificate": None if cert is None else {
            "issuer": cert.issuer,
            "subject_cn": cert.subject_cn,
            "not_after": cert.not_after.isoformat(),
            "days_left": cert.days_left(status.now),
            "fingerprint_sha256": cert.fingerprint_sha256,
            "served": status.served,
        },
        "last_error": None if err is None else {
            "ts": err.ts, "logger": err.logger, "text": err.text,
        },
        "challenges": [
            {"type": c.challenge_type, "ts": c.ts, "text": c.text} for c in status.challenges
        ],
        "next_attempt": status.next_attempt,
        "http_host_port": status.runtime.http_host_port if status.runtime else None,
        "https_host_port": status.runtime.https_host_port if status.runtime else None,
        "checklist": public_cert.checklist(status),
    }


@app.get("/api/state")
async def api_state() -> dict[str, Any]:
    return _read_state()


@app.get("/download/ca")
async def download_ca():
    p = CERT_DIR / "mTLS-CA.crt"
    if not p.exists():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "CA certificate not found")
    return FileResponse(str(p), media_type="application/x-pem-file", filename="mTLS-CA.crt")


@app.get("/download/crl")
async def download_crl():
    p = CERT_DIR / "mTLS-CA.crl"
    if not p.exists():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "CRL not found")
    return FileResponse(str(p), media_type="application/pkix-crl", filename="mTLS-CA.crl")


@app.get("/download/client/{name}")
async def download_client(name: str):
    name = _validate_client_name(name)
    p = CERT_DIR / f"mTLS-client-{name}.p12"
    if not p.exists():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "client bundle not found")
    return FileResponse(
        str(p),
        media_type="application/x-pkcs12",
        filename=f"mTLS-client-{name}.p12",
    )


# ---------------------------------------------------------------------------
# Routes - mutations
# ---------------------------------------------------------------------------

def _redirect_home(
    request: Request,
    *,
    error: str | None = None,
    ok: str | None = None,
) -> RedirectResponse:
    """Redirect back to the dashboard, staying inside the ingress iframe.

    Home Assistant's Supervisor proxies ingress traffic and adds the
    ``X-Ingress-Path`` header (e.g. ``/api/hassio_ingress/<token>``).
    A bare ``Location: /`` would resolve at the parent origin and break
    the iframe out to the HA root, so we prepend the ingress prefix when
    present.

    An ``error`` or ``ok`` flash message is forwarded as a query string
    parameter and rendered as a banner on the dashboard.
    """
    ingress_prefix = request.headers.get("X-Ingress-Path", "").rstrip("/")
    qs = ""
    params: dict[str, str] = {}
    if error:
        params["error"] = error
    if ok:
        params["ok"] = ok
    if params:
        qs = "?" + urlencode(params)
    return RedirectResponse(
        url=f"{ingress_prefix}/{qs}",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@app.post("/api/clients")
async def add_client(request: Request, name: str = Form(...)):
    err = _client_name_error(name)
    if err:
        raise FlashError(err)
    name = name.strip()

    existing = _find_client(_read_state(), name)
    if existing is not None:
        if existing.get("status") == "revoked":
            raise FlashError(
                f"A client named '{name}' already exists and is revoked. "
                "Choose a different name to create a new client."
            )
        raise FlashError(
            f"A client named '{name}' already exists. "
            "Use Regenerate to rotate it, or choose a different name."
        )
    if (CERT_DIR / f"mTLS-client-{name}.p12").exists():
        # Defensive: state and disk are out of sync.
        raise FlashError(
            f"A certificate file for '{name}' already exists on disk. "
            "Choose a different name."
        )

    rc, _, err_out = _bash_invoke(
        f"generate_client_cert {shlex.quote(name)}\n"
        f"state_refresh_client {shlex.quote(name)}\n"
        "state_sync_active_dir\n"
        f"generate_crl\n"
        f"state_refresh_crl\n"
    )
    if rc != 0:
        LOG.error("add_client('%s') failed: %s", name, err_out.strip())
        raise FlashError(
            f"Failed to create client '{name}'. See app logs for details."
        )

    result = _caddy_reload()
    if not result.ok:
        LOG.error("caddy reload after add_client failed: %s", result.message)
        raise FlashError(
            f"Client '{name}' was created, but {_reload_problem(result.banner)}"
        )
    return _applied(request, f"Client '{name}' created.", result)


@app.post("/api/clients/{name}/revoke")
async def revoke_client(request: Request, name: str, reason: str = Form("unspecified")):
    err = _client_name_error(name)
    if err:
        raise FlashError(err)
    name = name.strip()
    existing = _find_client(_read_state(), name)
    if existing is None and not (CERT_DIR / f"mTLS-client-{name}.crt").exists():
        raise FlashError(f"Client '{name}' was not found.")
    if existing is not None and existing.get("status") == "revoked":
        raise FlashError(f"Client '{name}' is already revoked.")
    # The helper revokes the client's own certificate file; the serial is
    # only needed when that file is missing (fallback: the CA database's
    # copy in ca-db/newcerts).
    serial = str((existing or {}).get("serial") or "")

    rc, _, err_out = _bash_invoke(
        f"revoke_client_by_name {shlex.quote(name)} {shlex.quote(reason)} {shlex.quote(serial)}\n"
        f"state_mark_revoked {shlex.quote(name)} {shlex.quote(reason)}\n"
        f"generate_crl\n"
        f"state_refresh_crl\n"
    )
    if rc != 0:
        LOG.error("revoke_client('%s') failed: %s", name, err_out.strip())
        raise FlashError(
            f"Failed to revoke client '{name}'. See app logs for details."
        )

    result = _caddy_reload()
    if not result.ok:
        LOG.error("caddy reload after revoke_client failed: %s", result.message)
        raise FlashError(
            f"Client '{name}' was revoked, but {_reload_problem(result.banner)}"
        )
    return _applied(request, f"Client '{name}' revoked.", result)


@app.post("/api/clients/{name}/regenerate")
async def regenerate_client(request: Request, name: str):
    """Revoke the existing cert (if active) and issue a new one under the same name."""
    err = _client_name_error(name)
    if err:
        raise FlashError(err)
    name = name.strip()
    crt = CERT_DIR / f"mTLS-client-{name}.crt"
    p12 = CERT_DIR / f"mTLS-client-{name}.p12"

    existing = _find_client(_read_state(), name)
    if existing is None or existing.get("status") != "active":
        raise FlashError(
            f"Cannot regenerate '{name}': no active client with this name."
        )
    serial = str(existing.get("serial") or "")

    # Revoke the old serial in the CA db / CRL but keep the client's state
    # entry "active" - the user is rotating, not removing. (The helper revokes
    # the certificate file, or the CA database's copy of the serial if the
    # file is missing.)
    snippet = (
        f"revoke_client_by_name {shlex.quote(name)} superseded {shlex.quote(serial)}\n"
    )
    # Remove the previous on-disk artefacts so generate_client_cert will issue
    # fresh - a new certificate, a new bundle and a new password.
    password_file = CERT_DIR / f"mTLS-client-{name}{BUNDLE_PASSWORD_SUFFIX}"
    snippet += (
        f"rm -f {shlex.quote(str(crt))} {shlex.quote(str(p12))} {shlex.quote(str(password_file))} "
        f"{shlex.quote(str(CERT_DIR / f'mTLS-client-{name}.key'))}\n"
        f"generate_client_cert {shlex.quote(name)}\n"
        f"state_refresh_client {shlex.quote(name)}\n"
        "state_sync_active_dir\n"
        f"generate_crl\n"
        f"state_refresh_crl\n"
    )
    rc, _, err_out = _bash_invoke(snippet)
    if rc != 0:
        LOG.error("regenerate_client('%s') failed: %s", name, err_out.strip())
        raise FlashError(
            f"Failed to regenerate client '{name}'. See app logs for details."
        )

    result = _caddy_reload()
    if not result.ok:
        LOG.error("caddy reload after regenerate_client failed: %s", result.message)
        raise FlashError(
            f"Client '{name}' was regenerated, but {_reload_problem(result.banner)}"
        )
    return _applied(request, f"Client '{name}' regenerated.", result)


_CHECK_RESULT = {
    "accepted": "{Name} accepts this app as a reverse proxy: visitor addresses are passed on.",
    "strip": "{Name} does not trust this app as a reverse proxy: visitor addresses are not passed on.",
    "broken": "{Name} does not trust this app as a reverse proxy: every request is answered 400.",
    "never": "Checked. Visitor addresses are not passed on (forwarded_headers: never).",
    "unreachable": "{Name} {down} ({down_detail}): {effect}.",
    "unknown": "Checked; the result is not known yet.",
}


@app.post("/api/upstream/check")
def check_upstream(request: Request):
    """ "Check again": the test request (Home Assistant logs one line if it
    refuses it), switch the forwarding mode if needed, reload Caddy."""
    settings = upstream.Settings.load()
    if settings is None:
        raise FlashError("The app has not finished starting yet; try again in a moment.")
    try:
        outcome = upstream.check(settings, test=True)
    except TimeoutError:
        raise FlashError("Another check is running; try again in a moment.") from None
    name_start = upstream.upstream_name(settings, start=True)
    if outcome.reload_error:
        LOG.error("caddy reload for the forwarding mode failed: %s", outcome.reload_error)
        raise FlashError(
            f"Applying the forwarding mode {outcome.state.mode} failed: Caddy could not be "
            f"reloaded ({outcome.reload_error[:300]}). Caddy keeps mode "
            f"{outcome.state.running_mode}; the app retries."
        )
    if outcome.probe is not None and outcome.probe.result == upstream.SLOW:
        raise FlashError(
            f"{name_start} did not answer in time ({outcome.probe.error}); nothing changed. "
            "Try again in a moment."
        )
    down, down_detail = upstream.unreachable_reason(outcome.state)
    message = _CHECK_RESULT.get(outcome.card, _CHECK_RESULT["unknown"]).format(
        Name=name_start,
        down=down,
        down_detail=down_detail,
        effect=upstream.unreachable_effect(outcome.state.error_kind),
    )
    if outcome.switched:
        message += f" Forwarding mode: {outcome.previous_mode} -> {outcome.state.running_mode}."
    if outcome.card in ("unreachable", upstream.RELOAD_FAILED):
        raise FlashError(message)
    return _redirect_home(request, ok=message)


@app.post("/api/ca/regenerate")
async def regenerate_ca(request: Request, confirm: str = Form(...)):
    """Wipe everything and regenerate the CA + the active clients.

    Guarded by the user typing the literal string `REGENERATE-CA`.

    Only clients with status ``active`` get new certificates. Revoked clients
    stay in state.json as history (status, serial and reason of the old CA;
    their files are wiped with the rest) - they are never re-issued, and
    their names stay taken.
    """
    if confirm != "REGENERATE-CA":
        raise FlashError(
            "CA regeneration was not confirmed. Type REGENERATE-CA exactly to proceed."
        )
    domain = os.environ.get("DOMAIN", "")
    if not domain:
        LOG.error("regenerate_ca: DOMAIN env var not set")
        raise FlashError(
            "Cannot regenerate CA: the DOMAIN configuration option is not set."
        )

    clients = [
        c
        for c in _read_state().get("clients", [])
        if isinstance(c, dict) and isinstance(c.get("name"), str) and c["name"]
    ]
    reissue: list[str] = []
    previous: list[dict[str, Any]] = []
    for c in clients:
        if c.get("status") != "active":
            previous.append(c)  # history: kept as it is
        elif _client_name_error(c["name"]) is None and c["name"] not in reissue:
            reissue.append(c["name"])
            previous.append(c)
        else:
            LOG.warning(
                "regenerate_ca: not re-issuing client %r (invalid or duplicate name)",
                c["name"],
            )

    # The previous client list goes to the shell helper as a file: no size
    # limit of a command-line argument applies.
    with tempfile.NamedTemporaryFile(
        "w", prefix="cert-mgr-clients-", suffix=".json", delete=False
    ) as fh:
        json.dump(previous, fh)
        previous_file = fh.name

    snippet = (
        "wipe_cert_dir\n"
        "state_reset\n"
        "generate_ca\n"
        "state_refresh_ca\n"
    )
    for cname in reissue:
        snippet += f"generate_client_cert {shlex.quote(cname)}\n"
        snippet += f"state_refresh_client {shlex.quote(cname)}\n"
    snippet += (
        f"state_restore_clients {shlex.quote(previous_file)}\n"
        "state_sync_active_dir\n"
        "generate_crl\n"
        "state_refresh_crl\n"
    )
    try:
        rc, _, err_out = _bash_invoke(snippet)
    finally:
        os.unlink(previous_file)
    if rc != 0:
        LOG.error("regenerate_ca failed: %s", err_out.strip())
        raise FlashError(
            "Failed to regenerate the CA. See app logs for details."
        )

    result = _caddy_reload()
    if not result.ok:
        LOG.error("caddy reload after regenerate_ca failed: %s", result.message)
        raise FlashError(
            f"CA was regenerated, but {_reload_problem(result.banner)}"
        )
    return _applied(request, "CA regenerated.", result)

