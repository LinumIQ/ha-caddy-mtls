"""Tests of the bundle passwords (3.1.0): every client's .p12 bundle has a
password of its own, which cert-helpers.sh makes with every new bundle and
keeps in a password file beside it; init-caddy gives every active client's
bundle one at every start where it has none (heal_client_bundle, also the
update from 3.0.1, whose bundles were encrypted with the former option
client_cert_password); the panel shows it on the client's card (active
clients only, behind a click, on a page that is never cached) and never puts
it into a URL or a log line. The status document's redaction of the
passwords is tested in test_integration.py.

The helper tests run the repository's cert-helpers.sh and state.sh with
bash, jq and the real openssl with its legacy provider (the bundles are
exported with -legacy, as in the image) - in the shell options init-caddy
runs with (bashio: errexit, errtrace, nounset, pipefail, inherit_errexit).
The panel tests drive the real FastAPI app (the panel's virtualenv:
requirements.txt); without it they are skipped - unless
CADDY_MTLS_TESTS_REQUIRE_PANEL=1 (CI), which turns a missing dependency into
a failure. Runs against the repository's panel, or the installed one with
CERT_MGR_DIR - see test_monitor.py.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

CERT_MGR = Path(
    os.environ.get("CERT_MGR_DIR")
    or Path(__file__).resolve().parents[2] / "rootfs" / "usr" / "lib" / "cert-mgr"
)
sys.path.insert(0, str(CERT_MGR))

import customconf  # noqa: E402
import integration_status  # noqa: E402
import public_cert  # noqa: E402

REQUIRE_PANEL = os.environ.get("CADDY_MTLS_TESTS_REQUIRE_PANEL") == "1"
try:
    import fastapi  # noqa: F401
    import jinja2  # noqa: F401
except ImportError:  # pragma: no cover - CI's plain Python job
    if REQUIRE_PANEL:
        raise
    fastapi = None
PANEL_DEPS = fastapi is not None
SKIP_PANEL = "panel dependencies not installed (requirements.txt; CADDY_MTLS_TESTS_REQUIRE_PANEL=1 makes this a failure)"

#: The image's root as seen from the panel (the repository's rootfs/, or /).
ROOT = CERT_MGR.parents[2]
HELPERS = ROOT / "etc" / "s6-overlay" / "scripts" / "lib" / "cert-helpers.sh"
STATE_SH = HELPERS.parent / "state.sh"
INIT_CADDY = HELPERS.parents[1] / "init-caddy"
OPENSSL_CNF = ROOT / "etc" / "caddy" / "openssl-ca.cnf"
#: The app's folder (config.yaml); absent next to an installed panel.
APP_DIR = CERT_MGR.parents[3]

SYMBOLS = "abcdefghjkmnpqrstuvwxyz23456789"
PASSWORD_RE = re.compile(rf"[{SYMBOLS}]{{5}}(?:-[{SYMBOLS}]{{5}}){{3}}")
#: The public default of the former option client_cert_password (3.0.1 and
#: earlier), with which those versions encrypted every bundle.
OLD_DEFAULT = "LinumIQ"
#: The endings of a client's files in CERT_DIR (cert-helpers.sh's header).
CLIENT_FILE_ENDINGS = (".key", ".csr", ".crt", ".p12", ".p12.tmp", ".p12.password", ".p12.password.tmp")
#: The shell options of init-caddy (bashio sets them).
STRICT = "set -Eeuo pipefail\nshopt -s inherit_errexit\n"


def _missing_tool() -> str | None:
    """Why the helper tests cannot run here, or None. The reason says "not
    installed": CI fails a job with such a skip."""
    for tool in ("bash", "openssl", "jq", "flock"):
        if shutil.which(tool) is None:
            return f"{tool} not installed"
    done = subprocess.run(["openssl", "list", "-providers", "-provider", "legacy"],
                          capture_output=True, text=True, check=False)
    if done.returncode != 0:
        return "openssl's legacy provider not installed"
    return None


