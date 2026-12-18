"""Tests of the integration API of the panel (DESIGN 7): the status document
(integration_status.py) in every state the panel knows and without any
secret, and its wiring into the panel (app.py: PanelGuard, the status route,
the token and the announcer at the start).

The status document needs the standard library and openssl only. The wiring
tests drive the real FastAPI app (the panel's virtualenv: requirements.txt);
without it they are skipped - unless CADDY_MTLS_TESTS_REQUIRE_PANEL=1 (CI),
which turns a missing dependency into a failure. They call the ASGI app
directly with the scope uvicorn would build (so that the TCP peer can be
Home Assistant Core, the ingress proxy or another app), and once through a
real uvicorn server on 127.0.0.1 with raw request targets.

Runs against the repository's panel, or the installed one with CERT_MGR_DIR -
see test_monitor.py. The shared module itself is tested in LinumIQ/ha-shared
(app/tests/).
"""
from __future__ import annotations

import asyncio
import http.client
import json
import logging
import os
import re
import shlex
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

CERT_MGR = Path(
    os.environ.get("CERT_MGR_DIR")
    or Path(__file__).resolve().parents[2] / "rootfs" / "usr" / "lib" / "cert-mgr"
)
sys.path.insert(0, str(CERT_MGR))

import customconf  # noqa: E402
import integration_api  # noqa: E402
import integration_status  # noqa: E402
import public_cert  # noqa: E402
import upstream  # noqa: E402

#: The real builder (the wiring tests replace it with a marker payload).
REAL_BUILD = integration_status.build

REQUIRE_PANEL = os.environ.get("CADDY_MTLS_TESTS_REQUIRE_PANEL") == "1"
try:
    import fastapi  # noqa: F401
    import jinja2  # noqa: F401
    import starlette  # noqa: F401
    from starlette.requests import Request
except ImportError:  # pragma: no cover - CI's plain Python job
    if REQUIRE_PANEL:
        raise
    Request = None

try:
    import uvicorn
except ImportError:  # pragma: no cover
    if REQUIRE_PANEL:
        raise
    uvicorn = None

PANEL_DEPS = Request is not None
SKIP_PANEL = "panel dependencies not installed (requirements.txt; CADDY_MTLS_TESTS_REQUIRE_PANEL=1 makes this a failure)"

DOMAIN = "home.example.com"
EMAIL = "owner.private@example.net"
# Secrets of the fixtures: the options of type password, the e-mail option,
# the integration token, the clients' bundle passwords (their password
# files, since 3.1.0) and (written below) the contents of every key file.
P12_PASSWORD = "q4m8z-2fht7-wk9bn-r3pv6"
#: Another client's password, and one in a temporary file (an export that
#: was interrupted).
P12_PASSWORD_OTHER = "h7x2c-m9tq4-bn6wk-z8r3e"
P12_PASSWORD_TMP = "d5gp8-k2wr7-s9nh3-y4tm6"
DNS_TOKEN = "dns-api-token-" + "Q" * 20
HEADER_KEY = "header-key-" + "z" * 40
TOKEN = "IntegrationToken_" + "x" * 30
CORE = ("172.30.32.1", 51000)
INGRESS = ("172.30.32.2", 51000)
OTHER_APP = ("172.30.33.9", 51000)
LOOPBACK = ("127.0.0.1", 51000)


#: The s6 service that starts the panel (in the repository and in the image).
RUN_SCRIPT = CERT_MGR.parents[2] / "etc" / "s6-overlay" / "s6-rc.d" / "cert-mgr" / "run"
#: The app's folder (config.yaml, Dockerfile); absent next to an installed panel.
APP_DIR = CERT_MGR.parents[3]


def uvicorn_command() -> list[str]:
    """The words of the run script's ``exec .../uvicorn ...`` command
    (continuation lines joined, comment lines left out)."""
    lines = [line for line in RUN_SCRIPT.read_text().splitlines() if not line.lstrip().startswith("#")]
    for line in "\n".join(lines).replace("\\\n", " ").splitlines():
        try:
            words = shlex.split(line)
        except ValueError:  # not a simple command line
            continue
        if words[:1] == ["exec"] and any(w.endswith("/uvicorn") for w in words[1:2]):
            return words
    raise AssertionError(f"no 'exec .../uvicorn' command in {RUN_SCRIPT}")


def uvicorn_options_of_the_run_script() -> dict:
    """The uvicorn.Config settings the run script's flags give, for the
    real-server tests: they run the panel the way the image does."""
    words = uvicorn_command()
    return {"proxy_headers": "--no-proxy-headers" not in words,
            "server_header": "--no-server-header" not in words}


_default_allow_list: set[str] | None = None


def panel_default_allow_list() -> set[str]:
    """``ALLOWED_CLIENT_IPS`` as the panel computes it when the environment
    has no ``ALLOWED_INGRESS_IPS`` - as under the Supervisor -, from a fresh
    interpreter that imports app.py (computed once)."""
    global _default_allow_list
    if _default_allow_list is None:
        env = {k: v for k, v in os.environ.items() if k != "ALLOWED_INGRESS_IPS"}
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        code = "import json, app; print(json.dumps(sorted(app.ALLOWED_CLIENT_IPS)))"
        done = subprocess.run([sys.executable, "-B", "-c", code], cwd=CERT_MGR, env=env, capture_output=True,
                              text=True, timeout=120, check=True)
        _default_allow_list = set(json.loads(done.stdout.strip().splitlines()[-1]))
    return set(_default_allow_list)


def config_yaml_value(key: str) -> str:
    """A top-level string of config.yaml: plain, quoted or folded (``>-``)."""
    lines = (APP_DIR / "config.yaml").read_text().splitlines()
    for i, line in enumerate(lines):
        if not line.startswith(f"{key}:"):
            continue
        value = line.partition(":")[2].strip()
        if value in (">", ">-"):
            parts = []
            for follow in lines[i + 1:]:
                if follow and not follow.startswith((" ", "\t")):
                    break
                parts.append(follow.strip())
            return " ".join(p for p in parts if p)
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            return value[1:-1]
        return value
    raise AssertionError(f"config.yaml has no {key}")


def dockerfile_labels() -> dict[str, str]:
    """The key="value" pairs of the Dockerfile's LABEL instruction."""
    text = (APP_DIR / "Dockerfile").read_text()
    match = re.search(r"^LABEL[ \t]*\\\n((?:.*\\\n)*.*\n)", text, re.M)
    if match is None:
        raise AssertionError("no multi-line LABEL instruction in the Dockerfile")
    return dict(re.findall(r'^\s*([\w.-]+)="([^"]*)"', match.group(1), re.M))


def openssl_cert(folder: Path, name: str, subject: str, days: int = 90) -> tuple[Path, Path]:
    """A self-signed EC certificate and its key (openssl, as in the image)."""
    folder.mkdir(parents=True, exist_ok=True)
    crt, key = folder / f"{name}.crt", folder / f"{name}.key"
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes",
         "-days", str(days), "-subj", subject, "-keyout", str(key), "-out", str(crt)],
        check=True, capture_output=True,
    )
    return crt, key


