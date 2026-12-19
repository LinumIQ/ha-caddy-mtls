"""Tests of setting up the entry and of polling the app."""

import asyncio
from collections.abc import Callable
from datetime import timedelta
import importlib
import logging
from typing import Any
from unittest import mock

from aiohasupervisor import SupervisorError
import aiohttp
from aiohttp.streams import StreamReader
from freezegun.api import FrozenDateTimeFactory
import pytest
from yarl import URL

from homeassistant.config_entries import HANDLERS, ConfigEntryState
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.data_entry_flow import UnknownHandler
from homeassistant.helpers import (
    area_registry as ar,
    device_registry as dr,
    entity_registry as er,
)
from homeassistant.helpers.json import json_dumps
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)

from .const import (
    ANNOUNCEMENT,
    COMPONENT,
    DOMAIN,
    ENTRY_DATA,
    FORM_OPTIONS,
    NEW_TOKEN,
    PRODUCT,
    STATUS,
    STATUS_URL,
    TOKEN,
)
from .supervisor import FakeSupervisor

LOGGER = f"{COMPONENT}.companion"
CONST = importlib.import_module(f"{COMPONENT}.companion.const")
PAUSE = CONST.PAUSE_AFTER_REFUSAL
companion_diagnostics = importlib.import_module(
    f"{COMPONENT}.companion.diagnostics"
).companion_diagnostics