MISSING = _missing_tool()


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Certs:
    """A CERT_DIR and a state file in a temporary folder, and bash with
    cert-helpers.sh and state.sh sourced (as init-caddy and the panel do)."""

    def __init__(self, test: unittest.TestCase) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        test.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.dir = self.root / "certs"
        self.dir.mkdir(mode=0o700)
        self.env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": str(self.root),
            "CERT_DIR": str(self.dir),
            "STATE_FILE": str(self.root / "state.json"),
            "STATE_LOCK": str(self.root / "state.json.lock"),
            "OPENSSL_CA_CNF": str(OPENSSL_CNF),
            "CA_COUNTRY": "AT", "CA_STATE": "Styria", "CA_LOCALITY": "Graz",
            "CA_ORGANIZATION": "Test", "CA_COMMON_NAME": "Test CA",
            "DOMAIN": "home.example.com",
        }
        self._n = 0

    def bash(self, script: str, *, check: bool = True, env: dict | None = None) -> subprocess.CompletedProcess:
        full = (f"{STRICT}source {shlex.quote(str(HELPERS))}\nsource {shlex.quote(str(STATE_SH))}\n"
                f"{script}\n")
        done = subprocess.run(["bash", "-c", full], cwd=self.root, env=env or self.env,
                              capture_output=True, text=True, timeout=120, check=False)
        if check and done.returncode != 0:
            raise AssertionError(f"bash failed ({done.returncode}): {done.stderr[-3000:]}")
        return done

    def file(self, name: str, ending: str) -> Path:
        return self.dir / f"mTLS-client-{name}{ending}"

    def ca(self) -> None:
        self.bash("generate_ca")

    def issue(self, *names: str) -> subprocess.CompletedProcess:
        return self.bash("".join(f"generate_client_cert {shlex.quote(n)}\n" for n in names))

    def password(self, name: str) -> str:
        return self.file(name, ".p12.password").read_text()

    def secret_file(self, value: str) -> Path:
        """A file outside CERT_DIR that holds a password for openssl."""
        self._n += 1
        path = self.root / f"pass-{self._n}"
        path.write_text(value + "\n")
        return path

    def opens(self, name: str, password: str) -> str | None:
        """The common name of the client certificate in the bundle, if it
        opens with the password (openssl pkcs12 -legacy), else None."""
        done = subprocess.run(
            ["openssl", "pkcs12", "-legacy", "-in", str(self.file(name, ".p12")),
             "-passin", f"file:{self.secret_file(password)}", "-nokeys", "-clcerts"],
            capture_output=True, text=True, check=False)
        if done.returncode != 0:
            return None
        match = re.search(r"^subject=.*CN\s*=\s*([^,\n]+)", done.stdout, re.M)
        return match.group(1).strip() if match else None

    def export_like_3_0_1(self, name: str, password: str = OLD_DEFAULT) -> None:
        """The client's bundle as 3.0.1 exported it: encrypted with the
        option client_cert_password (here its public default), no password
        file."""
        self.file(name, ".p12.password").unlink(missing_ok=True)
        subprocess.run(
            ["openssl", "pkcs12", "-export", "-out", str(self.file(name, ".p12")),
             "-inkey", str(self.file(name, ".key")), "-in", str(self.file(name, ".crt")),
             "-certfile", str(self.dir / "mTLS-CA.crt"), "-name", name,
             "-passout", f"file:{self.secret_file(password)}", "-legacy"],
            capture_output=True, check=True)
        self.file(name, ".p12").chmod(0o600)

    def heal(self, name: str) -> str:
        """heal_client_bundle as init-caddy calls it: its word, captured
        in a command substitution under init-caddy's shell options (which
        drops the line break)."""
        return self.heal_logged(name).stdout

    def heal_logged(self, name: str, env: dict | None = None) -> subprocess.CompletedProcess:
        """heal(), with what goes to init-caddy's log: stderr."""
        return self.bash(f'result="$(heal_client_bundle {shlex.quote(name)})" || true\n'
                         'printf "%s" "${result}"', env=env)

    def mode(self, path: Path) -> int:
        return stat.S_IMODE(path.lstat().st_mode)

    def temporary_files(self) -> list[str]:
        return sorted(p.name for p in self.dir.iterdir() if p.name.endswith(".tmp"))

    def failing_export(self, step: str) -> tuple[dict[str, str], Path]:
        """`openssl` on PATH wrapped around the real one: for `pkcs12
        -export` the wrapper keeps a copy of the password file the helpers
        pass (-passout file:) as a witness and changes one argument, so that
        the REAL openssl fails - step certfile: the CA certificate is
        missing; inkey: a key that matches no certificate; out: the bundle
        cannot be written; passout: the password file cannot be opened.
        Every other call goes to the real openssl unchanged. Returns the
        environment for Certs.bash (self.env with the additions) and the
        witness; the missing file is self.root / "missing"."""
        stub = self.root / "bin"
        stub.mkdir(exist_ok=True)
        other_key = self.root / "other.key"
        if not other_key.exists():
            subprocess.run(["openssl", "ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out",
                            str(other_key)], capture_output=True, check=True)
        (stub / "openssl").write_text(
            "#!/bin/bash\n"
            f"real={shlex.quote(shutil.which('openssl') or 'openssl')}\n"
            'if [[ "$1" == pkcs12 && "$2" == -export ]]; then\n'
            "    args=()\n"
            "    while (( $# )); do\n"
            '        case "$1" in\n'
            '            -passout) cp "${2#file:}" "${STUB_WITNESS}"\n'
            '                [[ "${STUB_BREAK}" == passout ]] && set -- "$1" "file:${STUB_MISSING}" "${@:3}" ;;\n'
            '            -certfile) [[ "${STUB_BREAK}" == certfile ]] && set -- "$1" "${STUB_MISSING}" "${@:3}" ;;\n'
            '            -inkey) [[ "${STUB_BREAK}" == inkey ]] && set -- "$1" "${STUB_OTHER_KEY}" "${@:3}" ;;\n'
            '            -out) [[ "${STUB_BREAK}" == out ]] && set -- "$1" "${STUB_MISSING}/bundle.p12" "${@:3}" ;;\n'
            "        esac\n"
            '        args+=("$1"); shift\n'
            "    done\n"
            '    exec "${real}" "${args[@]}"\n'
            "fi\n"
            'exec "${real}" "$@"\n')
        (stub / "openssl").chmod(0o755)
        witness = self.root / "witness"
        witness.unlink(missing_ok=True)
        return self.env | {"PATH": f"{stub}:{self.env['PATH']}", "STUB_BREAK": step,
                           "STUB_WITNESS": str(witness), "STUB_MISSING": str(self.root / "missing"),
                           "STUB_OTHER_KEY": str(other_key)}, witness


