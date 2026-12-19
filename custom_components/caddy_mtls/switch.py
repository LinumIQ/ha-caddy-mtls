"""Switches of the Caddy mTLS Proxy integration."""

from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .companion.coordinator import CompanionConfigEntry
from .companion.switch import async_add_switches

# The coordinator does all reads; each change is its own Supervisor call,
# which the Supervisor applies on its own
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CompanionConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add App, Start on boot, Watchdog, Auto update and Show in sidebar."""
    async_add_switches(entry, async_add_entities)
