"""
Caddy mTLS Proxy - the status document of the integration API.

``GET /integration/v1/status`` (app.py; access rules in integration_api.py)
answers the companion integration "Caddy mTLS Proxy" with what the panel
knows, read-only and without a live probe (the endpoint must answer fast):

    {"api": 1, "app": "caddy_mtls",
     "domain": "home.example.com", "mtls_enabled": true,
     "public_certificate": {"state": "ok", "not_after": "...", "issuer": "..."},
     "ca": {"not_after": "..."},
     "clients": {"active": 2, "revoked": 1, "next_expiry": "..."},
     "upstream": {"state": "accepted"},
     "problem": false, "messages": []}

* ``public_certificate.state``: ``public_cert.Status.state`` (ok,
  renewal_failing, missing, pending, unknown); ``not_after`` and ``issuer``
  are null without a certificate.
* ``upstream.state``: ``upstream.card_state`` (accepted, strip, broken,
  never, unreachable, reload_failed, too_slow, unknown); ``unknown`` while
  there are no settings (init-caddy has not run).
* ``clients``: the active and revoked client certificates of state.json and
  the earliest ``not_after`` of the active ones.
* Times: ISO 8601 in UTC with the offset (``+00:00``), or null.
* ``problem``: the conditions for which monitor.py raises a persistent
  notification today, plus an unreachable upstream (DESIGN 7.2): no valid
  public certificate (state ``missing``), every request answered 400
  (``broken``), the upstream unreachable, a forwarding mode Caddy could not
  apply (``reload_failed``), visitor addresses hidden at run time because
  the upstream stopped trusting the app, the custom Caddyfile snippets
  rejected. ``messages`` explains each in one short sentence.

No secrets: the document is assembled from named fields only (never a whole
file, never an error text of Caddy, the ACME server or a custom snippet:
those can quote a key, a password or the e-mail address); every text is
sanitised and length-limited, and as a second line of defence the values of
the options of type password and the e-mail option and the password of
every client's .p12 bundle (its password file in CERT_DIR, since 3.1.0) are
redacted from it and anything that looks like an e-mail address is removed.

Standard library only (the panel's FastAPI is not needed to build it).
"""
from __future__ import annotations

import json
import os
import re
import stat
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import customconf
import integration_api
import public_cert
import upstream

#: The app's slug without the repository ID (the payload's ``app``) and the
#: integration's domain = the discovery service (config.yaml ``discovery``).
APP_SLUG = "caddy_mtls"
DISCOVERY_SERVICE = "caddy_mtls"

STATE_FILE = Path(os.environ.get("STATE_FILE", "/data/state.json"))
OPTIONS_FILE = Path(os.environ.get("CADDY_MTLS_OPTIONS_FILE", "/data/options.json"))
#: The client certificates and their bundles (cert-helpers.sh).
CERT_DIR = Path(os.environ.get("CERT_DIR", "/data/certs"))
#: The options of type password in config.yaml, and the e-mail address.
SECRET_OPTIONS = ("dns_api_token", "header_auth_key", "email")
#: The endings of a bundle's password file and of its temporary file while
#: it is written (cert-helpers.sh; app.py has the same).
BUNDLE_PASSWORD_SUFFIX = ".p12.password"
BUNDLE_PASSWORD_FILES = (f"mTLS-client-*{BUNDLE_PASSWORD_SUFFIX}", f"mTLS-client-*{BUNDLE_PASSWORD_SUFFIX}.tmp")
#: Something that looks like an e-mail address (second line of defence).
_EMAIL_RE = re.compile(r"[^\s@<>()\"',;:]+@[^\s@<>()\"',;:]+")
#: An ACME problem type as public_cert parses it ("connection", "dns", ...).
_PROBLEM_TYPE_RE = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{0,40}")
TEXT_MAX = 200


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def iso_utc(value: Any) -> str | None:
    """An ISO 8601 time in UTC with the offset (seconds), or None. Takes a
    datetime or the text state.sh writes ("2027-03-01T12:00:00Z")."""
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str) and value.strip():
        try:
            dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def _bundle_passwords(cert_dir: Path) -> list[str]:
    """The first line of every bundle password file (and temporary one)
    in CERT_DIR, whatever it holds: regular files only, links not followed,
    at most 4 KiB read of each."""
    values: list[str] = []
    try:
        paths = sorted({p for pattern in BUNDLE_PASSWORD_FILES for p in cert_dir.glob(pattern)})
    except OSError:
        return values
    for path in paths:
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
        except OSError:
            continue
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                continue
            data = os.read(fd, 4096)
        except OSError:
            continue
        finally:
            os.close(fd)
        value = data.split(b"\n", 1)[0].decode("utf-8", "replace").strip()
        if value:
            values.append(value)
    return values


def secret_values(options_file: Path | None = None, cert_dir: Path | None = None) -> list[str]:
    """The values that must never appear in the document: the options of
    type password and the e-mail address (options.json), and the password
    of every client's .p12 bundle (its password file in CERT_DIR)."""
    values: list[str] = []
    options = _read_json(options_file or OPTIONS_FILE)
    if isinstance(options, dict):
        for key in SECRET_OPTIONS:
            value = options.get(key)
            if isinstance(value, str) and value:
                values.append(value)
    values += _bundle_passwords(cert_dir or CERT_DIR)
    return values