@unittest.skipIf(MISSING, MISSING or "")
class GeneratorTests(unittest.TestCase):
    """_ch_write_new_password: the format, the alphabet, every symbol
    equally likely."""

    def setUp(self):
        self.certs = Certs(self)

    def test_format_alphabet_mode_and_uniqueness(self):
        self.certs.bash('for ((i = 1; i <= 60; i++)); do _ch_write_new_password "pw.${i}"; done')
        passwords = []
        for i in range(1, 61):
            path = self.certs.root / f"pw.{i}"
            text = path.read_text()
            self.assertTrue(text.endswith("\n"), text)
            self.assertRegex(text[:-1], f"^{PASSWORD_RE.pattern}$")
            self.assertEqual(len(text), 24)
            self.assertEqual(self.certs.mode(path), 0o600)
            passwords.append(text[:-1])
        self.assertEqual(len(set(passwords)), 60)
        # 1200 symbols: each of the 31 shows up (the chance that one is
        # missing is about 3e-16), and nothing else.
        self.assertEqual(set("".join(passwords).replace("-", "")), set(SYMBOLS))
        self.assertEqual(len(SYMBOLS), 31)
        self.assertFalse(set(SYMBOLS) & set("ilo01"))

    def stub_head(self, data: bytes) -> tuple[dict, Path]:
        """`head` replaced by a stub that prints the given bytes and counts
        its calls (the generator's reads of the random source)."""
        stub = self.certs.root / "bin"
        stub.mkdir(exist_ok=True)
        (stub / "head").write_text('#!/bin/sh\necho read >>"$STUB_READS"\ncat "$STUB_BYTES"\n')
        (stub / "head").chmod(0o755)
        (self.certs.root / "bytes").write_bytes(data)
        reads = self.certs.root / "reads"
        reads.unlink(missing_ok=True)
        env = self.certs.env | {"PATH": f"{stub}:{self.certs.env['PATH']}",
                                "STUB_BYTES": str(self.certs.root / "bytes"), "STUB_READS": str(reads)}
        return env, reads

    def test_every_byte_stands_for_one_symbol_or_none(self):
        """No modulo: each byte value 0-255 once (four times): tr keeps the
        31 symbol bytes as they are (in byte order: the digits 2-9, then
        the letters) and drops the 225 others. With a byte-to-symbol mapping
        by remainder, byte 0 would have become a symbol."""
        env, reads = self.stub_head(bytes(range(256)) * 4)
        out = self.certs.root / "pw"
        self.certs.bash(f"_ch_write_new_password {shlex.quote(str(out))}", env=env)
        self.assertEqual(out.read_text(), "23456-789ab-cdefg-hjkmn\n")
        self.assertEqual(reads.read_text().count("read"), 1)

    def test_reads_again_while_fewer_than_20_symbols(self):
        env, reads = self.stub_head(b"abcdefghjkmnpqrstuv" + b"!" * 200)  # 19 symbols per read
        out = self.certs.root / "pw"
        self.certs.bash(f"_ch_write_new_password {shlex.quote(str(out))}", env=env)
        self.assertEqual(out.read_text(), "abcde-fghjk-mnpqr-stuva\n")
        self.assertEqual(reads.read_text().count("read"), 2)

    def test_gives_up_after_three_reads_without_writing(self):
        env, reads = self.stub_head(b"01ilo ILO\x00\xff-\n" * 90)  # no symbol at all
        out = self.certs.root / "pw"
        done = self.certs.bash(f"_ch_write_new_password {shlex.quote(str(out))}", env=env, check=False)
        self.assertNotEqual(done.returncode, 0)
        self.assertFalse(out.exists())
        self.assertEqual(reads.read_text().count("read"), 3)
        self.assertIn("too few usable bytes", done.stderr)


