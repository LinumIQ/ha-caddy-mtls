"""Tests that Configure's rules for options the app checks itself are the app's."""

import importlib
from pathlib import Path
import re
import runpy
from typing import Any

import pytest

from .const import COMPONENT, PRODUCT

product = importlib.import_module(f"{COMPONENT}.companion.product")
LAYOUT = PRODUCT.options_layout
# The app's own check of the header key, read from its source; run_path
# compiles the file without importing it (no bytecode next to the app)
HEADERAUTH: dict[str, Any] = runpy.run_path(
    str(
        Path(__file__).parents[1]
        / PRODUCT.app_folder
        / "rootfs/usr/lib/cert-mgr/headerauth.py"
    )
)


def pattern(key: str) -> str:
    """Return the pattern of the layout's rule for an option."""
    rule = LAYOUT.rule(key)
    assert rule is not None, key
    assert rule.pattern is not None, key
    return rule.pattern


def test_header_key_rule_is_the_apps() -> None:
    """The rule is the app's character set with the app's limits.

    A key the Supervisor accepts (`password?` checks nothing) but the app
    refuses would stop the app at its next start.
    """
    charset = HEADERAUTH["KEY_RE"].pattern.removesuffix("+")
    limits = f"{{{HEADERAUTH['KEY_MIN']},{HEADERAUTH['KEY_MAX']}}}"
    assert pattern("header_auth_key") == f"^{charset}{limits}$"


@pytest.mark.parametrize(
    "key",
    [
        "a" * 31,
        "a" * 32,
        "a" * 256,
        "a" * 257,
        "Az09._~+/=-" * 3,
        "Az09._~+/=-" * 3 + " ",
        "a" * 31 + "*",
        "a" * 31 + "{",
        "a" * 31 + "\u00e4",
        "a" * 32 + "\n",
    ],
    ids=lambda key: f"{len(key)}-{key[-1]!r}",
)
def test_header_key_rule_agrees_with_the_app(key: str) -> None:
    """The form refuses exactly the keys the app refuses at its start."""
    app_accepts = HEADERAUTH["key_error"](key) is None
    assert (re.fullmatch(pattern("header_auth_key"), key) is not None) == app_accepts


def test_email_rule_is_the_setups() -> None:
    """Configure checks the e-mail address as the setup's own step does."""
    assert pattern("email") == product.EMAIL_PATTERN
    assert pattern("domain") == product.HOSTNAME_PATTERN