def _text(value: Any, secrets: list[str], limit: int = TEXT_MAX) -> str:
    text = integration_api.sanitize_text(value, limit, secrets)
    return _EMAIL_RE.sub("<e-mail>", text)


def _public_certificate(status: public_cert.Status, secrets: list[str]) -> dict[str, Any]:
    cert = status.certificate
    return {
        "state": status.state,
        "not_after": iso_utc(cert.not_after) if cert else None,
        "issuer": _text(cert.issuer, secrets) if cert else None,
    }


def _clients(state: dict[str, Any]) -> dict[str, Any]:
    clients = [c for c in state.get("clients") or [] if isinstance(c, dict)]
    active = [c for c in clients if c.get("status") == "active"]
    revoked = [c for c in clients if c.get("status") == "revoked"]
    expiries = [t for t in (iso_utc(c.get("not_after")) for c in active) if t]
    return {
        "active": len(active),
        "revoked": len(revoked),
        "next_expiry": min(expiries, key=lambda t: datetime.fromisoformat(t)) if expiries else None,
    }


def _ca(state: dict[str, Any]) -> dict[str, Any]:
    ca = state.get("ca")
    return {"not_after": iso_utc(ca.get("not_after")) if isinstance(ca, dict) else None}


def _public_cert_message(status: public_cert.Status, secrets: list[str]) -> str | None:
    if status.state != "missing":
        return None
    domain = _text(status.domain or "the domain", secrets, 100)
    ptype = status.last_error.problem_type if status.last_error else ""
    if ptype and _PROBLEM_TYPE_RE.fullmatch(ptype):
        return f"No public certificate for {domain} (last ACME error: {ptype}); the app's panel shows the details."
    return f"No public certificate for {domain}; the app's panel shows why."


def _upstream_messages(settings: upstream.Settings, state: upstream.State | None, card: str,
                       secrets: list[str]) -> list[str]:
    name = _text(upstream.upstream_name(settings, start=True), secrets, 80)
    out: list[str] = []
    if card == "broken":
        out.append(f"{name} refuses the proxied requests: every request is answered 400 "
                   "(it does not trust the app as a reverse proxy).")
    elif card == upstream.UNREACHABLE:
        down, detail = upstream.unreachable_reason(state)
        effect = upstream.unreachable_effect(state.error_kind if state else "")
        out.append(f"{name} {down} ({_text(detail, secrets, 60)}): {effect}.")
    elif card == upstream.RELOAD_FAILED and state is not None:
        out.append(f"Applying the forwarding mode {state.mode} failed: Caddy could not be reloaded "
                   f"and keeps mode {state.running_mode}.")
    if upstream.is_hidden(state):
        out.append(f"{name} no longer trusts the app as a reverse proxy: visitor addresses are hidden.")
    return out


def _custom_message(state: dict[str, Any]) -> str | None:
    if state.get("state") != "rejected":
        return None
    if state.get("dropped_at"):
        text = ("Your custom Caddyfile snippets are not in use: Caddy could not reload with them, "
                "so the app dropped them until its next start.")
    else:
        text = "Your custom Caddyfile snippets are not in use: Caddy or the app's integrity check rejected them."
    error_file = state.get("error_file")
    if isinstance(error_file, str) and error_file in customconf.FILES:
        text += f" File: {error_file}."
    return text


def build(now: float | None = None) -> dict[str, Any]:
    """The status document (see the module docstring)."""
    secrets = secret_values()
    runtime_file = public_cert.RUNTIME_FILE
    runtime = public_cert.read_runtime(runtime_file)
    raw_runtime = _read_json(runtime_file)
    raw_runtime = raw_runtime if isinstance(raw_runtime, dict) else {}

    pc = public_cert.current_status(now=now, probe=False)

    settings = upstream.Settings.load(runtime_file)
    up_state = upstream.load_state(settings) if settings else None
    card = upstream.card_state(settings, up_state) if settings else upstream.UNKNOWN

    state = _read_json(STATE_FILE)
    state = state if isinstance(state, dict) else {}
    custom = customconf.read_state()

    messages: list[str] = []
    problem = False
    if (message := _public_cert_message(pc, secrets)) is not None:
        problem = True
        messages.append(message)
    if settings is not None:
        up_messages = _upstream_messages(settings, up_state, card, secrets)
        if card in ("broken", upstream.UNREACHABLE, upstream.RELOAD_FAILED) or upstream.is_hidden(up_state):
            problem = True
        messages += up_messages
    if (message := _custom_message(custom)) is not None:
        problem = True
        messages.append(message)

    mtls = raw_runtime.get("mtls_enabled")
    payload = integration_api.base_payload(APP_SLUG, problem, messages, secrets)
    messages_out = [_EMAIL_RE.sub("<e-mail>", m) for m in payload.pop("messages")]
    payload.update({
        # The domain is public (DNS, the certificate): sanitised, not redacted.
        "domain": integration_api.sanitize_text(runtime.domain, 253) if runtime and runtime.domain else None,
        "mtls_enabled": mtls if isinstance(mtls, bool) else None,
        "public_certificate": _public_certificate(pc, secrets),
        "ca": _ca(state),
        "clients": _clients(state),
        "upstream": {"state": card},
        "messages": messages_out,
    })
    # Keep the order of DESIGN 7.2: the common keys problem/messages last.
    payload["problem"] = payload.pop("problem")
    payload["messages"] = payload.pop("messages")
    return payload
