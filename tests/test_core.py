"""Tests of checks in the shared core that every product ships.

Each product's suite runs them, so a change of the core is caught in both,
whichever of the two uses a check today.
"""

import importlib
import traceback

from aiohasupervisor import SupervisorBadRequestError, SupervisorError
from aiohasupervisor.models import AddonsOptions
import pytest

from homeassistant.components.hassio import AddonError
from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from .const import COMPONENT, DOMAIN, PRODUCT
from .supervisor import FakeSupervisor

const = importlib.import_module(f"{COMPONENT}.companion.const")
flow = importlib.import_module(f"{COMPONENT}.companion.flow")
payload = importlib.import_module(f"{COMPONENT}.companion.payload")
product = importlib.import_module(f"{COMPONENT}.companion.product")
supervisor = importlib.import_module(f"{COMPONENT}.companion.supervisor")
OptionKind = product.OptionKind


def _product(app_slug: str, old_slug: str) -> object:
    """Return a product definition with the given new and old slug."""
    return product.Product(
        domain=app_slug,
        name="Example",
        panel_title="Example",
        repository_url="https://github.com/example/new-repository",
        app_slug=app_slug,
        app_folder="app",
        first_api_version="3.0.0",
        old_app_id=f"2644ca2c_{old_slug}",
        old_app_name="Old example",
    )


# The two kinds of product: a new slug (the tunnel), the same slug (Caddy)
RENAMED = _product("new_app", "old_app")
SAME = _product("same_app", "same_app")


@pytest.mark.parametrize(
    ("definition", "app_id", "version", "old", "copy"),
    [
        # Renamed: the old slug alone tells, under any repository ID
        (RENAMED, "2644ca2c_old_app", "2.3.0", True, False),
        (RENAMED, "f5008208_old_app", "9.0.0", True, False),
        (RENAMED, "local_old_app", "dev", True, False),
        (RENAMED, "abcd1234_my_old_app", "2.3.0", False, False),
        (RENAMED, "old_app", "2.3.0", False, False),
        (RENAMED, "0936e78a_new_app", "3.0.0", False, True),
        (RENAMED, "0936e78a_new_app", "2.3.0", False, False),
        # Same slug: the version tells; a development build is neither
        (SAME, "2644ca2c_same_app", "2.3.0", True, False),
        (SAME, "f5008208_same_app", "2.3", True, False),
        (SAME, "f5008208_same_app", "3.0", False, True),
        (SAME, "local_same_app", "3.1.4", False, True),
        (SAME, "local_same_app", "dev", False, False),
        (SAME, "local_same_app", "3.0.0-dev1", False, False),
        (SAME, "local_same_app", None, False, False),
        (SAME, "ABCDEF12_same_app", "2.3.0", False, False),
        (SAME, "same_app", "3.0.0", False, False),
    ],
)
def test_which_app_is_what(
    definition: object, app_id: str, version: str | None, old: bool, copy: bool
) -> None:
    """The rules for installed apps (DESIGN, section 12, second pass)."""
    assert definition.is_old_app(app_id, version) is old
    assert definition.is_copy(app_id, version) is copy


@pytest.mark.parametrize("definition", [RENAMED, SAME])
def test_own_id_is_not_a_copy(definition: object) -> None:
    """The product's own ID is its app, never a copy of it."""
    assert definition.is_own_app(definition.app_id)
    assert not definition.is_copy(definition.app_id, "3.0.0")


def test_limits_of_the_contract() -> None:
    """The limits DESIGN 7.2 gives for the status payload."""
    assert (const.MAX_STATE_LENGTH, const.MAX_MESSAGES, const.MAX_MESSAGE_LENGTH) == (
        255,
        5,
        200,
    )


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("x" * 255, "x" * 255),
        ("x" * 256, None),
        ("", None),
        (5, None),
        (None, None),
    ],
)
def test_text_fits_an_entity_state(value: object, expected: str | None) -> None:
    """A text is used up to 255 characters, a longer one is unknown."""
    assert payload.as_text(value) == expected


def test_messages_within_the_limits() -> None:
    """Five texts at most, each cut to 200 characters; others do not count."""
    texts = [f"{index} " + "m" * 300 for index in range(7)]

    result = payload.messages({"messages": ["", 5, None, *texts]})

    assert result == [text[:200] for text in texts[:5]]
    assert payload.messages({"messages": "not a list"}) == []
    assert payload.messages({}) == []


@pytest.mark.parametrize(
    ("value", "valid"),
    [
        ("2027-03-01T12:00:00+00:00", True),
        ("2027-03-01T12:00:00Z", True),
        # Without an offset the time is not known
        ("2027-03-01T12:00:00", False),
        ("not a time", False),
        (1767225600, False),
    ],
)
def test_timestamp_needs_an_offset(value: object, valid: bool) -> None:
    """Only an ISO 8601 time with a UTC offset is a timestamp."""
    assert (payload.as_timestamp(value) is not None) is valid