class Fixture:
    """The files the status document is built from, in a temporary folder,
    with the panel modules pointed at them."""

    def __init__(self, test: unittest.TestCase) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        test.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.storage = self.root / "caddy"
        self.acme_log = self.storage / "log" / "acme.log"
        self.acme_log.parent.mkdir(parents=True)
        self.runtime_file = self.root / "runtime.json"
        self.state_file = self.root / "state.json"
        self.upstream_file = self.root / "upstream.json"
        self.custom_file = self.root / "custom.json"
        self.options_file = self.root / "options.json"
        self.cert_dir = self.root / "certs"
        self.key_contents: list[str] = []
        for target, value in (
            (public_cert, ("RUNTIME_FILE", self.runtime_file)),
            (upstream, ("STATE_FILE", self.upstream_file)),
            (customconf, ("STATE_FILE", self.custom_file)),
            (integration_status, ("STATE_FILE", self.state_file)),
            (integration_status, ("OPTIONS_FILE", self.options_file)),
            (integration_status, ("CERT_DIR", self.cert_dir)),
        ):
            patcher = mock.patch.object(target, *value)
            patcher.start()
            test.addCleanup(patcher.stop)
        self.write(self.options_file, {
            "domain": DOMAIN, "email": EMAIL,
            "dns_api_token": DNS_TOKEN, "header_auth_key": HEADER_KEY, "acme_dns_provider": "none",
        })
        # The bundle passwords, as cert-helpers.sh writes them (the password
        # and a line break, mode 600).
        self.cert_dir.mkdir(mode=0o700)
        for name, password in (("alice", P12_PASSWORD), ("bob.p12", P12_PASSWORD_OTHER)):
            self.password_file(f"mTLS-client-{name}.p12.password", password)
        self.password_file("mTLS-client-carol.p12.password.tmp", P12_PASSWORD_TMP)

    def password_file(self, name: str, password: str) -> Path:
        path = self.cert_dir / name
        path.write_text(password + "\n")
        path.chmod(0o600)
        return path

    @staticmethod
    def write(path: Path, data) -> None:
        path.write_text(json.dumps(data))

    def runtime(self, started_ago: float = 600, mtls: bool = True, host: str = "homeassistant") -> None:
        self.write(self.runtime_file, {
            "domain": DOMAIN, "started_at": time.time() - started_ago, "host_ports_known": True,
            "http_host_port": 8080, "https_host_port": 8443, "acme_dns_provider": "none",
            "acme_ca": "", "acme_log": str(self.acme_log), "caddy_storage": str(self.storage),
            "upstream_host": host, "upstream_port": 8123, "mtls_enabled": mtls,
            "forwarded_headers": "auto", "lan_state": "off", "config_slug": "fdbe5e59_caddy_mtls",
            # A stray secret where a careless builder might pick it up.
            "header_auth": {"enabled": True, "name": "X-Custom-PSK", "key_length": 51, "key": HEADER_KEY},
            "access_log": False,
        })

    def certificate(self, days: int = 90, subject: str = "/O=Smoke ACME CA/CN=Smoke R1") -> Path:
        crt, key = openssl_cert(self.storage / "certificates" / "acme-v02" / DOMAIN, DOMAIN, subject, days)
        self.key_contents.append(key.read_text())
        old = time.time() - 300
        os.utime(crt, (old, old))
        return crt

    def acme_error(self, logger: str = "tls.obtain", ago: float = 60) -> None:
        event = {
            "level": "error", "ts": time.time() - ago, "logger": logger,
            "msg": "could not get certificate from issuer", "identifier": DOMAIN,
            "error": (f"HTTP 400 urn:ietf:params:acme:error:invalidContact - contact {EMAIL} rejected; "
                      f"token {DNS_TOKEN}"),
        }
        with self.acme_log.open("a") as fh:
            fh.write(json.dumps(event) + "\n")

    def state(self, clients=None, ca=True) -> None:
        ca_key = self.root / "mTLS-CA.key"
        ca_key.write_text("-----BEGIN PRIVATE KEY-----\nCAKEY" + "k" * 40 + "\n-----END PRIVATE KEY-----\n")
        self.key_contents.append(ca_key.read_text())
        self.write(self.state_file, {
            "version": 2,
            "ca": {"serial": "01", "not_after": "2036-11-27T10:00:00Z", "subject_cn": "Home Assistant mTLS CA",
                   "key_pem": ca_key.read_text()} if ca else None,
            "clients": clients if clients is not None else [],
            "crl_number": 3,
            # Stray secrets that must never be copied.
            "bundle_password": P12_PASSWORD,
        })

    def upstream(self, **fields) -> None:
        data = {"upstream": "homeassistant:8123", "result": "accepted", "decisive": "accepted",
                "mode": "pass", "reachable": True, "source_address": "172.30.33.4",
                "checked_at": time.time() - 30}
        data.update(fields)
        self.write(self.upstream_file, data)

    def custom(self, **fields) -> None:
        data = {"state": "loaded", "files": [{"name": "site.caddy", "bytes": 10}], "ignored": [],
                "error": "", "error_file": None, "folder": "app_configs/fdbe5e59_caddy_mtls/caddy"}
        data.update(fields)
        self.write(self.custom_file, data)

    def secrets(self) -> list[str]:
        return [P12_PASSWORD, P12_PASSWORD_OTHER, P12_PASSWORD_TMP, DNS_TOKEN, HEADER_KEY, EMAIL, TOKEN,
                *self.key_contents,
                *(line for text in self.key_contents for line in text.splitlines() if "BEGIN" not in line
                  and "END" not in line and len(line) > 8)]


