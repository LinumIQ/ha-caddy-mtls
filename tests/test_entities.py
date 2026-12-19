"""Tests of the entities of the Caddy mTLS Proxy integration."""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import pytest

from custom_components.caddy_mtls.const import CERTIFICATE_STATES, UPSTREAM_STATES
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNKNOWN, EntityCategory
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from .const import DOMAIN, STATUS

pytestmark = pytest.mark.usefixtures("running_app")

ENTITIES = {
    ("binary_sensor", "running"),
    ("binary_sensor", "problem"),
    ("sensor", "public_certificate"),
    ("sensor", "public_certificate_expiry"),
    ("sensor", "ca_certificate_expiry"),
    ("sensor", "client_certificates"),
    ("sensor", "next_client_certificate_expiry"),
    ("sensor", "upstream"),
    ("switch", "app"),
    ("switch", "start_on_boot"),
    ("switch", "watchdog"),
    ("switch", "auto_update"),
    ("switch", "show_in_sidebar"),
}


async def setup_with_status(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    status: Callable[..., None],
    payload: dict[str, Any],
) -> None:
    """Set up the entry with the app answering the payload."""
    status(payload)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


def get_state(hass: HomeAssistant, platform: str, key: str) -> State:
    """Return the state of the entity with the given key."""
    entity_id = er.async_get(hass).async_get_entity_id(
        platform, DOMAIN, f"{DOMAIN}_{key}"
    )
    assert entity_id is not None
    state = hass.states.get(entity_id)
    assert state is not None
    return state


def timestamp(text: str) -> str:
    """Return a time as Home Assistant shows a timestamp sensor's state."""
    return datetime.fromisoformat(text).astimezone(UTC).isoformat()


async def test_entities(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    status: Callable[..., None],
    entity_registry: er.EntityRegistry,
) -> None:
    """A valid certificate and an upstream that accepts the addresses."""
    await setup_with_status(hass, config_entry, status, STATUS)

    entries = er.async_entries_for_config_entry(entity_registry, config_entry.entry_id)
    assert {(entry.domain, entry.unique_id) for entry in entries} == {
        (platform, f"{DOMAIN}_{key}") for platform, key in ENTITIES
    }
    ca_entry = entity_registry.async_get(
        get_state(hass, "sensor", "ca_certificate_expiry").entity_id
    )
    assert ca_entry is not None
    assert ca_entry.entity_category is EntityCategory.DIAGNOSTIC
    assert get_state(hass, "binary_sensor", "running").state == STATE_ON
    assert get_state(hass, "binary_sensor", "problem").state == STATE_OFF
    certificate = get_state(hass, "sensor", "public_certificate")
    assert certificate.state == "ok"
    assert certificate.attributes["options"] == list(CERTIFICATE_STATES)
    assert get_state(hass, "sensor", "public_certificate_expiry").state == timestamp(
        "2027-03-01T12:00:00+00:00"
    )
    assert get_state(hass, "sensor", "ca_certificate_expiry").state == timestamp(
        "2036-11-27T10:00:00+00:00"
    )
    clients = get_state(hass, "sensor", "client_certificates")
    assert clients.state == "2"
    assert clients.attributes["state_class"] == "measurement"
    assert get_state(
        hass, "sensor", "next_client_certificate_expiry"
    ).state == timestamp("2027-11-27T10:00:00+00:00")
    upstream = get_state(hass, "sensor", "upstream")
    assert upstream.state == "accepted"
    assert upstream.attributes["options"] == list(UPSTREAM_STATES)
    assert upstream.entity_id == "sensor.caddy_mtls_proxy_connection_to_home_assistant"


async def test_missing_certificate(
    hass: HomeAssistant, config_entry: MockConfigEntry, status: Callable[..., None]
) -> None:
    """No certificate yet, no client certificates, Home Assistant refuses."""
    payload = {
        **STATUS,
        "public_certificate": {"state": "missing", "not_after": None, "issuer": None},
        "clients": {"active": 0, "revoked": 0, "next_expiry": None},
        "upstream": {"state": "broken"},
        "problem": True,
        "messages": ["No public certificate for home.example.com."],
    }

    await setup_with_status(hass, config_entry, status, payload)

    assert get_state(hass, "sensor", "public_certificate").state == "missing"
    assert get_state(hass, "sensor", "public_certificate_expiry").state == STATE_UNKNOWN
    assert get_state(hass, "sensor", "client_certificates").state == "0"
    assert (
        get_state(hass, "sensor", "next_client_certificate_expiry").state
        == STATE_UNKNOWN
    )
    assert get_state(hass, "sensor", "upstream").state == "broken"
    problem = get_state(hass, "binary_sensor", "problem")
    assert problem.state == STATE_ON
    assert problem.attributes["messages"] == [
        "No public certificate for home.example.com."
    ]


@pytest.mark.parametrize(
    "payload",
    [
        # "unknown" is the app's own word for a state it cannot tell
        {
            **STATUS,
            "public_certificate": {"state": "unknown"},
            "ca": {"not_after": "2036-11-27T10:00:00"},
            "clients": {"active": -1, "next_expiry": "next year"},
            "upstream": {"state": "unknown"},
        },
        # States of a newer app, wrong types, and keys missing altogether
        {
            "api": 1,
            "app": "caddy_mtls",
            "public_certificate": {"state": "revoked", "not_after": 1767225600},
            "ca": "2036-11-27T10:00:00+00:00",
            "clients": {"active": True},
            "upstream": {"state": "a_newer_state"},
        },
    ],
)
async def test_values_outside_the_contract_are_unknown(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    status: Callable[..., None],
    payload: dict[str, Any],
) -> None:
    """A value the integration does not know is unknown, never an error."""
    await setup_with_status(hass, config_entry, status, payload)

    for key in (
        "public_certificate",
        "public_certificate_expiry",
        "ca_certificate_expiry",
        "client_certificates",
        "next_client_certificate_expiry",
        "upstream",
    ):
        assert get_state(hass, "sensor", key).state == STATE_UNKNOWN, key
