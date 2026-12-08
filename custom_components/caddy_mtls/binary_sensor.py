"""Binary sensors of the Caddy mTLS Proxy integration."""

from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .companion.binary_sensor import async_add_binary_sensors
from .companion.coordinator import CompanionConfigEntry

# The coordinator does all requests
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CompanionConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add Running and Problem."""
    async_add_binary_sensors(entry, async_add_entities, ())