async def setup_entry(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Set up the entry and wait until its platforms are there."""
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def poll(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Let the coordinator poll once, as its timer would."""
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()


def entity_state(hass: HomeAssistant, platform: str, key: str) -> str:
    """Return the state of the entity with the given key."""
    entity_id = er.async_get(hass).async_get_entity_id(
        platform, DOMAIN, f"{DOMAIN}_{key}"
    )
    assert entity_id is not None
    state = hass.states.get(entity_id)
    assert state is not None
    return state.state


def warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    """Return the warnings the integration logged."""
    return [
        record.getMessage()
        for record in caplog.records
        if record.name == LOGGER and record.levelno == logging.WARNING
    ]


def status_entities_available(hass: HomeAssistant) -> bool:
    """Return whether the Problem entity, which needs a status, is available."""
    return entity_state(hass, "binary_sensor", "problem") != STATE_UNAVAILABLE


@pytest.mark.usefixtures("running_app", "status")
async def test_setup_creates_the_app_device(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    device_registry: dr.DeviceRegistry,
) -> None:
    """One service device per entry, with the app's version and panel link."""
    await setup_entry(hass, config_entry)

    assert config_entry.state is ConfigEntryState.LOADED
    device = device_registry.async_get_device_by_identifier(
        (DOMAIN, config_entry.entry_id), config_entry.entry_id
    )
    assert device is not None
    assert device.name == PRODUCT.name
    assert device.manufacturer == "LinumIQ"
    assert device.sw_version == "3.0.0"
    assert device.entry_type is dr.DeviceEntryType.SERVICE
    assert device.configuration_url == f"homeassistant://app/{PRODUCT.app_id}"
    assert entity_state(hass, "binary_sensor", "running") == STATE_ON
    assert status_entities_available(hass)


@pytest.mark.usefixtures("running_app", "status")
async def test_request_to_the_app(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """The status request goes to the announced address with the token."""
    await setup_entry(hass, config_entry)

    method, url, _, headers = aioclient_mock.mock_calls[-1]
    assert method == "GET"
    assert url == URL(STATUS_URL)
    assert headers == {"Authorization": f"Bearer {TOKEN}"}


async def test_setup_without_supervisor(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    """An entry moved to an installation without a Supervisor does not load."""
    await setup_entry(hass, config_entry)

    assert config_entry.state is ConfigEntryState.SETUP_ERROR
    assert config_entry.reason is not None


@pytest.mark.usefixtures("status")
async def test_entry_of_a_copy_uses_its_id(
    hass: HomeAssistant,
    supervisor: FakeSupervisor,
    device_registry: dr.DeviceRegistry,
) -> None:
    """An entry for a copy of the app under another ID manages that copy."""
    slug = f"local_{PRODUCT.app_slug}"
    supervisor.install(slug, started=True, **FORM_OPTIONS)
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=DOMAIN, data={**ENTRY_DATA, "slug": slug}
    )
    entry.add_to_hass(hass)

    await setup_entry(hass, entry)

    device = device_registry.async_get_device_by_identifier(
        (DOMAIN, entry.entry_id), entry.entry_id
    )
    assert device is not None
    assert device.configuration_url == f"homeassistant://app/{slug}"
    assert entity_state(hass, "binary_sensor", "running") == STATE_ON
    assert {call[1] for call in supervisor.calls if len(call) > 1} == {slug}
    assert companion_diagnostics(entry)["app"]["slug"] == slug


def add_switches_of_earlier_versions(
    hass: HomeAssistant, entity_registry: er.EntityRegistry, entry: MockConfigEntry
) -> set[str]:
    """Register the five switches of Caddy mTLS Proxy 3.2.0 / LinumIQ Tunnel 3.1.0.

    One is disabled by the user, one renamed (another entity ID, a name, an
    area). Returns their entity IDs.
    """
    keys = ("app", "start_on_boot", "watchdog", "auto_update", "show_in_sidebar")
    entity_ids = {
        key: entity_registry.async_get_or_create(
            "switch",
            DOMAIN,
            f"{DOMAIN}_{key}",
            config_entry=entry,
            disabled_by=er.RegistryEntryDisabler.USER if key == "watchdog" else None,
        ).entity_id
        for key in keys
    }
    area = ar.async_get(hass).async_create("Garden shed")
    entity_ids["app"] = entity_registry.async_update_entity(
        entity_ids["app"],
        new_entity_id="switch.garden_shed_proxy",
        name="Garden shed proxy",
        area_id=area.id,
    ).entity_id
    return set(entity_ids.values())


def record_removals(hass: HomeAssistant) -> list[str]:
    """Return a list that collects the entity IDs removed from the registry."""
    removed: list[str] = []

    @callback
    def collect(event: Event[er.EventEntityRegistryUpdatedData]) -> None:
        if event.data["action"] == "remove":
            removed.append(event.data["entity_id"])

    hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, collect)
    return removed


@pytest.mark.usefixtures("running_app", "status")
async def test_setup_removes_switches_of_earlier_versions(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    entity_registry: er.EntityRegistry,
) -> None:
    """Exactly the entry's switch entities go, disabled and renamed ones included.

    Caddy mTLS Proxy 3.2.0 and LinumIQ Tunnel 3.1.0 had five switches; the
    integration has no switch platform, so each one is a leftover. The
    entry's sensors and other entries' entities stay.
    """
    switches = add_switches_of_earlier_versions(hass, entity_registry, config_entry)
    running = entity_registry.async_get_or_create(
        "binary_sensor", DOMAIN, f"{DOMAIN}_running", config_entry=config_entry
    )
    other_entry = MockConfigEntry(domain="other_integration")
    other_entry.add_to_hass(hass)
    other = entity_registry.async_get_or_create(
        "switch", "other_integration", "other_switch", config_entry=other_entry
    )
    removed = record_removals(hass)

    await setup_entry(hass, config_entry)

    assert config_entry.state is ConfigEntryState.LOADED
    assert sorted(removed) == sorted(switches)
    entries = er.async_entries_for_config_entry(entity_registry, config_entry.entry_id)
    assert {entry.domain for entry in entries} == {"binary_sensor", "sensor"}
    assert entity_registry.async_get(running.entity_id) is not None
    assert entity_state(hass, "binary_sensor", "running") == STATE_ON
    assert entity_registry.async_get(other.entity_id) == other


@pytest.mark.usefixtures("status")
async def test_setup_retry_removes_switches_of_earlier_versions(
    hass: HomeAssistant,
    running_app: FakeSupervisor,
    config_entry: MockConfigEntry,
    entity_registry: er.EntityRegistry,
) -> None:
    """The switches go also when the Supervisor does not answer at the setup.

    Removing them needs no Supervisor; the entry then waits for its retry.
    """
    switches = add_switches_of_earlier_versions(hass, entity_registry, config_entry)
    removed = record_removals(hass)
    running_app.failures["addons.addon_info"] = SupervisorError("Supervisor restarts")

    await setup_entry(hass, config_entry)

    assert config_entry.state is ConfigEntryState.SETUP_RETRY
    assert sorted(removed) == sorted(switches)
    assert (
        er.async_entries_for_config_entry(entity_registry, config_entry.entry_id) == []
    )


@pytest.mark.usefixtures("running_app", "status")
async def test_entry_has_no_options(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    """The entry offers no Configure: the app's own page has its settings."""
    await setup_entry(hass, config_entry)

    with pytest.raises(UnknownHandler):
        await hass.config_entries.options.async_init(config_entry.entry_id)
    # The flow handler is loaded now, so the answer is the integration's own
    assert DOMAIN in HANDLERS
    assert config_entry.supports_options is False


@pytest.mark.usefixtures("status")
async def test_setup_retries_when_the_supervisor_fails(
    hass: HomeAssistant, running_app: FakeSupervisor, config_entry: MockConfigEntry
) -> None:
    """A Supervisor that does not answer is retried later."""
    running_app.failures["addons.addon_info"] = SupervisorError("Supervisor restarts")

    await setup_entry(hass, config_entry)

    assert config_entry.state is ConfigEntryState.SETUP_RETRY


@pytest.mark.usefixtures("status")
async def test_stopped_app(
    hass: HomeAssistant, running_app: FakeSupervisor, config_entry: MockConfigEntry
) -> None:
    """A stopped app is a normal state: Running off, the rest unavailable."""
    running_app.stop(PRODUCT.app_id)

    await setup_entry(hass, config_entry)

    assert config_entry.state is ConfigEntryState.LOADED
    assert entity_state(hass, "binary_sensor", "running") == STATE_OFF
    assert not status_entities_available(hass)

    running_app.start(PRODUCT.app_id)
    await poll(hass, config_entry)

    assert entity_state(hass, "binary_sensor", "running") == STATE_ON
    assert status_entities_available(hass)


@pytest.mark.usefixtures("status")
async def test_supervisor_fails_while_running(
    hass: HomeAssistant, running_app: FakeSupervisor, config_entry: MockConfigEntry
) -> None:
    """Without an answer from the Supervisor every entity is unavailable."""
    await setup_entry(hass, config_entry)
    running_app.failures["addons.addon_info"] = SupervisorError("Supervisor restarts")

    await poll(hass, config_entry)

    assert entity_state(hass, "binary_sensor", "running") == STATE_UNAVAILABLE
    assert not status_entities_available(hass)


@pytest.mark.usefixtures("status")
async def test_app_update_changes_the_device_version(
    hass: HomeAssistant,
    running_app: FakeSupervisor,
    config_entry: MockConfigEntry,
    device_registry: dr.DeviceRegistry,
) -> None:
    """The device shows the version the app has now."""
    await setup_entry(hass, config_entry)
    running_app.apps[PRODUCT.app_id].version = "3.1.0"

    await poll(hass, config_entry)

    device = device_registry.async_get_device_by_identifier(
        (DOMAIN, config_entry.entry_id), config_entry.entry_id
    )
    assert device is not None
    assert device.sw_version == "3.1.0"


def sequence(*answers: dict[str, Any]) -> Callable[..., Any]:
    """Return a side effect that answers the status requests in turn."""
    responses = [
        AiohttpClientMockResponse("get", URL(STATUS_URL), **answer)
        for answer in answers
    ]

    async def answer(method: str, url: URL, data: Any) -> AiohttpClientMockResponse:
        return responses.pop(0) if len(responses) > 1 else responses[0]

    return answer


async def test_refused_token_is_renewed_from_the_announcement(
    hass: HomeAssistant,
    running_app: FakeSupervisor,
    config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """After a 401 the entry takes the token the app announced since."""
    running_app.messages[PRODUCT.app_id] = {**ANNOUNCEMENT, "token": NEW_TOKEN}
    aioclient_mock.get(
        STATUS_URL, side_effect=sequence({"status": 401}, {"json": STATUS})
    )

    await setup_entry(hass, config_entry)

    assert config_entry.data["token"] == NEW_TOKEN
    assert [call[3] for call in aioclient_mock.mock_calls] == [
        {"Authorization": f"Bearer {TOKEN}"},
        {"Authorization": f"Bearer {NEW_TOKEN}"},
    ]
    assert status_entities_available(hass)
    assert warnings(caplog) == []
    assert TOKEN not in caplog.text
    assert NEW_TOKEN not in caplog.text


async def test_refused_token_pauses_the_requests(
    hass: HomeAssistant,
    running_app: FakeSupervisor,
    config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    caplog: pytest.LogCaptureFixture,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The same token in the announcement: one warning, then a pause.

    The app logs every refused request, so it is not asked every 30 seconds
    with a token it refuses.
    """
    aioclient_mock.get(
        STATUS_URL, side_effect=sequence({"status": 401}, {"json": STATUS})
    )

    await setup_entry(hass, config_entry)
    await poll(hass, config_entry)
    await poll(hass, config_entry)

    assert aioclient_mock.call_count == 1
    assert not status_entities_available(hass)
    assert entity_state(hass, "binary_sensor", "running") == STATE_ON
    assert len(warnings(caplog)) == 1
    assert config_entry.data["token"] == TOKEN

    freezer.tick(PAUSE + timedelta(seconds=1))
    await poll(hass, config_entry)

    assert aioclient_mock.call_count == 2
    assert status_entities_available(hass)
    assert TOKEN not in caplog.text


async def test_new_announcement_ends_the_pause(
    hass: HomeAssistant,
    running_app: FakeSupervisor,
    config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """A token the app announces during the pause is tried at the next poll."""
    aioclient_mock.get(
        STATUS_URL, side_effect=sequence({"status": 401}, {"json": STATUS})
    )
    await setup_entry(hass, config_entry)

    running_app.messages[PRODUCT.app_id] = {**ANNOUNCEMENT, "token": NEW_TOKEN}
    await poll(hass, config_entry)

    assert [call[3] for call in aioclient_mock.mock_calls] == [
        {"Authorization": f"Bearer {TOKEN}"},
        {"Authorization": f"Bearer {NEW_TOKEN}"},
    ]
    assert config_entry.data["token"] == NEW_TOKEN
    assert status_entities_available(hass)


@pytest.mark.parametrize("http_status", [403, 404, 405, 500])
async def test_refused_request_pauses_the_requests(
    hass: HomeAssistant,
    running_app: FakeSupervisor,
    config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    caplog: pytest.LogCaptureFixture,
    http_status: int,
) -> None:
    """An error the app logs: the token stays, one warning, then a pause."""
    aioclient_mock.get(
        STATUS_URL, side_effect=sequence({"status": http_status}, {"json": STATUS})
    )

    await setup_entry(hass, config_entry)
    await poll(hass, config_entry)

    assert aioclient_mock.call_count == 1
    assert [f"HTTP {http_status}" in text for text in warnings(caplog)] == [True]
    assert config_entry.data["token"] == TOKEN

    # The app's next start ends the pause
    running_app.stop(PRODUCT.app_id)
    await poll(hass, config_entry)
    running_app.start(PRODUCT.app_id)
    await poll(hass, config_entry)

    assert aioclient_mock.call_count == 2
    assert status_entities_available(hass)


@pytest.mark.parametrize(
    "answer",
    [
        {"content": b"<html>not json</html>"},
        {"json": ["not", "an", "object"]},
        {"json": {**STATUS, "api": 2}},
        {"json": {**STATUS, "app": "some_other_app"}},
    ],
)
async def test_unusable_answer(
    hass: HomeAssistant,
    running_app: FakeSupervisor,
    config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    caplog: pytest.LogCaptureFixture,
    answer: dict[str, Any],
) -> None:
    """An answer outside the contract: unavailable, one warning, no pause."""
    aioclient_mock.get(STATUS_URL, **answer)

    await setup_entry(hass, config_entry)
    await poll(hass, config_entry)

    assert config_entry.state is ConfigEntryState.LOADED
    assert entity_state(hass, "binary_sensor", "running") == STATE_ON
    assert not status_entities_available(hass)
    assert len(warnings(caplog)) == 1
    assert aioclient_mock.call_count == 2


@pytest.mark.parametrize(
    "answer",
    [
        # A status of the contract that is too large, without Content-Length
        {"content": json_dumps({**STATUS, "pad": "x" * 70000}).encode()},
        # One that announces its size: refused before its body is read
        {"json": STATUS, "headers": {"Content-Length": str(64 * 1024 + 1)}},
    ],
)
async def test_answer_too_large(
    hass: HomeAssistant,
    running_app: FakeSupervisor,
    config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    caplog: pytest.LogCaptureFixture,
    answer: dict[str, Any],
) -> None:
    """An answer above 64 KiB is not used."""
    assert CONST.STATUS_MAX_BYTES == 64 * 1024
    aioclient_mock.get(STATUS_URL, **answer)

    await setup_entry(hass, config_entry)

    assert not status_entities_available(hass)
    assert ["too large" in text for text in warnings(caplog)] == [True]


class PiecewiseResponse(AiohttpClientMockResponse):
    """An answer whose body arrives in pieces, as over the network."""

    def __init__(self, pieces: list[bytes]) -> None:
        """Keep the pieces."""
        super().__init__("get", URL(STATUS_URL))
        self.pieces = pieces

    @property
    def content(self) -> StreamReader:
        """Return a stream that gets one piece per turn of the event loop."""
        stream = StreamReader(mock.Mock(_reading_paused=False), limit=2**16)
        loop = asyncio.get_running_loop()
        pieces = list(self.pieces)

        def feed() -> None:
            if pieces:
                stream.feed_data(pieces.pop(0))
                loop.call_soon(feed)
            else:
                stream.feed_eof()

        feed()
        return stream


@pytest.mark.usefixtures("running_app")
async def test_answer_in_pieces(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """A body that arrives in several pieces is read to its end."""
    body = json_dumps({**STATUS, "problem": True, "messages": ["m" * 200] * 5}).encode()
    third = len(body) // 3
    pieces = [body[:third], body[third : 2 * third], body[2 * third :]]

    async def answer(method: str, url: URL, data: Any) -> PiecewiseResponse:
        return PiecewiseResponse(pieces)

    aioclient_mock.get(STATUS_URL, side_effect=answer)

    await setup_entry(hass, config_entry)

    assert status_entities_available(hass)
    assert entity_state(hass, "binary_sensor", "problem") == STATE_ON


async def test_redirect_is_not_followed(
    hass: HomeAssistant,
    running_app: FakeSupervisor,
    config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The token goes to the announced address only; a redirect is a refusal."""
    asked: list[Any] = []
    match_request = aioclient_mock.match_request

    async def record(method: str, url: Any, **kwargs: Any) -> Any:
        asked.append(kwargs.get("allow_redirects"))
        return await match_request(method, url, **kwargs)

    # The mocker does not follow redirects itself: what the session is asked
    # to do is what counts
    monkeypatch.setattr(aioclient_mock, "match_request", record)
    aioclient_mock.get(
        STATUS_URL, status=302, headers={"Location": "http://www.example.com/"}
    )

    await setup_entry(hass, config_entry)
    await poll(hass, config_entry)

    assert asked == [False]
    assert ["HTTP 302" in text for text in warnings(caplog)] == [True]
    assert not status_entities_available(hass)


@pytest.mark.parametrize(
    ("answer", "logged"),
    [
        (
            {"exc": aiohttp.ClientConnectionError("Connection refused")},
            "ClientConnectionError",
        ),
        ({"exc": TimeoutError()}, "TimeoutError"),
        # The app could not create its token file; the app itself works
        ({"status": 503}, "(HTTP 503)"),
    ],
)
async def test_app_does_not_answer(
    hass: HomeAssistant,
    running_app: FakeSupervisor,
    config_entry: MockConfigEntry,
    status: Callable[..., None],
    aioclient_mock: AiohttpClientMocker,
    caplog: pytest.LogCaptureFixture,
    answer: dict[str, Any],
    logged: str,
) -> None:
    """An app that is starting or busy is not a warning, and asked again."""
    status(**answer)

    await setup_entry(hass, config_entry)
    await poll(hass, config_entry)

    assert not status_entities_available(hass)
    assert warnings(caplog) == []
    assert caplog.text.count("does not answer") == 1
    assert logged in caplog.text
    assert aioclient_mock.call_count == 2

    status()
    await poll(hass, config_entry)

    assert status_entities_available(hass)
    assert "answers again" in caplog.text


@pytest.mark.usefixtures("status")
async def test_unload_leaves_the_app_running(
    hass: HomeAssistant, running_app: FakeSupervisor, config_entry: MockConfigEntry
) -> None:
    """Removing the integration does not touch the app."""
    await setup_entry(hass, config_entry)

    assert await hass.config_entries.async_unload(config_entry.entry_id)

    assert config_entry.state is ConfigEntryState.NOT_LOADED
    assert running_app.apps[PRODUCT.app_id].started
    assert not any(
        name.startswith("addons.") and name != "addons.addon_info"
        for name in running_app.names()
    )


@pytest.mark.usefixtures("running_app")
async def test_broken_answer_is_not_quoted(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The parser errors of aiohttp repeat bytes of the answer: only the type is logged."""
    body = json_dumps({**STATUS, "marker": "body-bytes-0123456789"})
    error = aiohttp.ClientResponseError(
        mock.Mock(real_url=URL(STATUS_URL)),
        (),
        status=400,
        message=f"Data after `Connection: close`:\n\n    b'{body}'\n    ^",
    )
    aioclient_mock.get(STATUS_URL, exc=error)

    await setup_entry(hass, config_entry)

    assert "does not answer: ClientResponseError" in caplog.text
    assert "body-bytes-0123456789" not in caplog.text
    assert '"api":1' not in caplog.text
