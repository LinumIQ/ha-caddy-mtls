"""Tests of the switches that start the app and change how the Supervisor runs it."""

import asyncio
import logging
import traceback
from typing import Any

from aiohasupervisor import SupervisorBadRequestError, SupervisorTimeoutError
from aiohasupervisor.models import AddonBoot
import pytest

from homeassistant.auth.const import GROUP_ID_USER
from homeassistant.const import (
    SERVICE_TOGGLE,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    EntityCategory,
)
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import HomeAssistantError, Unauthorized
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry, MockUser

from .const import COMPONENT, DOMAIN, PRODUCT
from .supervisor import TIMEOUT, FakeSupervisor

pytestmark = pytest.mark.usefixtures("status")

LOGGER = f"{COMPONENT}.companion"
SLUG = PRODUCT.app_id
SETTINGS = ("start_on_boot", "watchdog", "auto_update", "show_in_sidebar")
# An option value that must never reach an error or a log line
OPTION_VALUE = "header-key-0123456789-abcdefghijklmnopq"
# What each setting switch sends when it is switched on and off: one field,
# as the app's own page sends it
BODIES = {
    "start_on_boot": ({"boot": "auto"}, {"boot": "manual"}),
    "watchdog": ({"watchdog": True}, {"watchdog": False}),
    "auto_update": ({"auto_update": True}, {"auto_update": False}),
    "show_in_sidebar": ({"ingress_panel": True}, {"ingress_panel": False}),
}