class PayloadTests(unittest.TestCase):
    """Every key of the Caddy payload (DESIGN 7.2) for the states the panel
    knows, and no secret in any of them."""

    KEYS = ["api", "app", "domain", "mtls_enabled", "public_certificate", "ca", "clients", "upstream",
            "problem", "messages"]

    def setUp(self):
        self.fx = Fixture(self)

    def build(self) -> dict:
        payload = integration_status.build()
        self.assertEqual(list(payload), self.KEYS)
        self.assertEqual(payload["api"], 1)
        self.assertEqual(payload["app"], "caddy_mtls")
        self.assertIsInstance(payload["problem"], bool)
        self.assertLessEqual(len(payload["messages"]), 5)
        for message in payload["messages"]:
            self.assertIsInstance(message, str)
            self.assertLessEqual(len(message), 200)
        text = json.dumps(payload)
        for secret in self.fx.secrets():
            self.assertNotIn(secret, text)
        self.assertNotIn("@", text)
        for value in (payload["public_certificate"]["not_after"], payload["ca"]["not_after"],
                      payload["clients"]["next_expiry"]):
            if value is not None:
                self.assertTrue(value.endswith("+00:00"), value)
                self.assertIsNotNone(datetime.fromisoformat(value).tzinfo)
        return payload

    def test_no_settings(self):
        """Nothing written yet (init-caddy has not run)."""
        self.assertEqual(self.build(), {
            "api": 1, "app": "caddy_mtls", "domain": None, "mtls_enabled": None,
            "public_certificate": {"state": "unknown", "not_after": None, "issuer": None},
            "ca": {"not_after": None},
            "clients": {"active": 0, "revoked": 0, "next_expiry": None},
            "upstream": {"state": "unknown"},
            "problem": False, "messages": [],
        })

    def test_no_certificate_yet(self):
        self.fx.runtime(started_ago=10)
        self.fx.state()
        payload = self.build()
        self.assertEqual(payload["domain"], DOMAIN)
        self.assertIs(payload["mtls_enabled"], True)
        self.assertEqual(payload["public_certificate"], {"state": "pending", "not_after": None, "issuer": None})
        self.assertFalse(payload["problem"])
        self.assertEqual(payload["upstream"], {"state": "unknown"})

    def test_missing_certificate(self):
        self.fx.runtime(started_ago=600)
        payload = self.build()
        self.assertEqual(payload["public_certificate"], {"state": "missing", "not_after": None, "issuer": None})
        self.assertTrue(payload["problem"])
        self.assertEqual(payload["messages"],
                         [f"No public certificate for {DOMAIN}; the app's panel shows why."])

    def test_missing_with_acme_error_names_only_the_problem_type(self):
        """The ACME error text quotes the e-mail address (and here a token):
        only its problem type goes into the message."""
        self.fx.runtime(started_ago=600)
        self.fx.acme_error()
        payload = self.build()
        self.assertEqual(payload["public_certificate"]["state"], "missing")
        self.assertEqual(payload["messages"], [
            f"No public certificate for {DOMAIN} (last ACME error: invalidContact); "
            "the app's panel shows the details."])

    def test_acme_problem_type_that_is_not_one_is_not_quoted(self):
        """The problem type comes from Caddy's log as free text: only
        something shaped like an ACME problem type is named; anything else
        (spaces, markup, an address) gives the sentence without it."""
        self.fx.runtime(started_ago=600)
        for ptype in ("urn:ietf:params:acme:error:bad type <b>call +43 000</b>", "visit https://x.example/renew",
                      "a" * 60, "urn:ietf:params:acme:error:", "-leading-dash"):
            with self.subTest(ptype=ptype):
                event = {"level": "error", "ts": time.time() - 30, "logger": "tls.obtain",
                         "msg": "could not get certificate from issuer", "identifier": DOMAIN,
                         "problem": {"type": ptype, "detail": "nope"}}
                self.fx.acme_log.write_text(json.dumps(event) + "\n")
                payload = self.build()
                self.assertEqual(payload["messages"], [f"No public certificate for {DOMAIN}; the app's panel shows why."])
        event["problem"]["type"] = "urn:ietf:params:acme:error:rateLimited"
        self.fx.acme_log.write_text(json.dumps(event) + "\n")
        self.assertEqual(self.build()["messages"], [
            f"No public certificate for {DOMAIN} (last ACME error: rateLimited); the app's panel shows the details."])

    def test_an_email_address_in_a_text_field_is_removed(self):
        """An address that is not one of the options' values (here in the
        certificate's issuer) is still removed from the texts: the second
        line of defence behind the redaction of the option values."""
        self.fx.runtime()
        self.fx.upstream()
        self.fx.certificate(subject="/O=Ops team-ops@ca.example.org/CN=R9")
        payload = self.build()
        self.assertEqual(payload["public_certificate"]["issuer"], "Ops <e-mail> (R9)")

    def test_an_email_address_in_a_message_is_removed(self):
        """Every message goes through the e-mail filter once more when the
        document is put together, also one whose builder forgot it (here a
        builder replaced by one that quotes an address)."""
        self.fx.runtime()
        self.fx.certificate()
        self.fx.custom(state="rejected", error_file="site.caddy")
        with mock.patch.object(integration_status, "_custom_message",
                               return_value="Snippets rejected; ask other.person@mail.example or <x@y.example>."):
            payload = self.build()
        self.assertEqual(payload["messages"], ["Snippets rejected; ask <e-mail> or <<e-mail>>."])

    def test_valid_certificate(self):
        self.fx.runtime()
        self.fx.state(clients=[])
        self.fx.upstream()
        crt = self.fx.certificate(days=90)
        payload = self.build()
        pc = payload["public_certificate"]
        self.assertEqual(pc["state"], "ok")
        self.assertEqual(pc["issuer"], "Smoke ACME CA (Smoke R1)")
        expected = public_cert.parse_certificate(crt).not_after
        self.assertEqual(datetime.fromisoformat(pc["not_after"]), expected)
        self.assertEqual(payload["upstream"], {"state": "accepted"})
        self.assertFalse(payload["problem"])
        self.assertEqual(payload["messages"], [])

    def test_renewal_failing(self):
        """A valid certificate whose renewal fails: the state as the panel has
        it; not a problem (the certificate is valid, DESIGN 7.2)."""
        self.fx.runtime()
        self.fx.upstream()
        self.fx.certificate()
        self.fx.acme_error(logger="tls.renew", ago=5)
        payload = self.build()
        self.assertEqual(payload["public_certificate"]["state"], "renewal_failing")
        self.assertIsNotNone(payload["public_certificate"]["not_after"])
        self.assertFalse(payload["problem"])

    def test_no_live_probe(self):
        """The endpoint answers fast: never public_cert's TLS probe."""
        self.fx.runtime()
        self.fx.certificate()
        with mock.patch.object(public_cert, "probe_fingerprint", side_effect=AssertionError("probed")):
            self.build()

    def test_no_clients(self):
        self.fx.runtime()
        self.fx.state(clients=[])
        payload = self.build()
        self.assertEqual(payload["clients"], {"active": 0, "revoked": 0, "next_expiry": None})
        self.assertEqual(payload["ca"], {"not_after": "2036-11-27T10:00:00+00:00"})

    def test_revoked_clients(self):
        self.fx.runtime()
        self.fx.state(clients=[
            {"name": "alice", "status": "active", "serial": "02", "not_after": "2027-11-27T10:00:00Z"},
            {"name": "bob", "status": "revoked", "serial": "03", "not_after": "2026-12-01T00:00:00Z",
             "revocation_reason": "keyCompromise"},
            {"name": "carol", "status": "active", "serial": "04", "not_after": "2027-06-01T08:30:00+02:00"},
            {"name": "dave", "status": "revoked", "serial": "05", "not_after": None},
            {"name": "broken", "status": "active", "serial": "06", "not_after": "not a date"},
            "garbage",
        ])
        payload = self.build()
        self.assertEqual(payload["clients"], {"active": 3, "revoked": 2,
                                              "next_expiry": "2027-06-01T06:30:00+00:00"})

    def test_upstream_states(self):
        cases = {
            # card: (upstream.json fields, problem, message start)
            "accepted": ({}, False, None),
            "strip": (dict(result="refused", decisive="refused", mode="strip"), False, None),
            "broken": (dict(result="refused", decisive="refused", mode="pass"), True,
                       "Home Assistant refuses the proxied requests: every request is answered 400"),
            "unreachable": (dict(result="unreachable", reachable=False, error="[Errno 111] Connection refused",
                                 error_kind="connect"), True,
                            "Home Assistant does not answer ([Errno 111] Connection refused): visitors get 502"),
            "reload_failed": (dict(mode="strip", running="pass", applied=False,
                                   reload_error=f"Error: loading config {HEADER_KEY}"), True,
                              "Applying the forwarding mode strip failed: Caddy could not be reloaded and keeps "
                              "mode pass."),
            "too_slow": (dict(result="unknown", decisive=None, slow_tests=3), False, None),
            "unknown": (dict(result="unknown", decisive=None, reachable=None), False, None),
        }
        self.fx.runtime()
        self.fx.certificate()
        for card, (fields, problem, message) in cases.items():
            with self.subTest(card=card):
                self.fx.upstream(**fields)
                payload = self.build()
                self.assertEqual(payload["upstream"], {"state": card})
                self.assertIs(payload["problem"], problem)
                if message:
                    self.assertEqual(len(payload["messages"]), 1)
                    self.assertTrue(payload["messages"][0].startswith(message), payload["messages"])
                else:
                    self.assertEqual(payload["messages"], [])

    def test_upstream_never(self):
        self.fx.runtime()
        data = json.loads(self.fx.runtime_file.read_text()) | {"forwarded_headers": "never"}
        self.fx.write(self.fx.runtime_file, data)
        self.fx.upstream(result="refused", decisive="refused", mode="strip")
        payload = self.build()
        self.assertEqual(payload["upstream"], {"state": "never"})

    def test_addresses_hidden_at_run_time(self):
        """The monitor's "addresses hidden" notification: a problem."""
        self.fx.runtime()
        self.fx.certificate()
        self.fx.upstream(result="refused", decisive="refused", mode="strip", hidden_at_runtime=True)
        payload = self.build()
        self.assertEqual(payload["upstream"], {"state": "strip"})
        self.assertTrue(payload["problem"])
        self.assertEqual(payload["messages"], [
            "Home Assistant no longer trusts the app as a reverse proxy: visitor addresses are hidden."])

    def test_other_upstream_is_named(self):
        self.fx.runtime(host="192.0.2.10")
        self.fx.certificate()
        self.fx.upstream(upstream="192.0.2.10:8123", result="refused", decisive="refused", mode="pass")
        payload = self.build()
        self.assertEqual(payload["upstream"], {"state": "broken"})
        self.assertTrue(payload["messages"][0].startswith("The upstream 192.0.2.10:8123 refuses"))

    def test_custom_snippets_rejected(self):
        self.fx.runtime()
        self.fx.certificate()
        self.fx.custom(state="rejected", error_file="site.caddy",
                       error=f"adapting config: basicauth {HEADER_KEY} at caddy/site.caddy:2 mail {EMAIL}")
        payload = self.build()
        self.assertTrue(payload["problem"])
        self.assertEqual(payload["messages"], [
            "Your custom Caddyfile snippets are not in use: Caddy or the app's integrity check rejected them. "
            "File: site.caddy."])
        self.fx.custom(state="rejected", error_file="../../etc/passwd", dropped_at=time.time(),
                       error=f"open /config/caddy/{DNS_TOKEN}: no such file")
        payload = self.build()
        self.assertEqual(payload["messages"], [
            "Your custom Caddyfile snippets are not in use: Caddy could not reload with them, so the app dropped "
            "them until its next start."])
        self.fx.custom(state="loaded")
        self.assertFalse(self.build()["problem"])

    def test_everything_wrong_at_once(self):
        self.fx.runtime(started_ago=600)
        self.fx.acme_error()
        # Back to pass failed: Caddy still runs strip, addresses hidden.
        self.fx.upstream(result="accepted", decisive="accepted", mode="pass", running="strip", applied=False,
                         hidden_at_runtime=True)
        self.fx.custom(state="rejected", error_file="lan.caddy", error="x")
        payload = self.build()
        self.assertTrue(payload["problem"])
        self.assertEqual(payload["upstream"], {"state": "reload_failed"})
        self.assertEqual(payload["messages"], [
            f"No public certificate for {DOMAIN} (last ACME error: invalidContact); "
            "the app's panel shows the details.",
            "Applying the forwarding mode pass failed: Caddy could not be reloaded and keeps mode strip.",
            "Home Assistant no longer trusts the app as a reverse proxy: visitor addresses are hidden.",
            "Your custom Caddyfile snippets are not in use: Caddy or the app's integrity check rejected them. "
            "File: lan.caddy.",
        ])

    def test_mtls_off(self):
        self.fx.runtime(mtls=False)
        self.assertIs(self.build()["mtls_enabled"], False)

    def test_iso_utc(self):
        self.assertEqual(integration_status.iso_utc("2027-03-01T12:00:00Z"), "2027-03-01T12:00:00+00:00")
        self.assertEqual(integration_status.iso_utc("2027-03-01T12:00:00"), "2027-03-01T12:00:00+00:00")
        self.assertEqual(integration_status.iso_utc("2027-03-01T13:00:00+01:00"), "2027-03-01T12:00:00+00:00")
        self.assertEqual(integration_status.iso_utc(datetime(2027, 3, 1, 12, 0, 0, 5, tzinfo=timezone.utc)),
                         "2027-03-01T12:00:00+00:00")
        for value in (None, "", "x", 5, "2027-13-01T00:00:00Z"):
            self.assertIsNone(integration_status.iso_utc(value))

    def test_secret_values_cover_every_password_option(self):
        """Every option of type password in config.yaml, the e-mail, and
        every client's bundle password (3.1.0: no password option any more;
        the passwords are in their files)."""
        config = CERT_MGR.parents[3] / "config.yaml"
        if not config.is_file():
            self.skipTest("config.yaml not next to the panel (installed copy)")
        password_options = []
        for line in config.read_text().splitlines():
            key, sep, value = line.strip().partition(":")
            if sep and value.strip() in ("password", "password?", "email", "email?"):
                password_options.append(key)
        self.assertEqual(sorted(password_options), sorted(integration_status.SECRET_OPTIONS))
        self.assertNotIn("client_cert_password", password_options)
        self.assertEqual(sorted(integration_status.secret_values()),
                         sorted([EMAIL, DNS_TOKEN, HEADER_KEY, P12_PASSWORD, P12_PASSWORD_OTHER, P12_PASSWORD_TMP]))

    def test_bundle_passwords_are_redacted(self):
        """A bundle password in a text of the document (here the public
        certificate's issuer) is replaced, whatever its file looks like;
        a link and a folder named like a password file are not read."""
        self.fx.runtime()
        self.fx.upstream()
        self.fx.certificate(subject=f"/O=Issuer {P12_PASSWORD} {P12_PASSWORD_TMP}/CN={P12_PASSWORD_OTHER}")
        payload = self.build()
        self.assertEqual(payload["public_certificate"]["issuer"], "Issuer <redacted> <redacted> (<redacted>)")
        # Only the first line counts (openssl's reading); a file without the
        # line break and one with blanks around the value are read too.
        self.fx.password_file("mTLS-client-dave.p12.password", "  first-line-only  \nsecond line")
        self.fx.password_file("mTLS-client-erin.p12.password", "no-line-break").write_text("no-line-break")
        target = self.fx.password_file("elsewhere.txt", "never-read-through-a-link")
        (self.fx.cert_dir / "mTLS-client-frank.p12.password").symlink_to(target)
        (self.fx.cert_dir / "mTLS-client-gina.p12.password").mkdir()
        values = integration_status.secret_values()
        self.assertIn("first-line-only", values)
        self.assertNotIn("second line", values)
        self.assertIn("no-line-break", values)
        self.assertNotIn("never-read-through-a-link", values)
        # No folder: the options alone.
        self.assertEqual(sorted(integration_status.secret_values(cert_dir=self.fx.root / "missing")),
                         sorted([EMAIL, DNS_TOKEN, HEADER_KEY]))


