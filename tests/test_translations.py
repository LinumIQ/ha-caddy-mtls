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
APP_CONFIG: dict[str, Any] = yaml.safe_load(
    (Path(__file__).parents[1] / PRODUCT.app_folder / "config.yaml").read_text(
        encoding="utf-8"
    )
)


def fields(text: str) -> set[str]:
    """Return the placeholders a text uses."""
    return {name for _, name, _, _ in string.Formatter().parse(text) if name}


def test_parts_with_texts() -> None:
    """Texts exist for the setup, the entities and the errors, and none is empty.

    The integration has no options flow (test_init) and no selector with
    labels; hassfest refuses an empty object.
    """
    assert set(STRINGS) == {"config", "entity", "exceptions"}

    def check(node: Any, path: str) -> None:
        if isinstance(node, dict):
            assert node, path
            for key, value in node.items():
                check(value, f"{path}.{key}")
        else:
            assert isinstance(node, str), path
            assert node.strip(), path

    check(STRINGS, "strings")
    check(ICONS, "icons")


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
    # The closing texts have the paths of the app's web interface and of its
    # page as well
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
    """The dialog at the end of the setup leads to the app's web interface and page.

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
    # The sidebar entry, by the title the sidebar shows
    assert "the sidebar" in text
    assert "**{panel_title}**" in text
    # The app's own page has its settings and start behaviour: links to its
    # tabs Configuration and Info, and the switches of the tab Info
    assert "**Settings > Apps > {app_name}**" in text
    assert "[Configuration]({app_config_path})" in text
    assert "[Info]({app_info_path})" in text
    for name in ("Start on boot", "Watchdog", "Auto update", "Show in sidebar"):
        assert f"**{name}**" in text
    # The integration has no Configure (test_init)
    assert "Configure" not in text


def test_install_text_names_the_sidebar() -> None:
    """Confirming the installation also confirms the sidebar entry (test_config_flow)."""
    text = STRINGS["config"]["step"]["confirm_install"]["description"]
    assert "sidebar as **{panel_title}**" in text


def test_sidebar_title_is_the_apps() -> None:
    """The texts name the sidebar entry as the Supervisor titles it (config.yaml)."""
    assert PRODUCT.panel_title == APP_CONFIG.get("panel_title", APP_CONFIG["name"])


# Markdown the frontend shows as it is, outside a step's description: a link,
# bold text, code
MARKDOWN = re.compile(r"\]\(|\*\*|`")


def test_no_markdown_where_it_is_shown_raw() -> None:
    """A field's description is plain text.

    The frontend renders Markdown in a step's description, but shows a
    field's description as it is. Placeholders work there.
    """
    texts = [
        (f"{step_id}.{name}", text)
        for step_id, step in STRINGS["config"]["step"].items()
        for name, text in step.get("data_description", {}).items()
    ]
    # Only the form of the start options has fields
    assert bool(texts) == bool(PRODUCT.start_options)
    for where, text in texts:
        assert not MARKDOWN.search(text), where


def test_exception_texts() -> None:
    """The errors the entry and the coordinator raise have their texts."""
    exceptions = STRINGS["exceptions"]
    assert set(exceptions) == {"not_hassio", "supervisor_failed"}
    assert fields(exceptions["not_hassio"]["message"]) == set()
    assert fields(exceptions["supervisor_failed"]["message"]) == {"error"}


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
