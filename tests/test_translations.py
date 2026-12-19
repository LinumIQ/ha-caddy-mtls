"""Tests that every text the integration shows exists, and no other."""

import importlib
import json
from pathlib import Path
import re
import string
from typing import Any

import pytest
import yaml

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er, translation
from pytest_homeassistant.common import MockConfigEntry

from .const import COMPONENT, DOMAIN, PRODUCT

COMPONENT_DIR = Path(__file__).parents[1] / "custom_components" / DOMAIN
STRINGS: dict[str, Any] = json.loads(
    (COMPONENT_DIR / "translations" / "en.json").read_text(encoding="utf-8")
)
ICONS: dict[str, Any] = json.loads(
    (COMPONENT_DIR / "icons.json").read_text(encoding="utf-8")
)
flow = importlib.import_module(f"{COMPONENT}.companion.flow")
options_flow = importlib.import_module(f"{COMPONENT}.companion.options_flow")
switch = importlib.import_module(f"{COMPONENT}.companion.switch")
APP_CONFIG: dict[str, Any] = yaml.safe_load(
    (Path(__file__).parents[1] / PRODUCT.app_folder / "config.yaml").read_text(
        encoding="utf-8"
    )
)
APP_SCHEMA: dict[str, Any] = APP_CONFIG["schema"]
LAYOUT = PRODUCT.options_layout
# An option's type in config.yaml: match(<pattern>), list(<a>|<b>), maybe "?"
MATCH = re.compile(r"^match\((?P<pattern>.*)\)\??$")
CHOICES = re.compile(r"^list\((?P<choices>.*)\)\??$")


def element(value: Any) -> Any:
    """Return the type of an option, or of the elements of a list option."""
    return value[0] if isinstance(value, list) else value


def fields(text: str) -> set[str]:
    """Return the placeholders a text uses."""
    return {name for _, name, _, _ in string.Formatter().parse(text) if name}


def test_flow_texts() -> None:
    """Every abort reason, progress step, form and created entry has its text."""
    config = STRINGS["config"]
    assert set(config["abort"]) == set(flow.ABORT_REASONS)
    assert set(config["progress"]) == set(flow.PROGRESS_STEPS)
    forms = set(flow.FORM_STEPS)
    if PRODUCT.start_options:
        forms.add(flow.OPTIONS_STEP)
        step = config["step"][flow.OPTIONS_STEP]
        keys = {option.key for option in PRODUCT.start_options}
        assert set(step["data"]) == keys
        assert set(step["data_description"]) == keys
        assert set(config["error"]) == {
            flow.option_error(option.kind) for option in PRODUCT.start_options
        }
    else:
        assert "error" not in config
    assert set(config["step"]) == forms
    assert fields(config["flow_title"]) == {"name"}
    # The flow names one of these as its entry's description (test_config_flow)
    assert set(config["create_entry"]) == set(flow.ENTRY_TEXTS)


def test_flow_placeholders_are_given() -> None:
    """A text uses only placeholders the flow fills in."""
    given = set(flow.CompanionConfigFlow._placeholders(_FlowStub())) | {"error"}
    config = STRINGS["config"]
    texts = [
        *config["abort"].values(),
        *config["progress"].values(),
        *(
            text
            for step_id, step in config["step"].items()
            if step_id != "use_app"
            for text in _strings(step)
        ),
    ]
    for text in texts:
        assert fields(text) <= given, text
    # The form that names a copy of the app found under another ID
    found = set(flow.FOUND_APP_PLACEHOLDERS)
    for text in _strings(config["step"]["use_app"]):
        assert fields(text) <= given | found, text
    assert found <= fields(config["step"]["use_app"]["description"])
    # Core's own aborts give no placeholders
    for reason in ("already_configured", "not_hassio", "not_own_app"):
        assert fields(config["abort"][reason]) == set()
    # The closing texts have the path of the app's web interface as well
    closing = given | set(flow.ENTRY_PLACEHOLDERS)
    for text in config["create_entry"].values():
        assert fields(text) <= closing, text


class _FlowStub:
    """Enough of a flow to ask it for its placeholders."""

    product = PRODUCT


def _strings(node: Any) -> list[str]:
    """Return every text below a node."""
    if isinstance(node, str):
        return [node]
    return [text for value in node.values() for text in _strings(value)]


