"""Tests of Configure: the app's settings as one form, saved through the Supervisor.

The app is described as its own config.yaml describes it (the Supervisor's UI
schema, options with their defaults, ports); options of every type that the
product does not arrange ("x_...") show how each type becomes a field.
"""

import asyncio
from dataclasses import replace
import importlib
import logging
from pathlib import Path
from typing import Any

from aiohasupervisor import SupervisorBadRequestError, SupervisorError
import probatio
import pytest
import yaml

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType, InvalidData, section
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    SelectSelector,
    TextSelector,
)
from pytest_homeassistant.common import MockConfigEntry

from .const import COMPONENT, DOMAIN, FORM_OPTIONS, PRODUCT
from .supervisor import App, FakeSupervisor, ui_schema

pytestmark = pytest.mark.usefixtures("status")

options_flow = importlib.import_module(f"{COMPONENT}.companion.options_flow")
CONST = f"{COMPONENT}.companion.const"
LAYOUT = PRODUCT.options_layout
RESTART = options_flow.RESTART

APP_CONFIG: dict[str, Any] = yaml.safe_load(
    (Path(__file__).parents[1] / PRODUCT.app_folder / "config.yaml").read_text(
        encoding="utf-8"
    )
)
# What a configured app holds: config.yaml's defaults with the user's values
APP_OPTIONS: dict[str, Any] = {**APP_CONFIG["options"], **FORM_OPTIONS}
APP_PORTS: dict[str, int | None] = dict(APP_CONFIG.get("ports") or {})
# The app's optional lists of whole numbers (a list's element decides whether
# it is optional: supervisor apps/options.py, _check_missing_options)
OPTIONAL_INT_LISTS: list[str] = [
    option["name"]
    for option in ui_schema(APP_CONFIG["schema"])
    if option["type"] == "integer" and option.get("multiple") and option.get("optional")
]

PASSWORD = "stored-pass-0123456789"
NEW_PASSWORD = "typed-pass-9876543210"
# The product's rules with a pattern (an option the app checks itself)
PATTERN_RULES = [rule for rule in LAYOUT.rules if rule.pattern]
# Options of every type, none of them arranged by a product: they go to "more"
EXTRA_SCHEMA: dict[str, Any] = {
    "x_text": "str?",
    "x_email": "email?",
    "x_url": "url?",
    "x_password": "password?",
    "x_texts": ["str"],
    "x_int": "int(1,10)",
    "x_ints": ["int(1,365)"],
    "x_float": "float(0.5,2.5)?",
    "x_bool": "bool",
    "x_select": "list(one|two)",
    "x_selects": ["list(one|two)?"],
    "x_port": "port?",
    "x_nested": {"a": "str"},
    "x_bools": ["bool"],
    "x_floats": ["float"],
    "x_device": "device?",
}
EXTRA_OPTIONS: dict[str, Any] = {
    "x_text": "text",
    "x_email": "admin@example.com",
    "x_url": "https://home.example.com",
    "x_password": PASSWORD,
    "x_texts": ["a", "b"],
    "x_int": 5,
    "x_ints": [30, 7],
    "x_float": 1.5,
    "x_bool": True,
    "x_select": "one",
    "x_selects": ["two"],
    "x_nested": {"a": "b"},
    "x_bools": [True],
    "x_floats": [1.0],
}
NOT_SHOWN = ("x_nested", "x_bools", "x_floats", "x_device")
# Calls that check or change something on the Supervisor
WRITES = {
    "addons.addon_config_validate",
    "addons.set_addon_options",
    "addons.restart_addon",
    "addons.start_addon",
    "addons.stop_addon",
}


@pytest.fixture
def app(running_app: FakeSupervisor) -> App:
    """Describe the configured, running app as its config.yaml does."""
    app = running_app.apps[PRODUCT.app_id]
    app.options = dict(APP_OPTIONS)
    app.schema = ui_schema(APP_CONFIG["schema"])
    app.network = dict(APP_PORTS) or None
    return app


@pytest.fixture
def extra(app: App) -> App:
    """Give the app options of every type that the product does not arrange."""
    assert not set(EXTRA_SCHEMA) & {
        key for part in LAYOUT.sections for key in part.options
    }
    app.schema = [*(app.schema or []), *ui_schema(EXTRA_SCHEMA)]
    app.options |= EXTRA_OPTIONS
    return app


@pytest.fixture
async def entry(
    hass: HomeAssistant, config_entry: MockConfigEntry, app: App
) -> MockConfigEntry:
    """Set up the app's entry."""
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    return config_entry


async def open_form(hass: HomeAssistant, entry: MockConfigEntry) -> Any:
    """Click Configure on the entry."""
    return await hass.config_entries.options.async_init(entry.entry_id)


async def submit(hass: HomeAssistant, result: Any, user_input: Any = None) -> Any:
    """Answer the step the flow shows."""
    return await hass.config_entries.options.async_configure(
        result["flow_id"], user_input
    )


async def finish_progress(hass: HomeAssistant, result: Any) -> Any:
    """Let the restart finish and return the next step."""
    assert result["type"] is FlowResultType.SHOW_PROGRESS
    assert result["step_id"] == result["progress_action"] == RESTART
    await hass.async_block_till_done()
    return await submit(hass, result)


