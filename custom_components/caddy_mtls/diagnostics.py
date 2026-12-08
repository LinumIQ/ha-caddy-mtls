"""Diagnostics of the Caddy mTLS Proxy integration."""

from typing import Any

from homeassistant.core import HomeAssistant

from .companion.coordinator import CompanionConfigEntry
from .companion.diagnostics import companion_diagnostics


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: CompanionConfigEntry
) -> dict[str, Any]:
    """Return the entry without its token, the app's state and its last status."""
    return companion_diagnostics(entry)
