"""Sensors of the Caddy mTLS Proxy integration."""

from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .companion.coordinator import CompanionConfigEntry
from .companion.payload import as_count, as_enum, as_timestamp, value_at
from .companion.sensor import CompanionSensorDescription, async_add_sensors
from .const import CERTIFICATE_STATES, UPSTREAM_STATES

# The coordinator does all requests
PARALLEL_UPDATES = 0

SENSORS = (
    CompanionSensorDescription(
        key="public_certificate",
        translation_key="public_certificate",
        device_class=SensorDeviceClass.ENUM,
        options=list(CERTIFICATE_STATES),
        value_fn=lambda payload: as_enum(
            value_at(payload, "public_certificate", "state"), CERTIFICATE_STATES
        ),
    ),
    CompanionSensorDescription(
        key="public_certificate_expiry",
        translation_key="public_certificate_expiry",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda payload: as_timestamp(
            value_at(payload, "public_certificate", "not_after")
        ),
    ),
    CompanionSensorDescription(
        key="ca_certificate_expiry",
        translation_key="ca_certificate_expiry",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda payload: as_timestamp(value_at(payload, "ca", "not_after")),
    ),
    CompanionSensorDescription(
        key="client_certificates",
        translation_key="client_certificates",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda payload: as_count(value_at(payload, "clients", "active")),
    ),
    CompanionSensorDescription(
        key="next_client_certificate_expiry",
        translation_key="next_client_certificate_expiry",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda payload: as_timestamp(
            value_at(payload, "clients", "next_expiry")
        ),
    ),
    CompanionSensorDescription(
        key="upstream",
        translation_key="upstream",
        device_class=SensorDeviceClass.ENUM,
        options=list(UPSTREAM_STATES),
        value_fn=lambda payload: as_enum(
            value_at(payload, "upstream", "state"), UPSTREAM_STATES
        ),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CompanionConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the certificate and connection sensors."""
    async_add_sensors(entry, async_add_entities, SENSORS)
