"""Tests of the diagnostics: no token and nothing that names the installation."""

from collections.abc import Callable
import json

import pytest

from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.components.diagnostics import get_diagnostics_for_config_entry
from pytest_homeassistant.typing import ClientSessionGenerator

from .const import ENTRY_DATA, PRODUCT, STATUS, TOKEN
from .supervisor import FakeSupervisor

REDACTED = "**REDACTED**"


async def test_diagnostics(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    running_app: FakeSupervisor,
    config_entry: MockConfigEntry,
    status: Callable[..., None],
) -> None:
    """The entry without its token, the app's state and the last status."""
    status(
        {
            **STATUS,
            "problem": True,
            "messages": ["No public certificate for home.example.com."],
        }
    )
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    result = await get_diagnostics_for_config_entry(hass, hass_client, config_entry)

    assert result["entry"]["data"] == {**ENTRY_DATA, "token": REDACTED}
    assert result["app"] == {
        "slug": PRODUCT.app_id,
        "running": True,
        "version": "3.0.0",
    }
    assert result["last_update_success"] is True
    assert result["status_available"] is True
    last_status = result["last_status"]
    assert last_status["domain"] == REDACTED
    assert last_status["public_certificate"]["state"] == "ok"
    assert last_status["messages"] == [f"No public certificate for {REDACTED}."]
    text = json.dumps(result)
    assert TOKEN not in text
    assert "home.example.com" not in text


@pytest.mark.usefixtures("status")
async def test_diagnostics_of_a_stopped_app(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    running_app: FakeSupervisor,
    config_entry: MockConfigEntry,
) -> None:
    """A stopped app has given no status yet."""
    running_app.stop(PRODUCT.app_id)
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    result = await get_diagnostics_for_config_entry(hass, hass_client, config_entry)

    assert result["app"]["running"] is False
    assert result["status_available"] is False
    assert result["last_status"] is None