@pytest.mark.parametrize("key", flow.ENTRY_TEXTS)
async def test_closing_text(hass: HomeAssistant, key: str) -> None:
    """The dialog at the end of the setup says how to open the app's web interface.

    Once the flow has created the entry, the frontend shows the "config"
    translation create_entry.<description or "default"> with the entry's
    placeholders (test_config_flow says which path gives which).
    """
    texts = await translation.async_get_translations(hass, "en", "config", {DOMAIN})
    text = texts[f"component.{DOMAIN}.config.create_entry.{key}"]
    # A link to the app's panel at /app/<app ID>, which opens inside Home
    # Assistant and closes the finished dialog
    assert re.search(r"\[[^\]]+\]\(\{web_ui_path\}\)", text)
    # The link on the service's page, where the dialog leads when it is
    # finished (the frontend's label ui.panel.config.devices.open_configuration_url;
    # the link is the device's configuration_url, test_init)
    assert "**Visit** on the service's page" in text
    # The sidebar entry, by the title the sidebar shows, and the switch
    assert "the sidebar" in text
    assert "**{panel_title}**" in text
    assert "**Show in sidebar**" in text
    # Where the app's settings are (test_options_flow)
    assert "**Configure** on this integration's entry" in text


def test_install_text_names_the_sidebar() -> None:
    """Confirming the installation also confirms the sidebar entry (test_config_flow)."""
    text = STRINGS["config"]["step"]["confirm_install"]["description"]
    assert "sidebar as **{panel_title}**" in text


def test_sidebar_title_is_the_apps() -> None:
    """The texts name the sidebar entry as the Supervisor titles it (config.yaml)."""
    assert PRODUCT.panel_title == APP_CONFIG.get("panel_title", APP_CONFIG["name"])


def test_options_layout_is_the_apps() -> None:
    """Each option of config.yaml is in one section or hidden; checks match it."""
    arranged = [key for part in LAYOUT.sections for key in part.options]
    assert len(arranged) == len(set(arranged))
    assert set(arranged).isdisjoint(LAYOUT.hidden)
    assert set(arranged) | LAYOUT.hidden == set(APP_SCHEMA)
    keys = [part.key for part in LAYOUT.sections]
    assert len(keys) == len(set(keys))
    assert set(keys).isdisjoint(
        {
            options_flow.SECTION_NETWORK,
            options_flow.SECTION_STARTUP,
            options_flow.SECTION_MORE,
        }
    )
    rules = {rule.key: rule for rule in LAYOUT.rules}
    assert len(rules) == len(LAYOUT.rules)
    assert set(rules) <= set(arranged)
    for key, value in APP_SCHEMA.items():
        kind = element(value)
        if key in LAYOUT.hidden or not isinstance(kind, str):
            continue
        # The Supervisor's UI schema has neither (supervisor apps/options.py)
        if match := MATCH.match(kind):
            assert rules[key].pattern == match["pattern"], key
        if kind.rstrip("?") == "port":
            assert rules[key].port, key
    for rule in LAYOUT.rules:
        if rule.pattern is not None:
            re.compile(rule.pattern)


def test_options_texts() -> None:
    """Every section, field, error, abort and progress of Configure has its text."""
    texts = STRINGS["options"]
    assert set(texts["abort"]) == set(options_flow.ABORT_REASONS)
    assert set(texts["progress"]) == set(options_flow.PROGRESS_STEPS)
    assert set(texts["error"]) == set(options_flow.ERRORS) | {
        rule.error for rule in LAYOUT.rules if rule.error
    }
    assert set(texts["step"]) == {options_flow.STEP}
    step = texts["step"][options_flow.STEP]
    assert step["title"]
    assert step["description"]
    assert set(step["data"]) == {options_flow.RESTART}
    assert set(step["data_description"]) <= set(step["data"])
    expected = {part.key: set(part.options) for part in LAYOUT.sections}
    if ports := APP_CONFIG.get("ports"):
        expected[options_flow.SECTION_NETWORK] = {
            options_flow.port_field(port) for port in ports
        }
    expected[options_flow.SECTION_STARTUP] = set(options_flow.STARTUP_SETTINGS)
    expected[options_flow.SECTION_MORE] = set()
    assert set(step["sections"]) == set(expected)
    for key, names in expected.items():
        part = step["sections"][key]
        assert part["name"], key
        assert set(part.get("data", {})) == names, key
        assert all(part.get("data", {}).values()), key
        # hassfest checks this for a step's own fields only
        assert set(part.get("data_description", {})) <= names, key