@unittest.skipIf(MISSING, MISSING or "")
class IssuanceTests(unittest.TestCase):
    """generate_client_cert: a new bundle with a new password of its own."""

    def setUp(self):
        self.certs = Certs(self)
        self.certs.ca()

    def test_bundle_and_password_file(self):
        done = self.certs.issue("alice", "bob")
        alice, bob = self.certs.password("alice"), self.certs.password("bob")
        for name, text in (("alice", alice), ("bob", bob)):
            with self.subTest(name=name):
                self.assertRegex(text, f"^{PASSWORD_RE.pattern}\n$")
                password = text[:-1]
                self.assertEqual(self.certs.opens(name, password), name)
                self.assertIsNone(self.certs.opens(name, OLD_DEFAULT))
                for ending, mode in ((".key", 0o600), (".crt", 0o644), (".p12", 0o600), (".p12.password", 0o600)):
                    self.assertEqual(self.certs.mode(self.certs.file(name, ending)), mode, ending)
                self.assertFalse(self.certs.file(name, ".csr").exists())
                # Neither printed nor logged.
                self.assertNotIn(password, done.stdout + done.stderr)
        self.assertNotEqual(alice, bob)
        self.assertIsNone(self.certs.opens("alice", bob[:-1]))
        self.assertEqual(self.certs.temporary_files(), [])

    def test_a_new_certificate_never_inherits_the_password(self):
        """Regenerate (the panel removes key, certificate, bundle and password
        file first) and a re-issue over an existing bundle (client_names
        after an interrupted issuance): each time a new password."""
        self.certs.issue("alice")
        first = self.certs.password("alice")[:-1]
        for key in (".crt", ".p12", ".p12.password", ".key"):
            self.certs.file("alice", key).unlink()
        self.certs.issue("alice")
        second = self.certs.password("alice")[:-1]
        self.certs.issue("alice")  # the previous bundle and password still there
        third = self.certs.password("alice")[:-1]
        self.assertEqual(len({first, second, third}), 3)
        self.assertEqual(self.certs.opens("alice", third), "alice")
        self.assertIsNone(self.certs.opens("alice", second))
        self.assertIsNone(self.certs.opens("alice", first))

    def test_a_failed_export_leaves_no_bundle_and_no_password(self):
        stub = self.certs.root / "bin"
        stub.mkdir()
        (stub / "openssl").write_text(
            '#!/bin/sh\nif [ "$1" = pkcs12 ]; then echo "stub: pkcs12 refused" >&2; exit 1; fi\n'
            f'exec {shlex.quote(shutil.which("openssl"))} "$@"\n')
        (stub / "openssl").chmod(0o755)
        env = self.certs.env | {"PATH": f"{stub}:{self.certs.env['PATH']}"}
        done = self.certs.bash("generate_client_cert alice", env=env, check=False)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("Failed to export PKCS#12 for 'alice'", done.stderr)
        # openssl's reason first, then the helper's message.
        self.assertIn("stub: pkcs12 refused", done.stderr)
        self.assertLess(done.stderr.index("stub: pkcs12 refused"),
                        done.stderr.index("Failed to export PKCS#12 for 'alice'"))
        for ending in (".p12", ".p12.password"):
            self.assertFalse(self.certs.file("alice", ending).exists(), ending)
        self.assertEqual(self.certs.temporary_files(), [])

    def test_openssl_s_reason_is_logged_never_the_password(self):
        """The real openssl fails during the export (Certs.failing_export:
        three times after it has read the password, once because it cannot
        open the password file): its reason is on stderr (init-caddy's or
        the panel's log), before the helper's message; neither the password
        it was given nor any other is."""
        missing = str(self.certs.root / "missing")
        reasons = {  # in openssl 3.0 to 3.5 (apps/pkcs12.c, apps/lib/apps.c)
            "certfile": missing,  # "Could not open file or uri for loading ... from <file>"
            "inkey": "matches private key",  # "No cert in -in file '<file>' matches private key"
            "out": missing,  # "pkcs12: Can't open "<file>" for writing, ..."
            "passout": missing,  # "Can't open file <file>", "Error getting passwords"
        }
        for step, reason in reasons.items():
            with self.subTest(step=step):
                env, witness = self.certs.failing_export(step)
                done = self.certs.bash("generate_client_cert alice", env=env, check=False)
                self.assertNotEqual(done.returncode, 0)
                password = witness.read_text()[:-1]
                self.assertRegex(password, f"^{PASSWORD_RE.pattern}$")
                self.assertIn(reason, done.stderr)
                self.assertLess(done.stderr.index(reason), done.stderr.index("Failed to export PKCS#12 for 'alice'"))
                self.assertNotIn(password, done.stdout + done.stderr)
                self.assertIsNone(PASSWORD_RE.search(done.stdout + done.stderr))
                for ending in (".p12", ".p12.password"):
                    self.assertFalse(self.certs.file("alice", ending).exists(), ending)
                self.assertEqual(self.certs.temporary_files(), [])

    def test_constants_are_the_same_everywhere(self):
        done = self.certs.bash('printf "%s %s" "${BUNDLE_PASSWORD_SUFFIX}" "${BUNDLE_PASSWORD_SYMBOLS}"')
        suffix, symbols = done.stdout.split(" ")
        self.assertEqual(suffix, ".p12.password")
        self.assertEqual(symbols, SYMBOLS)
        self.assertEqual(integration_status.BUNDLE_PASSWORD_SUFFIX, suffix)
        if PANEL_DEPS:
            import app as panel  # noqa: PLC0415 - needs the panel dependencies

            self.assertEqual(panel.BUNDLE_PASSWORD_SUFFIX, suffix)
            self.assertEqual(panel.BUNDLE_PASSWORD_SYMBOLS, symbols)
            self.assertEqual(panel.BUNDLE_PASSWORD_RE.pattern, PASSWORD_RE.pattern)


class FileNameTests(unittest.TestCase):
    """A client's files never share a name with another client's: no ending
    ends with another one, so the endings decide, whatever dots a name has."""

    def test_no_ending_ends_with_another(self):
        for a in CLIENT_FILE_ENDINGS:
            for b in CLIENT_FILE_ENDINGS:
                if a != b:
                    self.assertFalse(a.endswith(b), (a, b))

    def test_names_with_dots(self):
        names = ["a", "a.p12", "a.p12.password", "a.key", "a.p12.tmp", "a.crt.p12", "p12", "x.password"]
        files = [f"mTLS-client-{n}{e}" for n in names for e in CLIENT_FILE_ENDINGS]
        self.assertEqual(len(files), len(set(files)))
        # The panel's download serves mTLS-client-<name>.p12, whatever the
        # name: never another file of a client, as no other ending ends
        # with ".p12".
        for ending in CLIENT_FILE_ENDINGS:
            if ending != ".p12":
                self.assertFalse(ending.endswith(".p12"), ending)

    def test_the_header_names_every_ending(self):
        header = HELPERS.read_text().split("readonly CA_VALIDITY_DAYS")[0]
        self.assertIn(", ".join(CLIENT_FILE_ENDINGS[:-1]) + " or " + CLIENT_FILE_ENDINGS[-1],
                      " ".join(line.lstrip("# ") for line in header.splitlines()))