class PackagingTests(unittest.TestCase):
    """How the image starts the panel and how it is labelled."""

    def test_uvicorn_takes_the_peer_from_the_connection_only(self):
        """PanelGuard decides on scope["client"]: uvicorn must not rewrite it
        from X-Forwarded-For (it would for connections from 127.0.0.1, its
        default FORWARDED_ALLOW_IPS) - and sends no Server header."""
        words = uvicorn_command()
        self.assertEqual(words[2], "app:app")
        self.assertIn("--no-proxy-headers", words)
        self.assertNotIn("--proxy-headers", words)
        self.assertFalse([w for w in words if w.startswith("--forwarded-allow-ips")], words)
        self.assertIn("--no-server-header", words)
        self.assertEqual(uvicorn_options_of_the_run_script(), {"proxy_headers": False, "server_header": False})

    def test_image_labels_are_those_of_config_yaml(self):
        """The publish workflow sets name, description and url from
        config.yaml; a local build (Supervisor, tests) gets the Dockerfile's
        LABEL: both must say the same."""
        if not (APP_DIR / "config.yaml").is_file():
            self.skipTest("config.yaml not next to the panel (installed copy)")
        labels = dockerfile_labels()
        name, description, url = (config_yaml_value(k) for k in ("name", "description", "url"))
        self.assertEqual(description, "Caddy reverse proxy with mutual TLS (mTLS) client certificate "
                                      "authentication and automatic HTTPS via Let's Encrypt.")
        self.assertEqual(labels["io.hass.description"], description)
        self.assertEqual(labels["org.opencontainers.image.description"], description)
        self.assertEqual(labels["io.hass.name"], name)
        self.assertEqual(labels["org.opencontainers.image.title"], name)
        self.assertEqual(labels["io.hass.url"], url)
        self.assertEqual(labels["org.opencontainers.image.url"], url)
        self.assertEqual(labels["org.opencontainers.image.documentation"], f"{url}/blob/main/caddy-mtls/DOCS.md")
        self.assertEqual(labels["io.hass.type"], "app")
        # Only the workflow knows these.
        self.assertNotIn("org.opencontainers.image.revision", labels)
        self.assertNotIn("org.opencontainers.image.created", labels)


# ---------------------------------------------------------------------------
# Wiring (app.py)
# ---------------------------------------------------------------------------

def asgi_scope(method: str, target: str, client, headers=(), kind: str = "http") -> dict:
    """The scope uvicorn builds for a request target: ``path`` is the
    percent-decoded path, ``raw_path`` the bytes as sent."""
    raw_path, _, query = target.partition("?")
    return {
        "type": kind, "asgi": {"version": "3.0", "spec_version": "2.3"}, "http_version": "1.1",
        "method": method, "scheme": "http" if kind == "http" else "ws",
        "path": urllib.parse.unquote(raw_path), "raw_path": raw_path.encode("latin-1"),
        "query_string": query.encode("latin-1"), "root_path": "",
        "headers": [(b"host", b"fdbe5e59-caddy-mtls:8099"), *headers],
        "client": client, "server": ("172.30.33.4", 8099),
    }


