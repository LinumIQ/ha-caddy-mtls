"""Tests that every text the integration shows exists, and no other."""

import importlib
import json
from pathlib import Path
import string
from typing import Any

import pytest

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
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


def fields(text: str) -> set[str]:
    """Return the placeholders a text uses."""
    return {name for _, name, _, _ in string.Formatter().parse(text) if name}


def test_flow_texts() -> None:
    """Every abort reason, progress step and form of the flow has its text."""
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


class _FlowStub:
    """Enough of a flow to ask it for its placeholders."""

    product = PRODUCT


def _strings(node: Any) -> list[str]:
    """Return every text below a node."""
    if isinstance(node, str):
        return [node]
    return [text for value in node.values() for text in _strings(value)]


def test_exception_texts() -> None:
    """The errors the entry and the coordinator raise have their texts."""
    assert set(STRINGS["exceptions"]) == {"not_hassio", "supervisor_failed"}
    assert fields(STRINGS["exceptions"]["supervisor_failed"]["message"]) == {"error"}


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