async def setup_entry(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Set up the entry and wait until its platforms are there."""
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def poll(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Let the coordinator poll once, as its timer would."""
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()


def entity_id(hass: HomeAssistant, key: str) -> str:
    """Return the entity ID of the switch with the given key."""
    found = er.async_get(hass).async_get_entity_id("switch", DOMAIN, f"{DOMAIN}_{key}")
    assert found is not None
    return found


def state(hass: HomeAssistant, key: str) -> str:
    """Return the state of the switch with the given key."""
    current = hass.states.get(entity_id(hass, key))
    assert current is not None
    return current.state


async def switch(
    hass: HomeAssistant, key: str, service: str, context: Context | None = None
) -> None:
    """Switch a switch as the frontend, an automation or a voice assistant does."""
    await hass.services.async_call(
        "switch",
        service,
        {"entity_id": entity_id(hass, key)},
        blocking=True,
        context=context,
    )
    await hass.async_block_till_done()


def changes(supervisor: FakeSupervisor) -> list[tuple[Any, ...]]:
    """Return the calls that change the app, in order."""
    return [
        call
        for call in supervisor.calls
        if call[0]
        in {"addons.set_addon_options", "addons.start_addon", "addons.stop_addon"}
    ]


async def test_switches_show_what_the_supervisor_holds(
    hass: HomeAssistant,
    running_app: FakeSupervisor,
    config_entry: MockConfigEntry,
    entity_registry: er.EntityRegistry,
) -> None:
    """A freshly installed app: started, Start on boot on, the rest off."""
    app = running_app.apps[SLUG]
    app.auto_update = True

    await setup_entry(hass, config_entry)

    assert state(hass, "app") == STATE_ON
    assert state(hass, "start_on_boot") == STATE_ON
    assert state(hass, "watchdog") == STATE_OFF
    assert state(hass, "auto_update") == STATE_ON
    assert state(hass, "show_in_sidebar") == STATE_OFF
    for key in ("app", *SETTINGS):
        entry = entity_registry.async_get(entity_id(hass, key))
        assert entry is not None
        # The device page's card Configuration; not exposed to voice assistants
        assert entry.entity_category is EntityCategory.CONFIG
        assert entry.device_id is not None
    assert changes(running_app) == []


@pytest.mark.parametrize("key", SETTINGS)
async def test_setting_switch(
    hass: HomeAssistant,
    running_app: FakeSupervisor,
    config_entry: MockConfigEntry,
    key: str,
) -> None:
    """Each switch sends its one field and then shows what the Supervisor holds."""
    await setup_entry(hass, config_entry)
    on_body, off_body = BODIES[key]
    options = dict(running_app.apps[SLUG].options)

    await switch(hass, key, SERVICE_TURN_OFF)

    assert state(hass, key) == STATE_OFF
    await switch(hass, key, SERVICE_TURN_ON)

    assert state(hass, key) == STATE_ON
    assert changes(running_app) == [
        ("addons.set_addon_options", SLUG, off_body),
        ("addons.set_addon_options", SLUG, on_body),
    ]
    # Nothing else of the app changed
    assert running_app.apps[SLUG].started
    assert running_app.apps[SLUG].options == options


async def test_start_on_boot_sends_the_supervisors_values(
    hass: HomeAssistant, running_app: FakeSupervisor, config_entry: MockConfigEntry
) -> None:
    """Start on boot off is the boot setting "manual", on is "auto"."""
    await setup_entry(hass, config_entry)

    await switch(hass, "start_on_boot", SERVICE_TURN_OFF)

    assert running_app.apps[SLUG].boot is AddonBoot.MANUAL


async def test_app_switch_stops_and_starts_the_app(
    hass: HomeAssistant, running_app: FakeSupervisor, config_entry: MockConfigEntry
) -> None:
    """App off stops the app, App on starts it; Running follows at once."""
    await setup_entry(hass, config_entry)

    await switch(hass, "app", SERVICE_TURN_OFF)

    assert state(hass, "app") == STATE_OFF
    assert not running_app.apps[SLUG].started
    running = hass.states.get(
        er.async_get(hass).async_get_entity_id(
            "binary_sensor", DOMAIN, f"{DOMAIN}_running"
        )
        or ""
    )
    assert running is not None
    assert running.state == STATE_OFF

    await switch(hass, "app", SERVICE_TURN_ON)

    assert state(hass, "app") == STATE_ON
    assert changes(running_app) == [
        ("addons.stop_addon", SLUG),
        ("addons.start_addon", SLUG),
    ]


async def test_slow_start_is_not_an_error(
    hass: HomeAssistant,
    running_app: FakeSupervisor,
    config_entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The client stops waiting after 60 s, the Supervisor goes on starting."""
    running_app.stop(SLUG)
    await setup_entry(hass, config_entry)
    # The refresh after the call still finds the app starting
    running_app.slow_start = 1

    await switch(hass, "app", SERVICE_TURN_ON)

    # The Supervisor waits for the app's health check (STARTUP)
    assert state(hass, "app") == STATE_OFF
    assert any(
        record.levelno == logging.INFO and "longer than a minute" in record.message
        for record in caplog.records
        if record.name == LOGGER
    )
    await poll(hass, config_entry)

    assert state(hass, "app") == STATE_ON
    assert running_app.names().count("addons.start_addon") == 1


async def test_slow_stop_is_not_an_error(
    hass: HomeAssistant,
    running_app: FakeSupervisor,
    config_entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A stop the client gave up on goes on in the Supervisor as well."""
    await setup_entry(hass, config_entry)
    running_app.failures["addons.stop_addon"] = SupervisorTimeoutError(TIMEOUT)

    await switch(hass, "app", SERVICE_TURN_OFF)

    assert "longer than a minute to stop" in caplog.text


async def test_one_start_for_two_requests(
    hass: HomeAssistant,
    running_app: FakeSupervisor,
    config_entry: MockConfigEntry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A start while one runs waits for it instead of sending a second one.

    The app's manager keeps one start task, which a setup of the app shares.
    """
    running_app.stop(SLUG)
    await setup_entry(hass, config_entry)
    started = asyncio.Event()
    start_addon = running_app.addons.start_addon

    async def slow_start(slug: str) -> None:
        await started.wait()
        await start_addon(slug)

    monkeypatch.setattr(running_app.addons, "start_addon", slow_start)
    target = {"entity_id": entity_id(hass, "app")}
    calls = [
        hass.async_create_task(
            hass.services.async_call("switch", SERVICE_TURN_ON, target, blocking=True)
        )
        for _ in range(2)
    ]
    for _ in range(10):
        await asyncio.sleep(0)
    started.set()
    await asyncio.gather(*calls)
    await hass.async_block_till_done()

    assert running_app.names().count("addons.start_addon") == 1
    assert state(hass, "app") == STATE_ON


@pytest.mark.parametrize(
    ("key", "service", "failing", "translation_key"),
    [
        ("app", SERVICE_TURN_ON, "addons.start_addon", "app_start_failed"),
        ("app", SERVICE_TURN_OFF, "addons.stop_addon", "app_stop_failed"),
    ],
)
async def test_refused_start_or_stop(
    hass: HomeAssistant,
    running_app: FakeSupervisor,
    config_entry: MockConfigEntry,
    key: str,
    service: str,
    failing: str,
    translation_key: str,
) -> None:
    """A refused start or stop is an error with the Supervisor's message."""
    if service == SERVICE_TURN_ON:
        running_app.stop(SLUG)
    await setup_entry(hass, config_entry)
    before = state(hass, key)
    running_app.failures[failing] = SupervisorBadRequestError("Port 443 is in use")

    with pytest.raises(HomeAssistantError) as raised:
        await switch(hass, key, service)

    assert raised.value.translation_domain == DOMAIN
    assert raised.value.translation_key == translation_key
    assert raised.value.translation_placeholders == {"error": "Port 443 is in use"}
    assert state(hass, key) == before


async def test_refused_start_shows_no_option_value(
    hass: HomeAssistant,
    running_app: FakeSupervisor,
    config_entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A start refused for the stored options: no value in the error, chain or log.

    The Supervisor's start checks the stored options first and answers a
    refusal with all of them (". Got {...}"). Core shows the error as a
    toast, logs its text and, at DEBUG, its traceback with the chain.
    """
    caplog.set_level(logging.DEBUG)
    running_app.stop(SLUG)
    await setup_entry(hass, config_entry)
    refusal = f"App {SLUG} has invalid options: Unknown secret 'header_key'"
    running_app.failures["addons.start_addon"] = SupervisorBadRequestError(
        f"{refusal}. Got {{'header_auth_key': '{OPTION_VALUE}'}}"
    )

    with pytest.raises(HomeAssistantError) as raised:
        await switch(hass, "app", SERVICE_TURN_ON)

    assert raised.value.translation_placeholders == {"error": refusal}
    assert raised.value.__cause__ is None
    assert raised.value.__suppress_context__
    assert OPTION_VALUE not in str(raised.value)
    assert OPTION_VALUE not in "".join(traceback.format_exception(raised.value))
    assert OPTION_VALUE not in caplog.text


async def test_refused_setting(
    hass: HomeAssistant, running_app: FakeSupervisor, config_entry: MockConfigEntry
) -> None:
    """A refused setting is an error with the Supervisor's message; it stays."""
    await setup_entry(hass, config_entry)
    message = f"App {SLUG} can't change boot, it is set to manual_only"
    running_app.refusals["boot"] = SupervisorBadRequestError(message)

    with pytest.raises(HomeAssistantError) as raised:
        await switch(hass, "start_on_boot", SERVICE_TURN_OFF)

    assert raised.value.translation_key == "setting_failed"
    assert raised.value.translation_placeholders == {"error": message}
    assert state(hass, "start_on_boot") == STATE_ON
    assert running_app.apps[SLUG].boot is AddonBoot.AUTO


async def test_unavailable_while_the_app_is_not_installed(
    hass: HomeAssistant, running_app: FakeSupervisor, config_entry: MockConfigEntry
) -> None:
    """An app removed after the setup: every switch unavailable, no failed poll."""
    await setup_entry(hass, config_entry)
    app = running_app.apps.pop(SLUG)

    await poll(hass, config_entry)

    assert config_entry.runtime_data.last_update_success
    for key in ("app", *SETTINGS):
        assert state(hass, key) == STATE_UNAVAILABLE, key

    running_app.apps[SLUG] = app
    await poll(hass, config_entry)

    assert state(hass, "app") == STATE_ON


async def test_unavailable_while_the_supervisor_does_not_answer(
    hass: HomeAssistant, running_app: FakeSupervisor, config_entry: MockConfigEntry
) -> None:
    """Without an answer from the Supervisor nothing is known."""
    await setup_entry(hass, config_entry)
    running_app.failures["addons.addon_info"] = SupervisorBadRequestError("busy")

    await poll(hass, config_entry)

    for key in ("app", *SETTINGS):
        assert state(hass, key) == STATE_UNAVAILABLE, key


async def test_show_in_sidebar_needs_a_web_interface(
    hass: HomeAssistant, running_app: FakeSupervisor, config_entry: MockConfigEntry
) -> None:
    """An app without ingress has no sidebar setting (the Supervisor reports None)."""
    running_app.apps[SLUG].ingress_panel = None

    await setup_entry(hass, config_entry)

    assert state(hass, "show_in_sidebar") == STATE_UNAVAILABLE
    assert state(hass, "start_on_boot") == STATE_ON


async def normal_user(hass: HomeAssistant) -> MockUser:
    """Return a user who is not an administrator but may control every entity."""
    group = await hass.auth.async_get_group(GROUP_ID_USER)
    assert group is not None
    return MockUser(groups=[group]).add_to_hass(hass)


@pytest.mark.parametrize("service", [SERVICE_TURN_ON, SERVICE_TURN_OFF, SERVICE_TOGGLE])
@pytest.mark.parametrize("key", ["app", *SETTINGS])
async def test_other_users_are_refused(
    hass: HomeAssistant,
    running_app: FakeSupervisor,
    config_entry: MockConfigEntry,
    key: str,
    service: str,
) -> None:
    """Only administrators see the app's page, only they change these switches.

    Core lets the user control the entity; the switch refuses before any call.
    """
    await setup_entry(hass, config_entry)
    user = await normal_user(hass)
    before = state(hass, key)

    with pytest.raises(Unauthorized) as raised:
        await switch(hass, key, service, Context(user_id=user.id))

    assert raised.value.user_id == user.id
    assert raised.value.entity_id == entity_id(hass, key)
    assert changes(running_app) == []
    assert state(hass, key) == before


async def test_administrators_are_served(
    hass: HomeAssistant,
    running_app: FakeSupervisor,
    config_entry: MockConfigEntry,
    hass_admin_user: MockUser,
) -> None:
    """An administrator's call is carried out."""
    await setup_entry(hass, config_entry)

    await switch(hass, "watchdog", SERVICE_TURN_ON, Context(user_id=hass_admin_user.id))
    await switch(hass, "app", SERVICE_TURN_OFF, Context(user_id=hass_admin_user.id))

    assert state(hass, "watchdog") == STATE_ON
    assert state(hass, "app") == STATE_OFF


async def test_calls_without_a_user_are_served(
    hass: HomeAssistant, running_app: FakeSupervisor, config_entry: MockConfigEntry
) -> None:
    """An automation's call (a context without a user) is carried out."""
    await setup_entry(hass, config_entry)

    await switch(hass, "auto_update", SERVICE_TURN_ON, Context())

    assert state(hass, "auto_update") == STATE_ON