# Markdown the frontend shows as it is, outside a step's description: a link,
# bold text, code
MARKDOWN = re.compile(r"\]\(|\*\*|`")


def test_no_markdown_where_it_is_shown_raw() -> None:
    """A section's description and a field's description are plain text.

    The frontend renders Markdown in a step's description, but shows a
    section's description (ha-form-expandable.ts) and a field's description
    as they are. Placeholders work there.
    """
    texts: list[tuple[str, str]] = []

    def collect(node: Any, path: str) -> None:
        if not isinstance(node, dict):
            return
        for key, value in node.items():
            if key == "data_description":
                texts.extend(
                    (f"{path}.{key}.{name}", text) for name, text in value.items()
                )
            elif key == "sections":
                for name, part in value.items():
                    if "description" in part:
                        texts.append((f"{path}.{key}.{name}", part["description"]))
                    collect(part, f"{path}.{key}.{name}")
            else:
                collect(value, f"{path}.{key}")

    collect(STRINGS, "")
    assert texts
    for where, text in texts:
        assert not MARKDOWN.search(text), where


def test_restart_text_says_access_pauses() -> None:
    """Restarting the app interrupts access to Home Assistant through it."""
    text = STRINGS["options"]["step"]["init"]["data_description"]["restart_app"]
    assert "The settings are saved first" in text
    assert "access to Home Assistant through it pauses" in text


def test_options_placeholders_are_given() -> None:
    """A text of Configure uses only placeholders the flow fills in."""
    texts = STRINGS["options"]
    given = set(options_flow.CompanionOptionsFlow._placeholders(_OptionsFlowStub()))
    for text in _strings(texts):
        assert fields(text) <= given | {"error"}, text
    for key in ("options_refused", "save_failed"):
        assert fields(texts["error"][key]) == {"error"}
    for key in ("app_info_failed", "start_failed"):
        assert "error" in fields(texts["abort"][key])
    assert fields(texts["abort"]["not_hassio"]) == set()


class _OptionsFlowStub:
    """Enough of the options flow to ask it for its placeholders."""

    _product = PRODUCT
    _slug = PRODUCT.app_id


def test_choice_labels() -> None:
    """Every choice of a list(...) option on the form has its label, no more."""
    expected = {
        key: set(match["choices"].split("|"))
        for key, value in APP_SCHEMA.items()
        if key not in LAYOUT.hidden
        and isinstance(kind := element(value), str)
        and (match := CHOICES.match(kind))
    }
    labels = STRINGS.get("selector", {})
    assert set(labels) == set(expected)
    for key, choices in expected.items():
        assert set(labels[key]["options"]) == choices, key
        assert all(labels[key]["options"].values()), key


def test_exception_texts() -> None:
    """The errors the entry, the coordinator and the switches raise have their texts."""
    exceptions = STRINGS["exceptions"]
    assert set(exceptions) == {"not_hassio", "supervisor_failed", *switch.EXCEPTIONS}
    assert fields(exceptions["not_hassio"]["message"]) == set()
    for key in ("supervisor_failed", *switch.EXCEPTIONS):
        assert fields(exceptions[key]["message"]) == {"error"}, key


@pytest.mark.usefixtures("running_app", "status")
async def test_entity_texts_and_icons(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    entity_registry: er.EntityRegistry,
) -> None:
    """Every entity with a translation key has its name and states, no more."""
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    texts = STRINGS["entity"]
    icons = ICONS["entity"]
    used: set[tuple[str, str]] = set()
    for entry in er.async_entries_for_config_entry(
        entity_registry, config_entry.entry_id
    ):
        if entry.translation_key is None:
            # Named after its device class, which Home Assistant translates
            assert entry.original_device_class is not None
            continue
        used.add((entry.domain, entry.translation_key))
        text = texts[entry.domain][entry.translation_key]
        assert text["name"]
        options = (entry.capabilities or {}).get("options")
        assert set(text.get("state", {})) == set(options or ())
        icon = icons.get(entry.domain, {}).get(entry.translation_key)
        if icon is not None:
            states = icon.get("state", {})
            assert set(states) <= set(options or ())
            assert icon["default"] not in states.values()
    assert {
        (platform, key) for platform, entities in texts.items() for key in entities
    } == used
    assert {
        (platform, key) for platform, entities in icons.items() for key in entities
    } <= used