async def _call(app_, scope: dict) -> list[dict]:
    sent: list[dict] = []
    delivered = False

    async def receive():
        nonlocal delivered
        if not delivered:
            delivered = True
            if scope["type"] == "websocket":
                return {"type": "websocket.connect"}
            return {"type": "http.request", "body": b"", "more_body": False}
        await asyncio.Event().wait()

    async def send(message):
        sent.append(message)

    await app_(scope, receive, send)
    return sent


class Answer:
    def __init__(self, sent: list[dict]) -> None:
        self.sent = sent
        start = next((m for m in sent if m["type"] == "http.response.start"), None)
        self.status = start["status"] if start else None
        self.headers = {k.decode().lower(): v.decode() for k, v in (start or {}).get("headers", [])}
        self.body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")

    @property
    def is_payload(self) -> bool:
        return b"PAYLOAD-MARKER" in self.body


def bearer(token: str = TOKEN) -> tuple:
    return ((b"authorization", f"Bearer {token}".encode()),)


@unittest.skipUnless(PANEL_DEPS, SKIP_PANEL)
class WiringTests(unittest.TestCase):
    """Every row of DESIGN 7.2's table through the real panel app, from both
    peers, with and without the token."""

    PAYLOAD = {"api": 1, "app": "caddy_mtls", "marker": "PAYLOAD-MARKER"}

    @classmethod
    def setUpClass(cls):
        import app as panel  # noqa: PLC0415 - needs the panel dependencies
        cls.panel = panel

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for name, value in (
            ("_integration_token", TOKEN),
            ("INTEGRATION_CLIENTS", integration_api.parse_clients("172.30.32.1")),
            # The panel's own default, as under the Supervisor (the ingress
            # proxy only); a test that needs loopback adds it, as the smoke
            # tests do.
            ("ALLOWED_CLIENT_IPS", panel_default_allow_list()),
            ("STATE_FILE", Path(self.tmp.name) / "state.json"),
            ("CERT_DIR", Path(self.tmp.name) / "certs"),
        ):
            patcher = mock.patch.object(self.panel, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.build = mock.patch.object(integration_status, "build", return_value=dict(self.PAYLOAD))
        self.build_mock = self.build.start()
        self.addCleanup(self.build.stop)

    def request(self, method: str, target: str, client, headers=(), kind: str = "http") -> Answer:
        return Answer(asyncio.run(_call(self.panel.app, asgi_scope(method, target, client, headers, kind))))

    # --- the integration peer (Home Assistant Core) ------------------------

    def test_core_with_token_gets_the_payload(self):
        answer = self.request("GET", "/integration/v1/status", CORE, bearer())
        self.assertEqual(answer.status, 200)
        self.assertEqual(json.loads(answer.body), self.PAYLOAD)
        self.assertEqual(answer.headers["content-type"], "application/json")
        self.assertEqual(answer.headers["cache-control"], "no-store")
        answer = self.request("HEAD", "/integration/v1/status", CORE, bearer())
        self.assertEqual(answer.status, 200)
        self.assertEqual(answer.headers["cache-control"], "no-store")

    def test_core_without_or_with_a_wrong_token_is_401(self):
        for headers in ((), bearer("wrong"), bearer(TOKEN[:-1]), ((b"authorization", f"Basic {TOKEN}".encode()),),
                        bearer() + bearer()):
            with self.subTest(headers=headers), self.assertLogs("cert-mgr", level="WARNING") as logs:
                answer = self.request("GET", "/integration/v1/status", CORE, headers)
            self.assertEqual(answer.status, 401)
            self.assertEqual(answer.headers["www-authenticate"], "Bearer")
            self.assertEqual(answer.headers["cache-control"], "no-store")
            self.assertEqual(answer.body, b"Unauthorized.")
            self.assertEqual(len(logs.output), 1)
            self.assertIn("refused GET /integration/v1/status from 172.30.32.1 (401 Unauthorized)", logs.output[0])
            self.assertNotIn(TOKEN, logs.output[0])
            self.assertNotIn("wrong", logs.output[0])
        self.build_mock.assert_not_called()

    def test_core_other_methods_are_405(self):
        for method in ("POST", "PUT", "DELETE", "PATCH", "OPTIONS"):
            with self.subTest(method=method), self.assertLogs("cert-mgr", level="WARNING"):
                answer = self.request(method, "/integration/v1/status", CORE, bearer())
            self.assertEqual(answer.status, 405)
            self.assertEqual(answer.headers["allow"], "GET, HEAD")
        self.build_mock.assert_not_called()

    def test_core_unknown_path_below_integration_is_404(self):
        for target in ("/integration/v1/status/", "/integration/v2/status", "/integration", "/integration/",
                       "/integration/v1/./status", "/integration/v1/status/../status"):
            with self.subTest(target=target), self.assertLogs("cert-mgr", level="WARNING"):
                answer = self.request("GET", target, CORE, bearer())
            self.assertEqual(answer.status, 404)
            self.assertFalse(answer.is_payload)

    def test_core_cannot_reach_the_panel(self):
        for method, target in (("GET", "/"), ("GET", "/api/state"), ("GET", "/download/ca"),
                               ("GET", "/static/app.css"), ("POST", "/api/clients"), ("GET", "/public-cert"),
                               ("POST", "/api/ca/regenerate"), ("GET", "/Integration/v1/status")):
            for headers in ((), bearer()):
                with self.subTest(method=method, target=target, token=bool(headers)), \
                        self.assertLogs("cert-mgr", level="WARNING") as logs:
                    answer = self.request(method, target, CORE, headers)
                self.assertEqual(answer.status, 403)
                self.assertEqual(answer.body.decode(), self.panel.PANEL_FORBIDDEN)
                self.assertIn("Rejecting request from 172.30.32.1", logs.output[0])

    def test_health_is_open(self):
        for client in (CORE, INGRESS, OTHER_APP, None):
            with self.subTest(client=client):
                answer = self.request("GET", "/_health", client)
                self.assertEqual((answer.status, answer.body), (200, b"ok"))

    def test_the_health_exemption_has_exactly_its_shape(self):
        """Only an HTTP request for exactly /_health passes without the
        ingress check: no websocket, no other path that starts with it."""
        for client in (CORE, OTHER_APP):
            with self.subTest(client=client, kind="websocket"), \
                    self.assertLogs("cert-mgr", level="WARNING") as logs:
                answer = self.request("GET", "/_health", client, kind="websocket")
            self.assertEqual(answer.sent, [{"type": "websocket.close", "code": 1008}])
            self.assertIn(f"Rejecting request from {client[0]} for /_health", logs.output[0])
            for target in ("/_healthz", "/_health/x", "/_health/", "/_health.json"):
                with self.subTest(client=client, target=target), \
                        self.assertLogs("cert-mgr", level="WARNING") as logs:
                    answer = self.request("GET", target, client)
                self.assertEqual(answer.status, 403)
                self.assertEqual(answer.body.decode(), self.panel.PANEL_FORBIDDEN)
                self.assertIn(f"Rejecting request from {client[0]}", logs.output[0])

    def test_core_double_slash_is_the_same_request(self):
        answer = self.request("GET", "//integration/v1/status", CORE, bearer())
        self.assertEqual(answer.status, 200)
        self.assertTrue(answer.is_payload)
        # Percent-encoded characters: decided on the decoded path the router sees.
        answer = self.request("GET", "/%69ntegration/v1/status", CORE, bearer())
        self.assertEqual(answer.status, 200)

    # --- the ingress proxy ------------------------------------------------

    def test_ingress_cannot_reach_the_integration_api(self):
        for headers in ((), bearer()):
            for method in ("GET", "HEAD", "POST"):
                with self.subTest(token=bool(headers), method=method), \
                        self.assertLogs("cert-mgr", level="WARNING") as logs:
                    answer = self.request(method, "/integration/v1/status", INGRESS, headers)
                self.assertEqual(answer.status, 403)
                self.assertFalse(answer.is_payload)
                self.assertIn("from 172.30.32.2 (403 Forbidden)", logs.output[0])
        self.build_mock.assert_not_called()

    def test_ingress_still_reaches_the_panel(self):
        answer = self.request("GET", "/api/state", INGRESS)
        self.assertEqual(answer.status, 200)
        self.assertEqual(json.loads(answer.body)["clients"], [])
        answer = self.request("GET", "//api/state", INGRESS)
        self.assertEqual(answer.status, 200)
        # Outside the Supervisor the smoke tests play the ingress proxy from
        # loopback (ALLOWED_INGRESS_IPS=127.0.0.1).
        with mock.patch.object(self.panel, "ALLOWED_CLIENT_IPS", {"127.0.0.1"}):
            answer = self.request("GET", "/static/app.css", LOOPBACK)
        self.assertEqual(answer.status, 200)

    # --- loopback: Caddy's own proxied requests (REPORT-V-sec-pass2 N1) -----

    def test_the_default_answers_the_ingress_proxy_only(self):
        """Without ALLOWED_INGRESS_IPS the panel answers 172.30.32.2 and
        nothing else - not 127.0.0.1, where every request Caddy proxies
        inside the container arrives (uvicorn --no-proxy-headers)."""
        self.assertEqual(panel_default_allow_list(), {"172.30.32.2"})

    def test_loopback_gets_only_health_by_default(self):
        for client in (LOOPBACK, ("::1", 51000)):
            with self.subTest(client=client[0], target="/_health"):
                answer = self.request("GET", "/_health", client)
                self.assertEqual((answer.status, answer.body), (200, b"ok"))
            for method, target in (("GET", "/"), ("GET", "//"), ("GET", "/api/state"), ("GET", "//api/state"),
                                   ("GET", "/download/ca"), ("GET", "/static/app.css"), ("GET", "/public-cert"),
                                   ("POST", "/api/clients"), ("POST", "/api/ca/regenerate")):
                with self.subTest(client=client[0], method=method, target=target), \
                        self.assertLogs("cert-mgr", level="WARNING") as logs:
                    answer = self.request(method, target, client)
                self.assertEqual(answer.status, 403)
                self.assertEqual(answer.body.decode(), self.panel.PANEL_FORBIDDEN)
                self.assertIn(f"Rejecting request from {client[0]}", logs.output[0])

    def test_a_caddy_route_back_to_the_panel_is_403(self):
        """The finding's case: a site routed to 127.0.0.1:8099 (an upstream
        of 127.0.0.1 with port 8099, or a custom snippet). The request comes
        from 127.0.0.1 with the visitor in X-Forwarded-For."""
        visitor = ((b"host", DOMAIN.encode()), (b"x-forwarded-for", b"203.0.113.7"),
                   (b"x-forwarded-proto", b"https"), (b"x-forwarded-host", DOMAIN.encode()),
                   (b"x-real-ip", b"203.0.113.7"))
        for method, target in (("GET", "/api/state"), ("GET", "/"), ("GET", "/download/ca")):
            with self.subTest(method=method, target=target), \
                    self.assertLogs("cert-mgr", level="WARNING") as logs:
                answer = self.request(method, target, LOOPBACK, visitor)
            self.assertEqual(answer.status, 403)
            self.assertEqual(answer.body.decode(), self.panel.PANEL_FORBIDDEN)
            self.assertIn("Rejecting request from 127.0.0.1", logs.output[0])
        self.assertEqual(self.request("GET", "/_health", LOOPBACK, visitor).status, 200)

    def test_tricky_paths_never_return_the_payload(self):
        """DESIGN 7.2 "Normalise first, then decide": from the ingress proxy
        (with or without the token) and from Core without the token, none of
        these returns the payload."""
        targets = ("//integration/v1/status", "///integration/v1/status", "/integration/v1/status/",
                   "/Integration/v1/status", "/INTEGRATION/v1/status", "/%69ntegration/v1/status",
                   "/static/../integration/v1/status", "/static/%2e%2e/integration/v1/status",
                   "/integration%2Fv1%2Fstatus", "/integration/v1/status?x=1", "/integration/v1/status%00",
                   "/integration/v1/status%2F", "/./integration/v1/status", "/integration/v1//status")
        for client, headers in ((INGRESS, ()), (INGRESS, bearer()), (LOOPBACK, bearer()), (CORE, ()),
                                (CORE, bearer("wrong")), (OTHER_APP, bearer())):
            for target in targets:
                for method in ("GET", "HEAD"):
                    with self.subTest(client=client[0], token=bool(headers), target=target, method=method), \
                            self.assertLogs("cert-mgr", level="DEBUG"):
                        self.panel.LOG.debug("request %s", target)  # assertLogs needs one line
                        answer = self.request(method, target, client, headers)
                    self.assertFalse(answer.is_payload, (answer.status, answer.body[:80]))
                    self.assertIn(answer.status, (401, 403, 404, 405), answer.body[:80])
        self.build_mock.assert_not_called()

    # --- other peers --------------------------------------------------------

    def test_other_app_and_loopback_reach_nothing_of_the_integration(self):
        for client in (OTHER_APP, LOOPBACK, ("::1", 1), ("172.30.32.3", 1), None):
            with self.subTest(client=client), self.assertLogs("cert-mgr", level="WARNING"):
                answer = self.request("GET", "/integration/v1/status", client, bearer())
            self.assertEqual(answer.status, 403)
        with self.assertLogs("cert-mgr", level="WARNING"):
            self.assertEqual(self.request("GET", "/api/state", OTHER_APP).status, 403)

    def test_forwarding_headers_make_no_peer(self):
        forged = ((b"x-forwarded-for", b"172.30.32.1"), (b"x-real-ip", b"172.30.32.1"),
                  (b"forwarded", b"for=172.30.32.1"), (b"host", b"172.30.32.1"))
        with self.assertLogs("cert-mgr", level="WARNING"):
            answer = self.request("GET", "/integration/v1/status", INGRESS, bearer() + forged)
        self.assertEqual(answer.status, 403)
        forged = ((b"x-forwarded-for", b"172.30.32.2"), (b"host", b"x/_health?"))
        with self.assertLogs("cert-mgr", level="WARNING"):
            self.assertEqual(self.request("GET", "/api/state", CORE, forged).status, 403)

    def test_an_integration_peer_never_reaches_the_panel_even_if_allowed_there(self):
        with mock.patch.object(self.panel, "INTEGRATION_CLIENTS", integration_api.parse_clients("127.0.0.1")), \
                mock.patch.object(self.panel, "ALLOWED_CLIENT_IPS", {"172.30.32.2", "127.0.0.1"}):
            with self.assertLogs("cert-mgr", level="WARNING"):
                self.assertEqual(self.request("GET", "/api/state", LOOPBACK).status, 403)
            self.assertEqual(self.request("GET", "/integration/v1/status", LOOPBACK, bearer()).status, 200)
            self.assertEqual(self.request("GET", "/api/state", INGRESS).status, 200)

    def test_without_a_token_nothing_is_served(self):
        with mock.patch.object(self.panel, "_integration_token", ""), \
                mock.patch.object(integration_api, "_unavailable_logged_at", None):
            with self.assertLogs("cert-mgr", level="WARNING") as logs:
                for headers in ((), bearer(""), bearer(), bearer()):
                    with self.subTest(headers=headers):
                        answer = self.request("GET", "/integration/v1/status", CORE, headers)
                    self.assertEqual(answer.status, 503)
                    self.assertEqual(answer.headers["cache-control"], "no-store")
        # The integration polls every 30 s: one line, not one per request.
        self.assertEqual(len(logs.output), 1)
        self.assertIn("(503 Integration API not available); further 503 refusals are logged at most once",
                      logs.output[0])
        self.build_mock.assert_not_called()

    def test_websockets_are_refused(self):
        for client, target in ((CORE, "/integration/v1/status"), (INGRESS, "/integration/v1/status"),
                               (INGRESS, "/"), (OTHER_APP, "/")):
            with self.subTest(client=client, target=target), self.assertLogs("cert-mgr", level="DEBUG"):
                self.panel.LOG.debug("ws %s", target)
                answer = self.request("GET", target, client, bearer(), kind="websocket")
            self.assertEqual(answer.sent[-1], {"type": "websocket.close", "code": 1008})

    # --- the second lock ----------------------------------------------------

    def test_status_handler_answers_only_a_checked_request(self):
        """The handler itself refuses a request the guard did not mark as
        checked: only the flag's value True opens it."""
        for flag in (None, False, "true", 1, "True"):
            scope = asgi_scope("GET", "/integration/v1/status", CORE, bearer())
            if flag is not None:
                scope[integration_api.SCOPE_FLAG] = flag
            with self.subTest(flag=flag), self.assertLogs("cert-mgr", level="WARNING") as logs:
                response = self.panel.integration_status_route(Request(scope))
            self.assertEqual(response.status_code, 404)
            self.assertNotIn(b"PAYLOAD-MARKER", response.body)
            self.assertEqual(response.headers["cache-control"], "no-store")
            self.assertIn("without the integration check", logs.output[0])
        self.build_mock.assert_not_called()
        scope = integration_api.mark(asgi_scope("GET", "/integration/v1/status", CORE), True)
        self.assertIn(b"PAYLOAD-MARKER", self.panel.integration_status_route(Request(scope)).body)

    def test_second_lock_holds_when_the_guard_forgets_the_mark(self):
        """A guard that let the request through without marking it (here:
        the mark switched off) still gets no payload out of the route."""
        with mock.patch.object(integration_api, "mark", lambda scope, passed: dict(scope)):
            for client, headers in ((CORE, bearer()), (INGRESS, ())):
                with self.subTest(client=client), self.assertLogs("cert-mgr", level="WARNING"):
                    answer = self.request("GET", "/integration/v1/status", client, headers)
                self.assertFalse(answer.is_payload)
                self.assertIn(answer.status, (403, 404))
        self.build_mock.assert_not_called()

    def test_the_panel_side_marks_requests_as_not_checked(self):
        """A panel request that carries a forged flag (no client can set a
        scope key, but a future middleware might) is marked False."""
        seen = []
        guard = self.panel.PanelGuard(lambda scope, receive, send: _record(seen, scope))
        scope = asgi_scope("GET", "/api/state", INGRESS)
        scope[integration_api.SCOPE_FLAG] = True
        asyncio.run(guard(scope, None, None))
        self.assertIs(seen[0][integration_api.SCOPE_FLAG], False)
        scope = asgi_scope("GET", "//integration/v1/status", CORE, bearer())
        asyncio.run(guard(scope, None, None))
        self.assertIs(seen[1][integration_api.SCOPE_FLAG], True)
        self.assertEqual(seen[1]["path"], "/integration/v1/status")
        self.assertEqual(seen[1]["raw_path"], b"/integration/v1/status")

    def test_a_failing_payload_builder_reveals_nothing(self):
        self.build_mock.side_effect = ValueError(f"bad file content {HEADER_KEY}")
        with self.assertLogs("cert-mgr", level="ERROR") as logs:
            answer = self.request("GET", "/integration/v1/status", CORE, bearer())
        self.assertEqual(answer.status, 500)
        self.assertEqual(answer.body, b"Internal error.")
        self.assertNotIn(HEADER_KEY, "\n".join(logs.output))

    def test_real_payload_through_the_route(self):
        """The real builder behind the route: an empty installation."""
        self.build_mock.side_effect = REAL_BUILD
        fx = Fixture(self)
        fx.runtime(started_ago=5)
        answer = self.request("GET", "/integration/v1/status", CORE, bearer())
        self.assertEqual(answer.status, 200)
        payload = json.loads(answer.body)
        self.assertEqual(payload["public_certificate"]["state"], "pending")
        self.assertEqual(payload["domain"], DOMAIN)

    # --- the start: token and announcer ------------------------------------

    def test_start_creates_the_token_and_announces(self):
        token_file = Path(self.tmp.name) / "integration_token"
        with mock.patch.object(self.panel, "INTEGRATION_TOKEN_FILE", token_file), \
                mock.patch.object(integration_api, "start_announcer") as announcer, \
                mock.patch.object(self.panel, "_integration_token", ""):
            with self.assertLogs("integration-api", level="INFO") as logs:
                asyncio.run(_run_lifespan(self.panel.app))
            token = self.panel._integration_token
            self.assertNotIn(token, "\n".join(logs.output))
            self.assertRegex(token, r"^[A-Za-z0-9_-]{43}$")
            self.assertEqual(token_file.read_text(), token)
            self.assertEqual(stat.S_IMODE(token_file.stat().st_mode), 0o600)
            announcer.assert_called_once_with("caddy_mtls", token, 8099)
            # A restart keeps it.
            asyncio.run(_run_lifespan(self.panel.app))
            self.assertEqual(self.panel._integration_token, token)

    def test_start_without_a_writable_token_file(self):
        token_file = Path(self.tmp.name) / "missing-folder" / "integration_token"
        with mock.patch.object(self.panel, "INTEGRATION_TOKEN_FILE", token_file), \
                mock.patch.object(integration_api, "start_announcer") as announcer, \
                mock.patch.object(self.panel, "_integration_token", ""), \
                self.assertLogs("cert-mgr", level="ERROR") as logs:
            asyncio.run(_run_lifespan(self.panel.app))
            self.assertEqual(self.panel._integration_token, "")
        announcer.assert_not_called()
        self.assertIn("Integration API off", logs.output[0])

    def test_start_without_supervisor_token_announces_nothing(self):
        token_file = Path(self.tmp.name) / "integration_token"
        env = {k: v for k, v in os.environ.items() if k != "SUPERVISOR_TOKEN"}
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(self.panel, "INTEGRATION_TOKEN_FILE", token_file), \
                mock.patch.object(self.panel, "_integration_token", ""), \
                mock.patch.object(integration_api, "announce_once") as once, \
                self.assertLogs("integration-api", level="INFO"):
            asyncio.run(_run_lifespan(self.panel.app))
            self.assertTrue(self.panel._integration_token)
        once.assert_not_called()


async def _record(seen: list, scope: dict) -> None:
    seen.append(scope)


async def _run_lifespan(app_) -> None:
    """Run the app's lifespan startup and shutdown as uvicorn does."""
    messages = [{"type": "lifespan.startup"}, {"type": "lifespan.shutdown"}]
    sent: list[dict] = []

    async def receive():
        return messages.pop(0)

    async def send(message):
        sent.append(message)

    await app_({"type": "lifespan", "asgi": {"version": "3.0"}, "state": {}}, receive, send)
    assert [m["type"] for m in sent] == ["lifespan.startup.complete", "lifespan.shutdown.complete"], sent


def _loopback_alias_usable() -> bool:
    try:
        with socket.socket() as s:
            s.bind(("127.0.0.2", 0))
        return True
    except OSError:
        return False


@unittest.skipUnless(PANEL_DEPS and uvicorn is not None, SKIP_PANEL)
@unittest.skipUnless(_loopback_alias_usable(), "127.0.0.2 not usable as a source address here")
class RealServerTests(unittest.TestCase):
    """The panel under a real uvicorn on 127.0.0.1, started with the run
    script's flags (``--no-proxy-headers``, ``--no-server-header``): raw
    request targets as a client sends them, uvicorn's own path decoding and
    header handling. The ingress proxy is 127.0.0.1 - the one address
    uvicorn would trust for X-Forwarded-For by default -, Home Assistant
    Core 127.0.0.2 (a source address of the loopback network)."""

    @classmethod
    def setUpClass(cls):
        import app as panel  # noqa: PLC0415
        cls.panel = panel
        cls.tmp = tempfile.TemporaryDirectory()
        cls.patches = [
            mock.patch.object(panel, "INTEGRATION_CLIENTS", integration_api.parse_clients("127.0.0.2")),
            mock.patch.object(panel, "ALLOWED_CLIENT_IPS", {"127.0.0.1"}),
            mock.patch.object(panel, "INTEGRATION_TOKEN_FILE", Path(cls.tmp.name) / "integration_token"),
            mock.patch.object(panel, "STATE_FILE", Path(cls.tmp.name) / "state.json"),
            mock.patch.object(panel, "_integration_token", ""),
            mock.patch.object(integration_status, "build", return_value=dict(WiringTests.PAYLOAD)),
            mock.patch.dict(os.environ, {"SUPERVISOR_TOKEN": ""}),
        ]
        for patcher in cls.patches:
            patcher.start()
        # uvicorn's own default for the addresses it trusts, as in the image
        # (the patch.dict above restores the environment afterwards).
        os.environ.pop("FORWARDED_ALLOW_IPS", None)
        cls.api_log = logging.getLogger("integration-api")
        cls.api_log_level = cls.api_log.level
        cls.api_log.setLevel(logging.WARNING)
        cls.sock = socket.socket()
        cls.sock.bind(("127.0.0.1", 0))
        cls.port = cls.sock.getsockname()[1]
        config = uvicorn.Config(panel.app, log_level="warning", access_log=False, lifespan="on",
                                **uvicorn_options_of_the_run_script())
        cls.server = uvicorn.Server(config)
        cls.thread = threading.Thread(target=cls.server.run, kwargs={"sockets": [cls.sock]}, daemon=True)
        cls.thread.start()
        for _ in range(200):
            if cls.server.started:
                break
            time.sleep(0.02)
        cls.token = panel._integration_token

    @classmethod
    def tearDownClass(cls):
        cls.server.should_exit = True
        cls.thread.join(10)
        cls.sock.close()
        for patcher in reversed(cls.patches):
            patcher.stop()
        cls.api_log.setLevel(cls.api_log_level)
        cls.tmp.cleanup()

    def get(self, target: str, source: str, token: str | None = None, method: str = "GET",
            headers: dict | None = None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10, source_address=(source, 0))
        try:
            conn.putrequest(method, target, skip_host=True, skip_accept_encoding=True)
            conn.putheader("Host", "fdbe5e59-caddy-mtls:8099")
            if token is not None:
                conn.putheader("Authorization", f"Bearer {token}")
            for name, value in (headers or {}).items():
                conn.putheader(name, value)
            conn.endheaders()
            resp = conn.getresponse()
            return resp.status, dict(resp.getheaders()), resp.read()
        finally:
            conn.close()

    def test_started_with_a_token(self):
        self.assertTrue(self.server.started)
        self.assertRegex(self.token, r"^[A-Za-z0-9_-]{43}$")

    def test_core_with_the_token(self):
        status, headers, body = self.get("/integration/v1/status", "127.0.0.2", self.token)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), WiringTests.PAYLOAD)
        self.assertEqual(headers["cache-control"], "no-store")
        status, headers, body = self.get("/integration/v1/status", "127.0.0.2", self.token, method="HEAD")
        self.assertEqual((status, body), (200, b""))
        status, _, body = self.get("//integration/v1/status", "127.0.0.2", self.token)
        self.assertEqual(status, 200)

    def test_core_without_the_token(self):
        with self.assertLogs("cert-mgr", level="WARNING") as logs:
            status, headers, body = self.get("/integration/v1/status", "127.0.0.2")
        self.assertIn("refused GET /integration/v1/status from 127.0.0.2 (401 Unauthorized)", logs.output[0])
        self.assertEqual((status, body), (401, b"Unauthorized."))
        self.assertEqual(headers["www-authenticate"], "Bearer")

    def test_the_coordinators_paths_never_return_the_payload(self):
        targets = ("//integration/v1/status", "/integration/v1/status/", "/Integration/v1/status",
                   "/%69ntegration/v1/status", "/static/../integration/v1/status",
                   "/static/%2e%2e/integration/v1/status", "/integration%2fv1%2fstatus", "///integration/v1/status")
        for target in targets:
            for source, token in (("127.0.0.1", None), ("127.0.0.1", self.token), ("127.0.0.2", None),
                                  ("127.0.0.2", "wrong")):
                with self.subTest(target=target, source=source, token=bool(token)), \
                        self.assertLogs("cert-mgr", level="DEBUG"):
                    self.panel.LOG.debug("request %s", target)
                    status, _, body = self.get(target, source, token)
                self.assertNotIn(b"PAYLOAD-MARKER", body)
                self.assertIn(status, (401, 403, 404), body[:80])

    def test_ingress_reaches_the_panel_core_does_not(self):
        self.assertEqual(self.get("/_health", "127.0.0.2")[0], 200)
        self.assertEqual(self.get("/api/state", "127.0.0.1")[0], 200)
        with self.assertLogs("cert-mgr", level="WARNING"):
            self.assertEqual(self.get("/api/state", "127.0.0.2", self.token)[0], 403)

    def test_forwarding_headers_change_no_decision(self):
        """Over a real socket: X-Forwarded-For, Forwarded and X-Real-IP make
        no peer, in either direction. From the loopback stand-in of the
        ingress proxy - the address uvicorn trusts for X-Forwarded-For unless
        started with --no-proxy-headers - a header naming Core gets no
        status document, even with the token; Core naming the ingress proxy
        still gets the document and still not the panel."""
        as_core = ({"X-Forwarded-For": "127.0.0.2"}, {"Forwarded": "for=127.0.0.2"}, {"X-Real-IP": "127.0.0.2"},
                   {"X-Forwarded-For": "127.0.0.2", "Forwarded": "for=127.0.0.2", "X-Real-IP": "127.0.0.2"})
        for forged in as_core:
            with self.subTest(source="127.0.0.1", forged=forged):
                with self.assertLogs("cert-mgr", level="WARNING") as logs:
                    status, _, body = self.get("/integration/v1/status", "127.0.0.1", self.token, headers=forged)
                self.assertEqual(status, 403)
                self.assertNotIn(b"PAYLOAD-MARKER", body)
                self.assertIn("refused GET /integration/v1/status from 127.0.0.1 (403 Forbidden)", logs.output[0])
                self.assertEqual(self.get("/api/state", "127.0.0.1", headers=forged)[0], 200)
        as_ingress = ({"X-Forwarded-For": "127.0.0.1"}, {"Forwarded": "for=127.0.0.1"}, {"X-Real-IP": "127.0.0.1"})
        for forged in as_ingress:
            with self.subTest(source="127.0.0.2", forged=forged):
                status, _, body = self.get("/integration/v1/status", "127.0.0.2", self.token, headers=forged)
                self.assertEqual(status, 200)
                self.assertIn(b"PAYLOAD-MARKER", body)
                with self.assertLogs("cert-mgr", level="WARNING") as logs:
                    self.assertEqual(self.get("/api/state", "127.0.0.2", self.token, headers=forged)[0], 403)
                self.assertIn("Rejecting request from 127.0.0.2", logs.output[0])

    def test_the_default_list_refuses_a_caddy_route_back_to_the_panel(self):
        """REPORT-V-sec-pass2 N1 over a real socket: with the panel's default
        list (no ALLOWED_INGRESS_IPS), a request from 127.0.0.1 that names a
        visitor in X-Forwarded-For - what Caddy sends on a route back to
        127.0.0.1:8099 - is refused on every panel path; /_health answers."""
        visitor = {"X-Forwarded-For": "203.0.113.7", "X-Forwarded-Proto": "https", "X-Forwarded-Host": DOMAIN}
        with mock.patch.object(self.panel, "ALLOWED_CLIENT_IPS", panel_default_allow_list()):
            for target in ("/api/state", "/", "/download/ca"):
                for headers in (visitor, {}):
                    with self.subTest(target=target, forwarded=bool(headers)), \
                            self.assertLogs("cert-mgr", level="WARNING") as logs:
                        status, _, body = self.get(target, "127.0.0.1", headers=headers)
                    self.assertEqual((status, body.decode()), (403, self.panel.PANEL_FORBIDDEN))
                    self.assertIn("Rejecting request from 127.0.0.1", logs.output[0])
            self.assertEqual(self.get("/_health", "127.0.0.1", headers=visitor)[::2], (200, b"ok"))

    def test_no_server_header(self):
        for source, target, token in (("127.0.0.1", "/_health", None), ("127.0.0.2", "/integration/v1/status",
                                                                         self.token)):
            with self.subTest(target=target):
                status, headers, _ = self.get(target, source, token)
                self.assertEqual(status, 200)
                self.assertNotIn("server", {name.lower() for name in headers})


if __name__ == "__main__":
    unittest.main()