@pytest.mark.parametrize(
    ("kind", "value", "expected"),
    [
        (OptionKind.HOSTNAME, " home.example.com ", "home.example.com"),
        (OptionKind.HOSTNAME, "*.example.com", "*.example.com"),
        (OptionKind.HOSTNAME, "https://home.example.com", None),
        (OptionKind.HOSTNAME, "home.example.com:8443", None),
        (OptionKind.HOSTNAME, "home.example.com/path", None),
        (OptionKind.HOSTNAME, "", None),
        (OptionKind.EMAIL, "admin@example.com", "admin@example.com"),
        (OptionKind.EMAIL, "admin@example", None),
        (OptionKind.EMAIL, "admin example.com", None),
        (OptionKind.EMAIL, None, None),
    ],
)
def test_start_option_check(kind: object, value: object, expected: str | None) -> None:
    """The values the options form accepts before the app's first start."""
    assert flow._check_option(kind, value) == expected


# An app's UI schema with password options of every shape the Supervisor
# describes: single, a list, inside a nested set and a list of nested sets
SCHEMA = [
    {"name": "user", "required": True, "type": "string"},
    {"name": "key", "optional": True, "type": "string", "format": "password"},
    {
        "name": "keys",
        "required": True,
        "type": "string",
        "format": "password",
        "multiple": True,
    },
    {
        "name": "server",
        "type": "schema",
        "optional": True,
        "multiple": False,
        "schema": [{"name": "secret", "required": True, "format": "password"}],
    },
    {
        "name": "accounts",
        "type": "schema",
        "optional": True,
        "multiple": True,
        "schema": [
            {"name": "name", "required": True, "type": "string"},
            {"name": "password", "required": True, "format": "password"},
        ],
    },
]
SENT = {
    "user": "alice",
    "key": "key-secret",
    "keys": ["first-secret", "second-secret"],
    "server": {"secret": "server-secret"},
    "accounts": [{"name": "bob", "password": "nested-secret"}],
}


def test_options_message_ends_before_the_refused_set() -> None:
    """The message is cut before ". Got " and the set the Supervisor checked."""
    err = SupervisorBadRequestError(
        "App x has invalid options: Missing required option 'user' in A (x). "
        f"Got {SENT!r}\nexpected str. Got {SENT!r}"
    )

    assert (
        supervisor.options_message(err, SCHEMA, SENT)
        == "App x has invalid options: Missing required option 'user' in A (x)"
    )
    # Also without a schema, and through Core's AddonError
    wrapped = AddonError("Failed to set the A app options")
    wrapped.__cause__ = err
    assert supervisor.options_message(wrapped, None) == (
        "App x has invalid options: Missing required option 'user' in A (x)"
    )


def test_options_message_hides_every_password() -> None:
    """Password values of the sent and of the stored set are replaced anywhere."""
    stored = {"key": "stored-key-secret", "keys": []}
    err = SupervisorBadRequestError(
        "key-secret first-secret second-secret server-secret nested-secret "
        "stored-key-secret alice bob"
    )

    assert supervisor.options_message(err, SCHEMA, SENT, stored) == (
        "[hidden] [hidden] [hidden] [hidden] [hidden] [hidden] alice bob"
    )


def assert_not_chained(err: BaseException, value: str) -> None:
    """Check that a traceback of the error cannot print the Supervisor's message.

    The message may end in the refused set of options (". Got {...}"); the
    error is raised `from None`, so neither its cause nor its context shows.
    """
    assert err.__cause__ is None
    assert err.__suppress_context__
    assert value not in "".join(traceback.format_exception(err))


async def test_refused_options_are_not_chained(
    hass: HomeAssistant, running_app: FakeSupervisor
) -> None:
    """A refused change of the app's options names no value, also in a traceback."""
    value = "invented-option-value-0123456789"
    refusal = f"App {PRODUCT.app_id} has invalid options: Unknown option 'note'"
    running_app.refusals["options"] = SupervisorBadRequestError(
        f"{refusal}. Got {{'note': '{value}'}}"
    )

    with pytest.raises(supervisor.CompanionError) as raised:
        await supervisor.async_set_app_options(
            hass, PRODUCT.app_id, AddonsOptions(config={"note": value})
        )

    assert raised.value.reason == "set_options_failed"
    assert raised.value.detail == refusal
    assert_not_chained(raised.value, value)


async def test_refused_start_is_not_chained(
    hass: HomeAssistant, running_app: FakeSupervisor
) -> None:
    """A start refused for the stored options: the setup's error is not chained.

    The Supervisor's start checks the stored options first and answers a
    refusal with all of them. The flow keeps the error of its background
    start and shows only its detail; a traceback of it must not show more.
    """
    value = "invented-option-value-0123456789"
    refusal = f"App {PRODUCT.app_id} has invalid options: Unknown option 'note'"
    running_app.stop(PRODUCT.app_id)
    running_app.failures["addons.start_addon"] = SupervisorError(
        f"{refusal}. Got {{'note': '{value}'}}"
    )

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["step_id"] == "start_app"
    # The flow itself, which Core's flow manager holds while the dialog is open
    handler = hass.config_entries.flow._progress[result["flow_id"]]
    await hass.async_block_till_done()
    result = await hass.config_entries.flow.async_configure(result["flow_id"])

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "start_failed"
    assert handler._failure.detail == refusal
    assert_not_chained(handler._failure, value)
