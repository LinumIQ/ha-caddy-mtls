"""Fixtures: a faked Supervisor, the app's config entry, fast polling."""

from collections.abc import Callable, Generator
import importlib
from typing import Any

import pytest

from homeassistant.components.hassio.handler import KEY_SUPERVISOR_CLIENT
from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from .const import (
    ANNOUNCEMENT,
    COMPONENT,
    DOMAIN,
    ENTRY_DATA,
    FORM_OPTIONS,
    INSTALL_OPTIONS,
    PRODUCT,
    STATUS,
    STATUS_URL,
)
from .supervisor import FakeSupervisor


@pytest.fixture(autouse=True)
def no_deprecated_calls(caplog: pytest.LogCaptureFixture) -> Generator[None]:
    """Fail a test in which Core reports a deprecated call of the integration."""
    yield
    reports = [
        record.getMessage()
        for record in caplog.records
        if record.name == "homeassistant.helpers.frame"
    ]
    assert reports == []


@pytest.fixture(autouse=True)
def fast_discovery(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ask the Supervisor again without pausing while the flow waits."""
    const = importlib.import_module(f"{COMPONENT}.companion.const")
    monkeypatch.setattr(const, "POLL_INTERVAL", 0)


@pytest.fixture
def supervisor(hass: HomeAssistant) -> FakeSupervisor:
    """Give the installation a Supervisor whose store can add the app's repository."""
    fake = FakeSupervisor()
    fake.offer(PRODUCT.repository_url, PRODUCT.app_id)
    fake.install_options = dict(INSTALL_OPTIONS)
    fake.announcements[PRODUCT.app_id] = dict(ANNOUNCEMENT)
    hass.data[KEY_SUPERVISOR_CLIENT] = fake  # type: ignore[assignment]
    hass.config.components.add("hassio")
    return fake


@pytest.fixture
def running_app(supervisor: FakeSupervisor) -> FakeSupervisor:
    """Have the app installed, configured and started."""
    supervisor.repositories.add(PRODUCT.repository_url)
    supervisor.install(PRODUCT.app_id, started=True, **FORM_OPTIONS)
    return supervisor


@pytest.fixture
def config_entry(hass: HomeAssistant) -> MockConfigEntry:
    """Return the entry the setup creates for the app."""
    entry = MockConfigEntry(
        domain=DOMAIN, title=PRODUCT.name, unique_id=DOMAIN, data=dict(ENTRY_DATA)
    )
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
def status(aioclient_mock: AiohttpClientMocker) -> Callable[..., None]:
    """Return a function that sets what the app's status endpoint answers."""

    def answer(payload: Any = STATUS, **kwargs: Any) -> None:
        aioclient_mock.clear_requests()
        if "status" in kwargs or "exc" in kwargs or "content" in kwargs:
            aioclient_mock.get(STATUS_URL, **kwargs)
        else:
            aioclient_mock.get(STATUS_URL, json=payload)

    answer()
    return answer