@unittest.skipIf(MISSING, MISSING or "")
class HealTests(unittest.TestCase):
    """heal_client_bundle, at every start of the app: every active client's
    bundle opens with the password in its password file afterwards; key and
    certificate never change; a password is never printed."""

    def setUp(self):
        self.certs = Certs(self)
        self.certs.ca()
        self.certs.issue("alice", "bob")

    def keys_and_certificates(self) -> dict[str, str]:
        return {p.name: sha256(p) for p in sorted(self.certs.dir.iterdir()) if p.suffix in (".key", ".crt")}

    def assert_consistent(self, name: str) -> str:
        text = self.certs.password(name)
        self.assertRegex(text, f"^{PASSWORD_RE.pattern}\n$")
        self.assertEqual(self.certs.mode(self.certs.file(name, ".p12.password")), 0o600)
        self.assertEqual(self.certs.mode(self.certs.file(name, ".p12")), 0o600)
        self.assertEqual(self.certs.opens(name, text[:-1]), name)
        self.assertEqual(self.certs.temporary_files(), [])
        return text[:-1]

    def test_ok_changes_nothing(self):
        before = {p.name: sha256(p) for p in self.certs.dir.glob("mTLS-client-*")}
        self.assertEqual(self.certs.heal("alice"), "ok")
        self.assertEqual({p.name: sha256(p) for p in self.certs.dir.glob("mTLS-client-*")}, before)

    def test_update_from_3_0_1(self):
        """The 3.0.1 layout: bundles encrypted with the option's public
        default, no password files, options.json still holding the option
        (the helpers do not read it). Each bundle gets a password of its
        own; key and certificate stay."""
        (self.certs.root / "options.json").write_text(json.dumps({"client_cert_password": OLD_DEFAULT}))
        for name in ("alice", "bob"):
            self.certs.export_like_3_0_1(name)
        before = self.keys_and_certificates()
        self.assertEqual(self.certs.opens("alice", OLD_DEFAULT), "alice")
        done = self.certs.bash('for n in alice bob; do r="$(heal_client_bundle "${n}")" || true; printf "%s " "${r}"; done')
        self.assertEqual(done.stdout, "new-password new-password ")
        alice, bob = self.assert_consistent("alice"), self.assert_consistent("bob")
        self.assertNotEqual(alice, bob)
        for name in ("alice", "bob"):
            self.assertIsNone(self.certs.opens(name, OLD_DEFAULT))
        self.assertEqual(self.keys_and_certificates(), before)
        self.assertEqual(done.stderr, "")  # quiet when it succeeds (init-caddy logs its own line)
        # The next start changes nothing.
        self.assertEqual(self.certs.heal("alice"), "ok")
        self.assertEqual(self.certs.password("alice")[:-1], alice)

    def test_interrupted_between_the_two_renames(self):
        """The new password is in place, the bundle is still the previous
        one (here 3.0.1's): exported again with the stored password."""
        self.certs.export_like_3_0_1("alice")
        new = self.certs.secret_file("t4kx9-m2pq7-wn8bz-c3hr5")
        shutil.copy(new, self.certs.file("alice", ".p12.password"))
        self.certs.file("alice", ".p12.password").chmod(0o600)
        self.assertEqual(self.certs.heal("alice"), "reexported")
        self.assertEqual(self.assert_consistent("alice"), "t4kx9-m2pq7-wn8bz-c3hr5")

    def test_interrupted_before_the_renames(self):
        """Temporary files beside a consistent pair: removed, the pair stays."""
        password = self.certs.password("alice")
        bundle = sha256(self.certs.file("alice", ".p12"))
        self.certs.file("alice", ".p12.tmp").write_bytes(b"half a bundle")
        self.certs.file("alice", ".p12.password.tmp").write_text("v9tq2-k7wx4-n3pr8-h6zm5\n")
        self.assertEqual(self.certs.heal("alice"), "ok")
        self.assertEqual(self.certs.password("alice"), password)
        self.assertEqual(sha256(self.certs.file("alice", ".p12")), bundle)
        self.assertEqual(self.certs.temporary_files(), [])

    def test_missing_or_damaged_bundle(self):
        password = self.certs.password("alice")[:-1]
        self.certs.file("alice", ".p12").unlink()
        self.assertEqual(self.certs.heal("alice"), "reexported")
        self.assertEqual(self.assert_consistent("alice"), password)
        data = self.certs.file("alice", ".p12").read_bytes()
        self.certs.file("alice", ".p12").write_bytes(data[: len(data) // 2])
        self.assertEqual(self.certs.heal("alice"), "reexported")
        self.assertEqual(self.assert_consistent("alice"), password)

    def test_unusable_password_files_are_replaced(self):
        """A password file that openssl would not read as one of ours: a new
        password (the bundle is exported again with it). A link is never
        followed: the other client's password file stays as it is."""
        bob = self.certs.password("bob")
        cases = {
            "empty": b"",
            "the old default": b"LinumIQ\n",
            "CR LF": b"q4m8z-2fht7-wk9bn-r3pv6\r\n",
            "a NUL byte": b"q4m8z-2fht7\x00wk9bn-r3pv6\n",
            "a leading blank": b" q4m8z-2fht7-wk9bn-r3pv6\n",
            "a symbol outside the alphabet": b"q4m8z-2fht7-wk9bn-r3pv0\n",
            "a link to bob's": None,
        }
        for case, content in cases.items():
            with self.subTest(case=case):
                path = self.certs.file("alice", ".p12.password")
                path.unlink()
                if content is None:
                    path.symlink_to(self.certs.file("bob", ".p12.password"))
                else:
                    path.write_bytes(content)
                self.assertEqual(self.certs.heal("alice"), "new-password")
                self.assertFalse(path.is_symlink())
                self.assert_consistent("alice")
                self.assertEqual(self.certs.password("bob"), bob)

    def test_key_or_certificate_missing(self):
        """Nothing can be exported: nothing changes, "missing" (status 1
        when called directly)."""
        self.certs.export_like_3_0_1("alice")
        self.certs.file("alice", ".key").unlink()
        bundle = sha256(self.certs.file("alice", ".p12"))
        self.assertEqual(self.certs.heal("alice"), "missing")
        self.assertFalse(self.certs.file("alice", ".p12.password").exists())
        self.assertEqual(sha256(self.certs.file("alice", ".p12")), bundle)
        done = self.certs.bash("heal_client_bundle alice", check=False)
        self.assertEqual((done.stdout, done.returncode), ("missing\n", 1))
        # With a password file but a bundle that does not open.
        password = self.certs.password("bob")
        self.certs.file("bob", ".crt").unlink()
        self.certs.file("bob", ".p12").write_bytes(b"damaged")
        self.assertEqual(self.certs.heal("bob"), "missing")
        self.assertEqual(self.certs.password("bob"), password)

    def test_failed_export(self):
        """openssl cannot export (here the CA certificate is gone): nothing
        changes, no temporary file stays, "failed"; openssl's reason goes to
        init-caddy's log (stderr), which holds no password - neither alice's
        new one (3.0.1 layout: a new password) nor bob's stored one (his
        bundle is exported again with it)."""
        self.certs.export_like_3_0_1("alice")
        bundle = sha256(self.certs.file("alice", ".p12"))
        ca = self.certs.dir / "mTLS-CA.crt"
        ca.rename(self.certs.root / "ca.crt")
        done = self.certs.heal_logged("alice")
        self.assertEqual(done.stdout, "failed")
        self.assertIn(str(ca), done.stderr)  # openssl names the file it could not load
        self.assertIsNone(PASSWORD_RE.search(done.stderr))
        self.assertFalse(self.certs.file("alice", ".p12.password").exists())
        self.assertEqual(sha256(self.certs.file("alice", ".p12")), bundle)
        self.assertEqual(self.certs.temporary_files(), [])
        self.certs.file("bob", ".p12").unlink()
        password = self.certs.password("bob")
        done = self.certs.heal_logged("bob")
        self.assertEqual(done.stdout, "failed")
        self.assertIn(str(ca), done.stderr)
        self.assertIsNone(PASSWORD_RE.search(done.stderr))
        self.assertEqual(self.certs.password("bob"), password)

    def test_failed_export_with_the_password_in_hand(self):
        """As above, but openssl fails after it has read the password
        (Certs.failing_export): the password it was given is not in the
        log, for a new password (alice) and a stored one (bob)."""
        self.certs.export_like_3_0_1("alice")
        self.certs.file("bob", ".p12").unlink()
        for name in ("alice", "bob"):
            for step in ("certfile", "inkey", "out"):
                with self.subTest(name=name, step=step):
                    env, witness = self.certs.failing_export(step)
                    done = self.certs.heal_logged(name, env=env)
                    self.assertEqual(done.stdout, "failed")
                    password = witness.read_text()[:-1]
                    self.assertRegex(password, f"^{PASSWORD_RE.pattern}$")
                    self.assertNotEqual(done.stderr.strip(), "")  # openssl's reason
                    self.assertNotIn(password, done.stdout + done.stderr)
                    self.assertIsNone(PASSWORD_RE.search(done.stderr))
                    self.assertEqual(self.certs.temporary_files(), [])
        self.assertFalse(self.certs.file("alice", ".p12.password").exists())


class InitCaddyTests(unittest.TestCase):
    """How init-caddy uses the helpers (it needs bashio and the image to run:
    tests/smoke.sh runs it)."""

    def test_every_word_of_heal_client_bundle_has_its_log_line(self):
        helpers = HELPERS.read_text()
        heal = helpers[helpers.index("heal_client_bundle() {"):]
        heal = heal[: heal.index("\n}\n")]
        self.assertEqual(sorted(set(re.findall(r"printf '([a-z-]+)\\n'", heal))),
                         ["failed", "missing", "new-password", "ok", "reexported"])
        text = INIT_CADDY.read_text()
        self.assertIn('heal_result="$(heal_client_bundle "${client_name}")" || true', text)
        cases = text[text.index('case "${heal_result}" in'):]
        cases = cases[: cases.index("esac")]
        self.assertEqual(re.findall(r"^\s+([a-z*-]+)\)$", cases, re.M), ["ok", "reexported", "new-password", "missing", "*"])
        # Also with mTLS off: the loop is not inside the mTLS block.
        self.assertRegex(text, r"(?m)^mapfile -t ACTIVE_CLIENTS < <\(state_active_clients\)$")

    def test_the_option_is_gone(self):
        """No option, no environment variable: nothing reads a shared
        password any more."""
        if not (APP_DIR / "config.yaml").is_file():
            self.skipTest("config.yaml not next to the panel (installed copy)")
        self.assertNotIn("client_cert_password", (APP_DIR / "config.yaml").read_text())
        self.assertNotIn("client_cert_password", (APP_DIR / "translations" / "en.yaml").read_text())
        for path in sorted(ROOT.rglob("*")):
            if path.is_file() and not path.is_symlink() and path.suffix not in (".png", ".woff2", ".svg", ".txt"):
                with self.subTest(path=str(path.relative_to(ROOT))):
                    text = path.read_text(errors="replace")
                    self.assertNotIn("CLIENT_CERT_PASSWORD", text)
                    self.assertNotIn("bashio::config 'client_cert_password'", text)


# ---------------------------------------------------------------------------
# The panel
# ---------------------------------------------------------------------------

INGRESS = ("172.30.32.2", 51000)
INGRESS_PATH = "/api/hassio_ingress/test-token"


class Answer:
    def __init__(self, sent: list[dict]) -> None:
        start = next(m for m in sent if m["type"] == "http.response.start")
        self.status = start["status"]
        self.headers = {k.decode().lower(): v.decode() for k, v in start.get("headers", [])}
        self.body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")


async def _call(app_, scope: dict, body: bytes) -> list[dict]:
    sent: list[dict] = []
    delivered = False

    async def receive():
        nonlocal delivered
        if not delivered:
            delivered = True
            return {"type": "http.request", "body": body, "more_body": False}
        await asyncio.Event().wait()
        return None  # pragma: no cover

    async def send(message):
        sent.append(message)

    await app_(scope, receive, send)
    return sent


@unittest.skipIf(MISSING, MISSING or "")
@unittest.skipUnless(PANEL_DEPS, SKIP_PANEL)
class PanelTests(unittest.TestCase):
    """The real panel app with the real helpers: alice active, bob revoked."""

    @classmethod
    def setUpClass(cls):
        import app as panel  # noqa: PLC0415 - needs the panel dependencies
        import caddyctl  # noqa: PLC0415

        cls.panel = panel
        cls.caddyctl = caddyctl

    def setUp(self):
        self.certs = Certs(self)
        self.certs.bash(
            "generate_ca\nstate_init\nstate_refresh_ca\n"
            "for n in alice bob; do generate_client_cert \"${n}\"; state_refresh_client \"${n}\"; done\n"
            "revoke_client_by_name bob superseded\nstate_mark_revoked bob superseded\n"
            "state_sync_active_dir\ngenerate_crl\nstate_refresh_crl\n")
        reloaded = self.caddyctl.ReloadResult(reloaded=True)
        for target, name, value in (
            (self.panel, "CERT_DIR", self.certs.dir),
            (self.panel, "STATE_FILE", self.certs.root / "state.json"),
            (self.panel, "HELPER_SCRIPT", HELPERS),
            (self.panel, "STATE_SCRIPT", STATE_SH),
            (self.panel, "ALLOWED_CLIENT_IPS", {INGRESS[0]}),
            (self.panel, "_caddy_reload", lambda: reloaded),
            (public_cert, "RUNTIME_FILE", self.certs.root / "runtime.json"),
            (customconf, "STATE_FILE", self.certs.root / "custom.json"),
        ):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        # The panel's helpers inherit its environment (the run script's).
        env = {k: v for k, v in self.certs.env.items() if k not in ("PATH", "HOME")}
        env["CADDY_MTLS_RUNTIME_FILE"] = str(self.certs.root / "runtime.json")
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)

    def request(self, method: str, path: str, form: dict | None = None) -> Answer:
        body = b""
        headers = [(b"host", b"fdbe5e59-caddy-mtls:8099"), (b"x-ingress-path", INGRESS_PATH.encode())]
        if form is not None:
            body = "&".join(f"{k}={v}" for k, v in form.items()).encode()
            headers.append((b"content-type", b"application/x-www-form-urlencoded"))
        headers.append((b"content-length", str(len(body)).encode()))
        scope = {
            "type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"}, "http_version": "1.1",
            "method": method, "scheme": "http", "path": path, "raw_path": path.encode(),
            "query_string": b"", "root_path": "", "headers": headers,
            "client": INGRESS, "server": ("172.30.33.4", 8099),
        }
        return Answer(asyncio.run(_call(self.panel.app, scope, body)))

    def dashboard(self) -> str:
        answer = self.request("GET", "/")
        self.assertEqual(answer.status, 200)
        self.assertEqual(answer.headers["cache-control"], "no-store")
        return answer.body.decode()

    @staticmethod
    def card(html: str, name: str) -> str:
        at = html.index(f'<div class="client-card__name">{name}</div>')
        return html[html.rindex("<article", 0, at): html.index("</article>", at)]

    def test_the_dashboard_shows_the_password_of_active_clients_only(self):
        alice = self.certs.password("alice")[:-1]
        bob = self.certs.password("bob")[:-1]  # revoked: the file stays, never shown
        html = self.dashboard()
        card = self.card(html, "alice")
        self.assertLess(card.index("Download .p12"), card.index('<div class="client-card__password">'))
        details = card[card.index('<details class="disclosure">'): card.index("</details>")]
        self.assertIn("<summary>Password of the .p12 bundle</summary>", details)
        self.assertIn(f'<code class="client-card__password-value" id="p12-password-1">{alice}</code>', details)
        self.assertIn('data-copy-from="p12-password-1" hidden>Copy</button>', details)
        self.assertNotIn("<details open", card)
        self.assertEqual(html.count(alice), 1)
        self.assertIsNone(re.search(rf'="[^"]*{re.escape(alice)}', html))  # in no attribute
        self.assertNotIn(bob, html)
        self.assertNotIn("client-card__password", self.card(html, "bob"))

    def test_without_a_usable_password_file_a_hint(self):
        path = self.certs.file("alice", ".p12.password")
        for case in ("missing", "not a password", "a link"):
            with self.subTest(case=case):
                path.unlink(missing_ok=True)
                if case == "not a password":
                    path.write_text("not-a-password-at-all\n")
                elif case == "a link":
                    path.symlink_to(self.certs.file("bob", ".p12.password"))
                html = self.dashboard()
                card = self.card(html, "alice")
                self.assertNotIn("<details", card)
                self.assertIn("The password of this bundle is not available. Restart the", card)
                self.assertNotIn("not-a-password-at-all", html)
                self.assertNotIn(self.certs.password("bob")[:-1], html)

    def test_add_regenerate_revoke_regenerate_ca(self):
        """No password in a redirect URL or a log line (the helpers' snippets
        are logged at debug level); Regenerate and Regenerate CA give new
        passwords; a revoked client's card shows none."""
        logger = logging.getLogger("cert-mgr")
        ok = f"{INGRESS_PATH}/?ok="
        with self.assertLogs(logger, level="DEBUG") as logs:
            answer = self.request("POST", "/api/clients", {"name": "carol"})
            self.assertEqual((answer.status, answer.headers["location"]),
                             (303, f"{ok}Client+%27carol%27+created."))
            first = self.certs.password("carol")[:-1]
            self.assertRegex(first, PASSWORD_RE)
            self.assertEqual(self.certs.opens("carol", first), "carol")
            self.assertIn(first, self.card(self.dashboard(), "carol"))
            download = self.request("GET", "/download/client/carol")
            self.assertEqual((download.status, download.body), (200, self.certs.file("carol", ".p12").read_bytes()))
            self.assertEqual(self.request("GET", "/download/client/carol.p12.password").status, 404)

            answer = self.request("POST", "/api/clients/carol/regenerate")
            self.assertEqual(answer.headers["location"], f"{ok}Client+%27carol%27+regenerated.")
            second = self.certs.password("carol")[:-1]
            self.assertNotEqual(second, first)
            self.assertEqual(self.certs.opens("carol", second), "carol")
            self.assertIsNone(self.certs.opens("carol", first))
            html = self.dashboard()
            self.assertIn(second, self.card(html, "carol"))
            self.assertNotIn(first, html)

            alice = self.certs.password("alice")[:-1]
            answer = self.request("POST", "/api/ca/regenerate", {"confirm": "REGENERATE-CA"})
            self.assertEqual(answer.headers["location"], f"{ok}CA+regenerated.")
            third, alice_new = self.certs.password("carol")[:-1], self.certs.password("alice")[:-1]
            self.assertEqual(len({first, second, third, alice, alice_new}), 5)
            self.assertEqual(self.certs.opens("alice", alice_new), "alice")
            self.assertFalse(self.certs.file("bob", ".p12.password").exists())  # revoked: wiped, not re-issued

            answer = self.request("POST", "/api/clients/carol/revoke", {"reason": "superseded"})
            self.assertEqual(answer.headers["location"], f"{ok}Client+%27carol%27+revoked.")
            html = self.dashboard()
            self.assertNotIn(third, html)
            self.assertNotIn("client-card__password", self.card(html, "carol"))
        output = "\n".join(logs.output)
        self.assertIn("bash: ", output)  # the snippets were logged ...
        for password in (first, second, third, alice, alice_new):
            self.assertNotIn(password, output)  # ... without a password

    def test_a_failed_issuance_names_no_password(self):
        """The real openssl fails after it has read the new password
        (Certs.failing_export: the CA certificate is missing): the log lines
        (with the helpers' output) have openssl's reason; neither they, the
        flash error nor the folder hold the password."""
        env, witness = self.certs.failing_export("certfile")
        with mock.patch.dict(os.environ, {k: v for k, v in env.items() if k == "PATH" or k.startswith("STUB_")}), \
                self.assertLogs("cert-mgr", level="DEBUG") as logs:
            answer = self.request("POST", "/api/clients", {"name": "dave"})
        self.assertEqual(answer.status, 303)
        self.assertTrue(answer.headers["location"].startswith(f"{INGRESS_PATH}/?error=Failed+to+create+client"))
        output = "\n".join(logs.output)
        self.assertIn("Failed to export PKCS#12 for 'dave'", output)
        self.assertIn(str(self.certs.root / "missing"), output)  # openssl's reason
        password = witness.read_text()[:-1]
        self.assertRegex(password, f"^{PASSWORD_RE.pattern}$")
        self.assertNotIn(password, output + answer.headers["location"])
        self.assertIsNone(PASSWORD_RE.search(output + answer.headers["location"]))
        self.assertFalse(self.certs.file("dave", ".p12.password").exists())
        self.assertEqual(self.certs.temporary_files(), [])


if __name__ == "__main__":
    unittest.main()
