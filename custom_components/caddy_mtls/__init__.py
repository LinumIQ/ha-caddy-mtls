"""The Caddy mTLS Proxy integration: installs the app and shows its status."""

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .companion.coordinator import CompanionConfigEntry
from .companion.entry import async_setup_companion_entry, async_unload_companion_entry
from .const import PRODUCT

PLATFORMS = (Platform.BINARY_SENSOR, Platform.SENSOR, Platform.SWITCH)


async def async_setup_entry(hass: HomeAssistant, entry: CompanionConfigEntry) -> bool:
    """Set up the app's device and entities."""
    return await async_setup_companion_entry(hass, entry, PRODUCT, PLATFORMS)


async def async_unload_entry(hass: HomeAssistant, entry: CompanionConfigEntry) -> bool:
    """Unload the entities; the app keeps running."""
    return await async_unload_companion_entry(hass, entry, PLATFORMS)