def sections(result: Any) -> dict[str, section]:
    """Return the form's sections by key, in their order."""
    return {
        str(key): value
        for key, value in result["data_schema"].schema.items()
        if isinstance(value, section)
    }


def collapsed(result: Any) -> dict[str, bool]:
    """Return whether each section of the form is shown collapsed."""
    return {key: value.options["collapsed"] for key, value in sections(result).items()}


def fields(result: Any, name: str) -> dict[str, tuple[Any, Any]]:
    """Return a section's fields: key -> (marker, selector), in their order."""
    return {
        str(marker): (marker, selector)
        for marker, selector in sections(result)[name].schema.schema.items()
    }


def shown(schema: Any) -> dict[str, Any]:
    """Return what the frontend fills in: suggested values, else defaults."""
    values: dict[str, Any] = {}
    for marker, value in schema.schema.items():
        if isinstance(value, section):
            values[str(marker)] = shown(value.schema)
        elif "suggested_value" in (marker.description or {}):
            values[str(marker)] = marker.description["suggested_value"]
        elif callable(marker.default):
            values[str(marker)] = marker.default()
    return values


def form_input(result: Any, changes: dict[str, Any] | None = None) -> dict[str, Any]:
    """Return what the frontend sends for the form, with changes.

    A change of a section is a dict; None for a field empties it (its key is
    then missing, as the frontend sends an emptied optional field).
    """
    data = shown(result["data_schema"])
    for key, value in (changes or {}).items():
        if not isinstance(value, dict):
            data[key] = value
            continue
        for name, new in value.items():
            if new is None:
                data[key].pop(name, None)
            else:
                data[key][name] = new
    return data


def writes(supervisor: FakeSupervisor) -> list[tuple[Any, ...]]:
    """Return the calls that checked or changed something, in order."""
    return [call for call in supervisor.calls if call[0] in WRITES]


def saves(supervisor: FakeSupervisor) -> list[dict[str, Any]]:
    """Return the bodies of the settings calls."""
    return [
        call[2] for call in writes(supervisor) if call[0] == "addons.set_addon_options"
    ]


def switch_state(hass: HomeAssistant, key: str) -> str:
    """Return the state of one of the app's switches."""
    entity_id = er.async_get(hass).async_get_entity_id(
        "switch", DOMAIN, f"{DOMAIN}_{key}"
    )
    assert entity_id is not None
    state = hass.states.get(entity_id)
    assert state is not None
    return state.state


def assert_finished(result: Any, entry: MockConfigEntry, options: Any = None) -> None:
    """Check that the flow ended without changing the entry's options."""
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == (options or {})
    assert entry.options == (options or {})


async def test_configure_is_offered(entry: MockConfigEntry) -> None:
    """The entry has the cog Configure."""
    assert entry.supports_options


async def test_form_of_the_running_app(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    """The product's sections, the ports, the start-up settings, the restart."""
    result = await open_form(hass, entry)

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "init"
    names = {option["name"] for option in ui_schema(APP_CONFIG["schema"])}
    product = [part.key for part in LAYOUT.sections if set(part.options) & names]
    network = ["network"] if APP_PORTS else []
    assert list(sections(result)) == [*product, *network, "startup"]
    collapsed = {
        key: value.options["collapsed"] for key, value in sections(result).items()
    }
    assert collapsed == {
        **{key: index > 0 for index, key in enumerate(product)},
        **dict.fromkeys(network, True),
        "startup": not LAYOUT.startup_open,
    }
    values = shown(result["data_schema"])
    for part in LAYOUT.sections:
        if part.key not in product:
            continue
        keys = [key for key in part.options if key in names]
        assert list(fields(result, part.key)) == keys
        expected = {}
        for key in keys:
            value = APP_OPTIONS.get(key)
            if isinstance(value, list) and all(isinstance(item, int) for item in value):
                value = [str(item) for item in value]
            if value is not None:
                expected[key] = value
        assert values[part.key] == expected
    assert values["startup"] == {
        "start_on_boot": True,
        "watchdog": False,
        "auto_update": False,
        "show_in_sidebar": False,
    }
    assert values[RESTART] is True
    placeholders = result["description_placeholders"]
    assert placeholders["web_ui_path"] == f"/app/{PRODUCT.app_id}"
    assert placeholders["app_page_path"] == f"/config/app/{PRODUCT.app_id}/info"


async def test_form_of_a_stopped_app(
    hass: HomeAssistant, entry: MockConfigEntry, app: App
) -> None:
    """Without a running app there is nothing to restart."""
    app.started = False

    result = await open_form(hass, entry)

    assert RESTART not in shown(result["data_schema"])
    assert RESTART not in {str(key) for key in result["data_schema"].schema}


async def test_app_without_web_interface_or_ports(
    hass: HomeAssistant, entry: MockConfigEntry, app: App
) -> None:
    """No sidebar setting without ingress, no network section without ports."""
    app.ingress_panel = None
    app.network = None

    result = await open_form(hass, entry)

    assert "network" not in sections(result)
    assert list(fields(result, "startup")) == [
        "start_on_boot",
        "watchdog",
        "auto_update",
    ]


async def test_field_of_each_type(
    hass: HomeAssistant, entry: MockConfigEntry, extra: App
) -> None:
    """Each type of the Supervisor's UI schema becomes its field."""
    result = await open_form(hass, entry)

    more = fields(result, "more")
    assert list(more) == [key for key in EXTRA_SCHEMA if key not in NOT_SHOWN]
    required = {
        key
        for key, (marker, _) in more.items()
        if isinstance(marker, probatio.Required)
    }
    assert required == {"x_texts", "x_int", "x_ints", "x_bool", "x_select"}
    selectors = {key: selector for key, (_, selector) in more.items()}
    for key, kind in (("x_text", "text"), ("x_email", "email"), ("x_url", "url")):
        assert isinstance(selectors[key], TextSelector)
        assert selectors[key].config["type"] == kind
        assert not selectors[key].config["multiple"]
    assert selectors["x_password"].config["type"] == "password"
    assert selectors["x_password"].config["autocomplete"] == "new-password"
    assert selectors["x_texts"].config["multiple"]
    assert isinstance(selectors["x_int"], NumberSelector)
    assert {"min": 1, "max": 10, "step": 1, "mode": "box"}.items() <= (
        selectors["x_int"].config.items()
    )
    assert isinstance(selectors["x_ints"], TextSelector)
    assert selectors["x_ints"].config["type"] == "number"
    assert selectors["x_ints"].config["multiple"]
    assert {"min": 0.5, "max": 2.5, "step": "any"}.items() <= (
        selectors["x_float"].config.items()
    )
    assert isinstance(selectors["x_bool"], BooleanSelector)
    assert isinstance(selectors["x_select"], SelectSelector)
    assert selectors["x_select"].config["options"] == ["one", "two"]
    # The labels of a choice the product does not know: its raw values
    assert "translation_key" not in selectors["x_select"].config
    assert selectors["x_selects"].config["multiple"]
    # A port without the product's rule: a number without limits
    assert "min" not in selectors["x_port"].config
    values = shown(result["data_schema"])["more"]
    assert values["x_ints"] == ["30", "7"]
    assert values["x_password"] == PASSWORD


async def test_product_choices_have_labels(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    """A choice the product arranges takes its labels from the translations."""
    result = await open_form(hass, entry)

    for part in LAYOUT.sections:
        for key, (_, selector) in fields(result, part.key).items():
            if isinstance(selector, SelectSelector):
                assert selector.config["translation_key"] == key


async def test_hidden_unknown_and_missing_options(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    extra: App,
    supervisor: FakeSupervisor,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Hidden options are kept, unknown ones go to "more", missing ones are left out."""
    first, *rest = [key for part in LAYOUT.sections for key in part.options]
    # The first arranged option hidden, the second missing from an older app
    hidden = first
    missing = rest[0] if rest else "x_missing"
    layout = replace(
        LAYOUT,
        sections=tuple(
            replace(part, options=tuple(key for key in part.options if key != hidden))
            for part in LAYOUT.sections
        ),
        hidden=LAYOUT.hidden | {hidden},
    )
    handler = config_entries.HANDLERS[DOMAIN]
    monkeypatch.setattr(handler, "product", replace(PRODUCT, options_layout=layout))
    extra.schema = [
        option for option in extra.schema or [] if option["name"] != missing
    ]
    extra.options.pop(missing, None)
    extra.options[hidden] = APP_OPTIONS.get(hidden, "kept")

    result = await open_form(hass, entry)

    on_form = {key for name in sections(result) for key in fields(result, name)}
    assert hidden not in on_form
    assert missing not in on_form
    assert "x_text" in fields(result, "more")
    result = await submit(hass, result, form_input(result, {"more": {"x_text": "new"}}))
    result = await finish_progress(hass, result)
    assert_finished(result, entry)
    [body] = saves(supervisor)
    assert body["options"][hidden] == extra.options[hidden]
    assert missing not in body["options"]
    assert body["options"]["x_text"] == "new"


@pytest.mark.parametrize("hidden", sorted(LAYOUT.hidden))
async def test_product_hidden_option_is_kept(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    extra: App,
    supervisor: FakeSupervisor,
    hidden: str,
) -> None:
    """A hidden option set on the app's own page is never shown and always kept."""
    [option] = [item for item in extra.schema or [] if item["name"] == hidden]
    # A value of the option's type; False for a boolean is a value too
    value = {"boolean": False, "integer": 7001}.get(option["type"], "kept.example.test")
    extra.options[hidden] = value

    result = await open_form(hass, entry)

    on_form = {key for name in sections(result) for key in fields(result, name)}
    assert hidden not in on_form
    result = await submit(hass, result, form_input(result, {"more": {"x_text": "new"}}))
    await finish_progress(hass, result)
    [check, save, _] = writes(supervisor)
    assert check[0] == "addons.addon_config_validate"
    assert check[2][hidden] == value
    assert save[2]["options"][hidden] == value


async def test_value_that_does_not_fit(
    hass: HomeAssistant, entry: MockConfigEntry, extra: App, supervisor: FakeSupervisor
) -> None:
    """A value its field cannot show keeps the option out of the form, unchanged."""
    extra.options["x_int"] = "!secret number"
    extra.options["x_select"] = "three"

    result = await open_form(hass, entry)

    assert "x_int" not in fields(result, "more")
    assert "x_select" not in fields(result, "more")
    result = await submit(hass, result, form_input(result, {"more": {"x_text": "new"}}))
    await finish_progress(hass, result)
    [body] = saves(supervisor)
    assert body["options"]["x_int"] == "!secret number"
    assert body["options"]["x_select"] == "three"
    # Options of a type the form does not offer stay as they are
    for key in ("x_nested", "x_bools", "x_floats"):
        assert body["options"][key] == EXTRA_OPTIONS[key]


async def test_emptied_optional_option(
    hass: HomeAssistant, entry: MockConfigEntry, extra: App, supervisor: FakeSupervisor
) -> None:
    """An emptied option is left out of the set: never None."""
    result = await open_form(hass, entry)
    result = await submit(hass, result, form_input(result, {"more": {"x_text": None}}))
    await finish_progress(hass, result)

    [body] = saves(supervisor)
    assert "x_text" not in body["options"]
    assert None not in body["options"].values()


@pytest.mark.parametrize("user_value", ["", None])
async def test_empty_option_left_empty(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    extra: App,
    supervisor: FakeSupervisor,
    user_value: str | None,
) -> None:
    """An option that holds "" and stays empty is no change."""
    extra.options["x_url"] = ""

    result = await open_form(hass, entry)
    data = form_input(result, {"more": {"x_url": None}})
    if user_value is not None:
        data["more"]["x_url"] = user_value
    result = await submit(hass, result, data)

    assert_finished(result, entry)
    assert writes(supervisor) == []


async def test_integers_are_stored_as_integers(
    hass: HomeAssistant, entry: MockConfigEntry, extra: App, supervisor: FakeSupervisor
) -> None:
    """A number box gives a float, a list of numbers text: both become int."""
    result = await open_form(hass, entry)
    result = await submit(
        hass,
        result,
        form_input(result, {"more": {"x_int": 7.0, "x_ints": ["1", " 2 ", ""]}}),
    )
    await finish_progress(hass, result)

    [body] = saves(supervisor)
    assert body["options"]["x_int"] == 7
    assert type(body["options"]["x_int"]) is int
    assert body["options"]["x_ints"] == [1, 2]
    assert all(type(item) is int for item in body["options"]["x_ints"])


def limits(key: str) -> list[int]:
    """Return the largest and the smallest number an option's list may hold."""
    [option] = [
        option for option in ui_schema(APP_CONFIG["schema"]) if option["name"] == key
    ]
    return [int(option["lengthMax"]), int(option["lengthMin"])]


@pytest.mark.parametrize("key", OPTIONAL_INT_LISTS)
async def test_optional_int_list_of_a_fresh_app(
    hass: HomeAssistant, entry: MockConfigEntry, supervisor: FakeSupervisor, key: str
) -> None:
    """Not set (config.yaml has no default): an empty optional field, no change."""
    assert key not in APP_CONFIG["options"]
    name = LAYOUT.section_of(key) or "more"

    result = await open_form(hass, entry)

    marker, selector = fields(result, name)[key]
    assert isinstance(marker, probatio.Optional)
    assert not isinstance(marker, probatio.Required)
    assert isinstance(selector, TextSelector)
    assert selector.config["type"] == "number"
    assert selector.config["multiple"]
    assert key not in shown(result["data_schema"])[name]
    result = await submit(hass, result, form_input(result))
    assert_finished(result, entry)
    assert writes(supervisor) == []


@pytest.mark.parametrize("key", OPTIONAL_INT_LISTS)
async def test_optional_int_list_set(
    hass: HomeAssistant, entry: MockConfigEntry, supervisor: FakeSupervisor, key: str
) -> None:
    """Numbers typed into the empty field are saved as a list of integers."""
    name = LAYOUT.section_of(key) or "more"
    numbers = limits(key)

    result = await open_form(hass, entry)
    typed = [f" {numbers[0]}", "", str(numbers[1])]
    result = await submit(hass, result, form_input(result, {name: {key: typed}}))
    await finish_progress(hass, result)

    [body] = saves(supervisor)
    assert body["options"][key] == numbers
    assert all(type(item) is int for item in body["options"][key])


@pytest.mark.parametrize("emptied", [None, [], [""]], ids=["missing", "[]", "[blank]"])
@pytest.mark.parametrize("key", OPTIONAL_INT_LISTS)
async def test_optional_int_list_emptied(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    app: App,
    supervisor: FakeSupervisor,
    key: str,
    emptied: list[str] | None,
) -> None:
    """An emptied list the app holds is left out of the set: the option is unset."""
    numbers = limits(key)
    app.options[key] = numbers
    name = LAYOUT.section_of(key) or "more"

    result = await open_form(hass, entry)
    assert shown(result["data_schema"])[name][key] == [str(item) for item in numbers]
    data = form_input(result, {name: {key: None}})
    if emptied is not None:
        data[name][key] = emptied
    result = await submit(hass, result, data)
    await finish_progress(hass, result)

    [body] = saves(supervisor)
    assert key not in body["options"]
    assert None not in body["options"].values()


@pytest.mark.parametrize(
    "change",
    [
        {"x_int": 2.5},
        {"x_ints": ["1.5"]},
        {"x_ints": ["0"]},
        {"x_ints": ["366"]},
        {"x_ints": ["30", "seven"]},
    ],
)
async def test_integer_errors(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    extra: App,
    supervisor: FakeSupervisor,
    change: dict[str, Any],
) -> None:
    """Not a whole number within the limits: an error at the field's section."""
    result = await open_form(hass, entry)
    result = await submit(hass, result, form_input(result, {"more": change}))

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"more": "invalid_number"}
    assert collapsed(result)["more"] is False
    assert writes(supervisor) == []


@pytest.mark.parametrize("rule", PATTERN_RULES, ids=lambda rule: rule.key)
async def test_pattern_error(
    hass: HomeAssistant, entry: MockConfigEntry, supervisor: FakeSupervisor, rule: Any
) -> None:
    """A value the product's pattern refuses: its error at the field's section."""
    name = LAYOUT.section_of(rule.key)
    result = await open_form(hass, entry)
    multiple = fields(result, name)[rule.key][1].config.get("multiple")

    value = ["not valid!"] if multiple else "not valid!"
    result = await submit(hass, result, form_input(result, {name: {rule.key: value}}))

    assert result["errors"] == {name: rule.error}
    assert collapsed(result)[name] is False
    assert writes(supervisor) == []


@pytest.mark.parametrize("held", ["!secret app_value", "not valid!"])
@pytest.mark.parametrize("rule", PATTERN_RULES, ids=lambda rule: rule.key)
async def test_value_the_app_holds_is_not_checked(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    extra: App,
    supervisor: FakeSupervisor,
    rule: Any,
    held: str,
) -> None:
    """A value the app holds never blocks a save of another change.

    A "!secret" reference is valid for the Supervisor, which resolves it; a
    value the product's pattern would refuse was accepted before. The
    Supervisor's check of the complete set still sees both.
    """
    name = LAYOUT.section_of(rule.key)
    value = [held] if isinstance(APP_CONFIG["schema"][rule.key], list) else held
    extra.options[rule.key] = value

    result = await open_form(hass, entry)
    assert shown(result["data_schema"])[name][rule.key] == value
    result = await submit(hass, result, form_input(result, {"more": {"x_text": "new"}}))
    result = await finish_progress(hass, result)

    assert_finished(result, entry)
    check = writes(supervisor)[0]
    assert check[0] == "addons.addon_config_validate"
    assert check[2][rule.key] == value
    [body] = saves(supervisor)
    assert body["options"] == {**extra.options, "x_text": "new"}


@pytest.mark.parametrize("rule", PATTERN_RULES, ids=lambda rule: rule.key)
async def test_typed_secret_reference(
    hass: HomeAssistant, entry: MockConfigEntry, supervisor: FakeSupervisor, rule: Any
) -> None:
    """A "!secret" reference typed into a checked field goes to the Supervisor."""
    name = LAYOUT.section_of(rule.key)
    result = await open_form(hass, entry)
    multiple = fields(result, name)[rule.key][1].config.get("multiple")
    value = ["!secret app_value"] if multiple else "!secret app_value"

    result = await submit(hass, result, form_input(result, {name: {rule.key: value}}))
    result = await finish_progress(hass, result)

    assert_finished(result, entry)
    assert writes(supervisor)[0][2][rule.key] == value
    [body] = saves(supervisor)
    assert body["options"][rule.key] == value


@pytest.mark.parametrize("rule", PATTERN_RULES, ids=lambda rule: rule.key)
async def test_blanks_around_a_checked_value(
    hass: HomeAssistant, entry: MockConfigEntry, supervisor: FakeSupervisor, rule: Any
) -> None:
    """Blanks around a value with a pattern are dropped (a pasted domain)."""
    name = LAYOUT.section_of(rule.key)
    result = await open_form(hass, entry)
    value = shown(result["data_schema"])[name][rule.key]
    padded = (
        [f" {item} " for item in value] if isinstance(value, list) else f" {value} "
    )

    result = await submit(hass, result, form_input(result, {name: {rule.key: padded}}))

    assert_finished(result, entry)
    assert writes(supervisor) == []


@pytest.mark.parametrize(
    "rule", [rule for rule in LAYOUT.rules if rule.port], ids=lambda rule: rule.key
)
async def test_port_option(
    hass: HomeAssistant, entry: MockConfigEntry, supervisor: FakeSupervisor, rule: Any
) -> None:
    """An option the product marks as a port: 1 to 65535, a whole number."""
    name = LAYOUT.section_of(rule.key)
    result = await open_form(hass, entry)
    selector = fields(result, name)[rule.key][1]
    assert {"min": 1, "max": 65535, "step": 1}.items() <= selector.config.items()

    result = await submit(hass, result, form_input(result, {name: {rule.key: 8123.5}}))

    assert result["errors"] == {name: "invalid_port"}
    assert writes(supervisor) == []


async def test_ports(
    hass: HomeAssistant, entry: MockConfigEntry, app: App, supervisor: FakeSupervisor
) -> None:
    """One field per container port; the complete map is saved, empty = not published."""
    app.network = {"80/tcp": 8080, "443/tcp": 8443, "4443/tcp": None}

    result = await open_form(hass, entry)

    assert list(fields(result, "network")) == [
        "port_80_tcp",
        "port_443_tcp",
        "port_4443_tcp",
    ]
    assert shown(result["data_schema"])["network"] == {
        "port_80_tcp": 8080,
        "port_443_tcp": 8443,
    }
    result = await submit(
        hass,
        result,
        form_input(result, {"network": {"port_80_tcp": None, "port_4443_tcp": 9443.0}}),
    )
    result = await finish_progress(hass, result)

    assert_finished(result, entry)
    assert saves(supervisor) == [
        {"network": {"80/tcp": None, "443/tcp": 8443, "4443/tcp": 9443}}
    ]
    assert supervisor.names().count("addons.restart_addon") == 1


@pytest.mark.parametrize(
    ("change", "error"),
    [
        ({"port_4443_tcp": 8443}, "port_twice"),
        ({"port_4443_tcp": 8443.5}, "invalid_port"),
    ],
)
async def test_port_errors(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    app: App,
    supervisor: FakeSupervisor,
    change: dict[str, Any],
    error: str,
) -> None:
    """A host port used twice, or not a whole number: an error at the section."""
    app.network = {"80/tcp": 8080, "443/tcp": 8443, "4443/tcp": None}

    result = await open_form(hass, entry)
    result = await submit(hass, result, form_input(result, {"network": change}))

    assert result["errors"] == {"network": error}
    assert writes(supervisor) == []


async def test_section_with_an_error_is_open(
    hass: HomeAssistant, entry: MockConfigEntry, app: App, supervisor: FakeSupervisor
) -> None:
    """The form comes back with the section that holds the error open.

    The error is shown above the section (`_read`); a collapsed section
    hides the field it is about.
    """
    app.network = {"80/tcp": 8080, "443/tcp": 8443, "4443/tcp": None}

    result = await open_form(hass, entry)
    before = collapsed(result)
    assert before["network"] is True
    result = await submit(
        hass, result, form_input(result, {"network": {"port_4443_tcp": 8443}})
    )

    assert result["errors"] == {"network": "port_twice"}
    assert collapsed(result) == {**before, "network": False}


async def test_port_out_of_range(
    hass: HomeAssistant, entry: MockConfigEntry, app: App, supervisor: FakeSupervisor
) -> None:
    """The number box carries the limits: Core refuses a port beyond them."""
    app.network = {"80/tcp": 8080}

    result = await open_form(hass, entry)
    with pytest.raises(InvalidData):
        await submit(
            hass, result, form_input(result, {"network": {"port_80_tcp": 70000}})
        )

    assert writes(supervisor) == []


async def test_supervisor_refuses_the_options(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    extra: App,
    supervisor: FakeSupervisor,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The Supervisor's check refuses: its message, without any password."""
    supervisor.verdict = (
        f"Type error for option 'x_password' ({PASSWORD}, {NEW_PASSWORD}) in An app. "
        f"Got {{'x_password': '{NEW_PASSWORD}', 'x_text': 'text'}}"
    )

    result = await open_form(hass, entry)
    result = await submit(
        hass, result, form_input(result, {"more": {"x_password": NEW_PASSWORD}})
    )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "options_refused"}
    error = result["description_placeholders"]["error"]
    assert error == "Type error for option 'x_password' ([hidden], [hidden]) in An app"
    [check] = writes(supervisor)
    assert check[0] == "addons.addon_config_validate"
    # The complete set: the stored options with the form's values
    assert check[2] == {**extra.options, "x_password": NEW_PASSWORD}
    assert PASSWORD not in caplog.text
    assert NEW_PASSWORD not in caplog.text


async def test_save_refused(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    extra: App,
    supervisor: FakeSupervisor,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The save itself is refused: a form error without any password."""
    supervisor.refusals["options"] = SupervisorBadRequestError(
        f"App has invalid options: {NEW_PASSWORD} is weak. "
        f"Got {{'x_password': '{NEW_PASSWORD}'}}"
    )

    result = await open_form(hass, entry)
    result = await submit(
        hass, result, form_input(result, {"more": {"x_password": NEW_PASSWORD}})
    )

    assert result["errors"] == {"base": "save_failed"}
    assert result["description_placeholders"]["error"] == (
        "App has invalid options: [hidden] is weak"
    )
    assert extra.options["x_password"] == PASSWORD
    assert "addons.restart_addon" not in supervisor.names()
    assert NEW_PASSWORD not in caplog.text


async def test_check_does_not_answer(
    hass: HomeAssistant, entry: MockConfigEntry, extra: App, supervisor: FakeSupervisor
) -> None:
    """The Supervisor does not answer the check: nothing is saved."""
    supervisor.failures["addons.addon_config_validate"] = SupervisorError("Busy")

    result = await open_form(hass, entry)
    result = await submit(hass, result, form_input(result, {"more": {"x_text": "new"}}))

    assert result["errors"] == {"base": "save_failed"}
    assert result["description_placeholders"]["error"] == "Busy"
    assert saves(supervisor) == []


async def test_nothing_changed(
    hass: HomeAssistant, entry: MockConfigEntry, extra: App, supervisor: FakeSupervisor
) -> None:
    """The form as it was: no check, no call, no restart."""
    result = await open_form(hass, entry)
    result = await submit(hass, result, form_input(result))

    assert_finished(result, entry)
    assert writes(supervisor) == []


@pytest.mark.parametrize(
    ("key", "on", "body"),
    [
        ("start_on_boot", False, {"boot": "manual"}),
        ("watchdog", True, {"watchdog": True}),
        ("auto_update", True, {"auto_update": True}),
        ("show_in_sidebar", True, {"ingress_panel": True}),
    ],
)
async def test_one_startup_setting(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    supervisor: FakeSupervisor,
    key: str,
    on: bool,
    body: dict[str, Any],
) -> None:
    """A start-up setting alone: one call with that field, no restart."""
    result = await open_form(hass, entry)
    result = await submit(hass, result, form_input(result, {"startup": {key: on}}))

    assert_finished(result, entry)
    assert writes(supervisor) == [("addons.set_addon_options", PRODUCT.app_id, body)]
    # The coordinator read it back: the switch shows it at once
    assert switch_state(hass, key) == ("on" if on else "off")


async def test_setting_switched_elsewhere_while_the_form_is_open(
    hass: HomeAssistant, entry: MockConfigEntry, app: App, supervisor: FakeSupervisor
) -> None:
    """Only what the user changed is sent: a switch flipped meanwhile stays."""
    result = await open_form(hass, entry)
    # The switch on the service's page, or the app's own page
    app.watchdog = True

    result = await submit(
        hass, result, form_input(result, {"startup": {"auto_update": True}})
    )

    assert_finished(result, entry)
    assert saves(supervisor) == [{"auto_update": True}]
    assert app.watchdog is True


async def test_options_changed_and_restarted(
    hass: HomeAssistant, entry: MockConfigEntry, extra: App, supervisor: FakeSupervisor
) -> None:
    """Check the complete set, save it with the setting in one call, restart."""
    stored = dict(extra.options)

    result = await open_form(hass, entry)
    result = await submit(
        hass,
        result,
        form_input(result, {"more": {"x_text": "new"}, "startup": {"watchdog": True}}),
    )
    assert writes(supervisor) == [
        ("addons.addon_config_validate", PRODUCT.app_id, stored | {"x_text": "new"}),
        (
            "addons.set_addon_options",
            PRODUCT.app_id,
            {"options": stored | {"x_text": "new"}, "watchdog": True},
        ),
    ]
    result = await finish_progress(hass, result)

    assert_finished(result, entry)
    assert writes(supervisor)[2:] == [("addons.restart_addon", PRODUCT.app_id)]
    assert extra.started
    assert switch_state(hass, "watchdog") == "on"
    assert switch_state(hass, "app") == "on"


async def test_restart_off(
    hass: HomeAssistant, entry: MockConfigEntry, extra: App, supervisor: FakeSupervisor
) -> None:
    """Restart switched off: saved, the app keeps running with its old options."""
    result = await open_form(hass, entry)
    result = await submit(
        hass, result, form_input(result, {"more": {"x_text": "new"}, RESTART: False})
    )

    assert_finished(result, entry)
    assert "addons.restart_addon" not in supervisor.names()
    assert extra.options["x_text"] == "new"


async def test_stopped_app_is_not_started(
    hass: HomeAssistant, entry: MockConfigEntry, extra: App, supervisor: FakeSupervisor
) -> None:
    """A stopped app takes its new options at its next start."""
    extra.started = False

    result = await open_form(hass, entry)
    result = await submit(hass, result, form_input(result, {"more": {"x_text": "new"}}))

    assert_finished(result, entry)
    assert not {"addons.restart_addon", "addons.start_addon"} & set(supervisor.names())


@pytest.mark.parametrize(
    "got", ["", f". Got {{'x_password': '{PASSWORD}'}}"], ids=["plain", "values"]
)
async def test_restart_refused(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    extra: App,
    supervisor: FakeSupervisor,
    caplog: pytest.LogCaptureFixture,
    got: str,
) -> None:
    """The restart fails: the settings are saved, the Supervisor's message shown.

    The start checks the options first and answers a refusal with all of
    them (". Got {...}"): no value in the abort or the log.
    """
    caplog.set_level(logging.DEBUG)
    supervisor.failures["addons.restart_addon"] = SupervisorBadRequestError(
        f"Cannot start app An app because port 8443 is already in use{got}"
    )

    result = await open_form(hass, entry)
    result = await submit(hass, result, form_input(result, {"more": {"x_text": "new"}}))
    result = await finish_progress(hass, result)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "start_failed"
    assert result["description_placeholders"]["error"] == (
        "Cannot start app An app because port 8443 is already in use"
    )
    assert PASSWORD not in str(result["description_placeholders"])
    assert PASSWORD not in caplog.text
    assert extra.options["x_text"] == "new"
    assert switch_state(hass, "app") == "off"


async def test_restart_ends_in_an_error(
    hass: HomeAssistant, entry: MockConfigEntry, extra: App, supervisor: FakeSupervisor
) -> None:
    """The Supervisor answers the restart, the app is in the state error."""
    supervisor.start_error = True

    result = await open_form(hass, entry)
    result = await submit(hass, result, form_input(result, {"more": {"x_text": "new"}}))
    result = await finish_progress(hass, result)

    assert result["reason"] == "start_failed"
    assert "state error" in result["description_placeholders"]["error"]


@pytest.mark.parametrize(
    ("slow_start", "reason", "error"),
    [(10**6, "still_starting", ""), (None, "start_failed", "state: stopped")],
)
async def test_restart_outlasts_the_limit(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    extra: App,
    supervisor: FakeSupervisor,
    monkeypatch: pytest.MonkeyPatch,
    slow_start: int | None,
    reason: str,
    error: str,
) -> None:
    """No answer within the limit: still starting, or did not start."""
    monkeypatch.setattr(f"{CONST}.RESTART_LIMIT", 0.05)
    supervisor.restart_seconds = 0.3
    supervisor.slow_start = slow_start

    result = await open_form(hass, entry)
    result = await submit(hass, result, form_input(result, {"more": {"x_text": "new"}}))
    result = await finish_progress(hass, result)

    assert result["reason"] == reason
    assert error in result["description_placeholders"]["error"]


@pytest.mark.parametrize("failure", [None, "Cannot start app An app: port in use"])
async def test_dialog_closed_during_restart(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    extra: App,
    supervisor: FakeSupervisor,
    caplog: pytest.LogCaptureFixture,
    failure: str | None,
) -> None:
    """Closing the dialog ends the wait, not the restart; a failure is logged.

    Without an option value: the start answers refused options with all of
    them (". Got {...}").
    """
    caplog.set_level(logging.DEBUG)
    if failure is not None:
        supervisor.failures["addons.restart_addon"] = SupervisorError(
            f"{failure}. Got {{'x_password': '{PASSWORD}'}}"
        )
    supervisor.restart_seconds = 0.1

    result = await open_form(hass, entry)
    result = await submit(hass, result, form_input(result, {"more": {"x_text": "new"}}))
    assert result["type"] is FlowResultType.SHOW_PROGRESS
    # Closed while the flow waits for the Supervisor's answer
    await asyncio.sleep(0.02)
    assert "addons.restart_addon" in supervisor.names()
    hass.config_entries.options.async_abort(result["flow_id"])
    await hass.async_block_till_done()

    assert supervisor.names().count("addons.restart_addon") == 1
    warnings = [
        record.getMessage()
        for record in caplog.records
        if record.levelno == logging.WARNING
        and "did not start again" in record.getMessage()
    ]
    if failure is None:
        assert extra.started
        assert warnings == []
    else:
        assert len(warnings) == 1
        assert failure in warnings[0]
    assert PASSWORD not in caplog.text


async def test_app_not_installed(
    hass: HomeAssistant, supervisor: FakeSupervisor, config_entry: MockConfigEntry
) -> None:
    """Without the app there is nothing to configure: set up again."""
    result = await open_form(hass, config_entry)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "app_not_installed"


async def test_app_removed_while_the_form_is_open(
    hass: HomeAssistant, entry: MockConfigEntry, supervisor: FakeSupervisor
) -> None:
    """The app is read again on submit."""
    result = await open_form(hass, entry)
    supervisor.apps.pop(PRODUCT.app_id)
    result = await submit(hass, result, form_input(result))

    assert result["reason"] == "app_not_installed"
    assert writes(supervisor) == []


async def test_supervisor_does_not_answer(
    hass: HomeAssistant, entry: MockConfigEntry, supervisor: FakeSupervisor
) -> None:
    """The Supervisor does not answer: abort with its message."""
    supervisor.failures["addons.addon_info"] = SupervisorError("Supervisor is starting")

    result = await open_form(hass, entry)

    assert result["reason"] == "app_info_failed"
    assert result["description_placeholders"]["error"] == "Supervisor is starting"


async def test_not_hassio(hass: HomeAssistant, config_entry: MockConfigEntry) -> None:
    """An entry on an installation without a Supervisor (a moved configuration)."""
    result = await open_form(hass, config_entry)

    assert result["reason"] == "not_hassio"


async def test_entry_is_left_as_it_is(
    hass: HomeAssistant, entry: MockConfigEntry, extra: App
) -> None:
    """The flow stores nothing in the entry, whatever its options are."""
    hass.config_entries.async_update_entry(entry, options={"kept": True})
    data = dict(entry.data)

    result = await open_form(hass, entry)
    result = await submit(hass, result, form_input(result, {"more": {"x_text": "new"}}))
    result = await finish_progress(hass, result)

    assert_finished(result, entry, {"kept": True})
    assert dict(entry.data) == data
