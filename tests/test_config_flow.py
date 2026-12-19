"""Tests of the config flow: install, configure and start the app, add the entry."""

import asyncio
from collections.abc import Callable
import importlib
import logging
from typing import Any

from aiohasupervisor import (
    AppAlreadyInstalledError,
    SupervisorError,
    SupervisorTimeoutError,
)
import pytest

from homeassistant.config_entries import SOURCE_HASSIO, SOURCE_IGNORE, SOURCE_USER
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.data_entry_flow import (
    EVENT_DATA_ENTRY_FLOW_PROGRESSED,
    FlowResultType,
)
from homeassistant.helpers.service_info.hassio import HassioServiceInfo
from pytest_homeassistant.common import MockConfigEntry

from .const import (
    ANNOUNCEMENT,
    COMPONENT,
    DOMAIN,
    ENTRY_DATA,
    FORM_OPTIONS,
    INSTALL_OPTIONS,
    MOVING_URL,
    PRODUCT,
    TOKEN,
)
from .supervisor import TIMEOUT, App, FakeSupervisor, StoreInfo

pytestmark = pytest.mark.usefixtures("status")

CONST = f"{COMPONENT}.companion.const"
repository_id = importlib.import_module(f"{COMPONENT}.companion.product").repository_id
# Copies of the app under another ID: the product's repository added with
# ".git", and the app copied into the local apps folder
GIT_COPY = f"{repository_id(PRODUCT.repository_url + '.git')}_{PRODUCT.app_slug}"
LOCAL_COPY = f"local_{PRODUCT.app_slug}"

# The old app: its repository, its last version, and its ID when the old
# repository was added under another spelling of its address
OLD_REPOSITORY = "https://github.com/LinumIQ/ha-apps"
OLD_VERSION = "2.3.0"
OLD_SLUG = PRODUCT.old_app_slug
OLD_GIT = f"{repository_id(OLD_REPOSITORY + '.git')}_{OLD_SLUG}"
OLD_SLASH = f"{repository_id(OLD_REPOSITORY + '/')}_{OLD_SLUG}"
# Caddy: the old and the new app share their slug, only the version tells
SAME_SLUG = PRODUCT.app_slug == OLD_SLUG

# Calls that change something on the Supervisor
WRITES = {
    "store.add_repository",
    "store.reload",
    "store.install_addon",
    "addons.set_addon_options",
    "addons.start_addon",
}


# The setup that installs the app shows it in the sidebar, before its start
SIDEBAR_WRITE = ("addons.set_addon_options", PRODUCT.app_id, {"ingress_panel": True})
# The options form's write, where the product asks for options
OPTIONS_WRITES = (
    [
        (
            "addons.set_addon_options",
            PRODUCT.app_id,
            {"options": INSTALL_OPTIONS | FORM_OPTIONS},
        )
    ]
    if FORM_OPTIONS
    else []
)


def writes(supervisor: FakeSupervisor) -> list[tuple[Any, ...]]:
    """Return the calls that changed something, in order."""
    return [call for call in supervisor.calls if call[0] in WRITES]


def install_old_app(
    supervisor: FakeSupervisor, slug: str = PRODUCT.old_app_id, **kwargs: Any
) -> None:
    """Put the old app in place, as the old repository installed it."""
    app = supervisor.install(slug, **kwargs)
    app.version = OLD_VERSION
    app.name = PRODUCT.old_app_name


async def start_user_flow(hass: HomeAssistant) -> Any:
    """Start the flow from "Add integration"."""
    return await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )


async def submit(hass: HomeAssistant, result: Any, user_input: Any = None) -> Any:
    """Answer the step the flow shows."""
    return await hass.config_entries.flow.async_configure(result["flow_id"], user_input)


async def finish_progress(hass: HomeAssistant, result: Any, step_id: str) -> Any:
    """Let a progress step's background job finish and return the next step."""
    assert result["type"] is FlowResultType.SHOW_PROGRESS
    assert result["step_id"] == step_id
    assert result["progress_action"] == step_id
    await hass.async_block_till_done()
    return await submit(hass, result)


async def answer_options(hass: HomeAssistant, result: Any) -> Any:
    """Fill in the options form if the product asks for options."""
    if not PRODUCT.start_options:
        return result
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "app_options"
    return await submit(hass, result, FORM_OPTIONS)


def assert_entry_created(
    result: Any, data: dict[str, Any] = ENTRY_DATA, *, in_sidebar: bool = False
) -> None:
    """Check the entry the flow created and the text that closes the dialog.

    The dialog shows create_entry.in_sidebar when this setup installed the
    app and put it in the sidebar, else create_entry.default (no description).
    Both link to the app's web interface and to the tabs Info and
    Configuration of the app's page, all by the entry's app ID.
    """
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == PRODUCT.name
    assert result["data"] == data
    assert result["result"].unique_id == DOMAIN
    assert result["description"] == ("in_sidebar" if in_sidebar else None)
    placeholders = result["description_placeholders"]
    slug = data["slug"]
    assert placeholders["web_ui_path"] == f"/app/{slug}"
    assert placeholders["app_info_path"] == f"/config/app/{slug}/info"
    assert placeholders["app_config_path"] == f"/config/app/{slug}/config"
    assert placeholders["panel_title"] == PRODUCT.panel_title


def assert_aborted(result: Any, reason: str, error: str | None = None) -> None:
    """Check an abort and the Supervisor's message it shows."""
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == reason
    if error is not None:
        assert result["description_placeholders"]["error"] == error


async def test_installs_and_starts_the_app_after_confirmation(
    hass: HomeAssistant, supervisor: FakeSupervisor, caplog: pytest.LogCaptureFixture
) -> None:
    """An installation without the app: confirm, install, start, entry."""
    result = await start_user_flow(hass)

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "confirm_install"
    placeholders = result["description_placeholders"]
    assert placeholders["repository_url"] == PRODUCT.repository_url
    assert placeholders["app_name"] == PRODUCT.name
    assert placeholders["docs_url"] == PRODUCT.docs_url
    assert writes(supervisor) == []

    result = await submit(hass, result, {})
    result = await finish_progress(hass, result, "install_app")
    result = await answer_options(hass, result)
    result = await finish_progress(hass, result, "start_app")
    result = await finish_progress(hass, result, "wait_for_app")

    assert_entry_created(result, in_sidebar=True)
    assert writes(supervisor) == [
        ("store.add_repository", PRODUCT.repository_url),
        ("store.install_addon", PRODUCT.app_id),
        SIDEBAR_WRITE,
        *OPTIONS_WRITES,
        ("addons.start_addon", PRODUCT.app_id),
    ]
    assert supervisor.apps[PRODUCT.app_id].ingress_panel is True
    assert TOKEN not in caplog.text


async def test_sidebar_refused(
    hass: HomeAssistant, supervisor: FakeSupervisor, caplog: pytest.LogCaptureFixture
) -> None:
    """A refused sidebar entry costs only the entry: the setup goes on.

    The closing text is then the one that says how to open the web interface.
    The Supervisor's message is cut before ". Got ", as every message of a
    settings change: no value of it reaches the log or the dialog.
    """
    caplog.set_level(logging.DEBUG)
    value = "invented-option-value-0123456789"
    supervisor.refusals["ingress_panel"] = SupervisorError(
        f"Supervisor restarts. Got {{'note': '{value}'}}"
    )

    results = [await start_user_flow(hass)]
    results.append(await submit(hass, results[-1], {}))
    results.append(await finish_progress(hass, results[-1], "install_app"))
    results.append(await answer_options(hass, results[-1]))
    results.append(await finish_progress(hass, results[-1], "start_app"))
    results.append(await finish_progress(hass, results[-1], "wait_for_app"))

    assert_entry_created(results[-1])
    assert SIDEBAR_WRITE in writes(supervisor)
    assert supervisor.apps[PRODUCT.app_id].ingress_panel is False
    assert supervisor.apps[PRODUCT.app_id].started
    assert "could not be added to the sidebar" in caplog.text
    assert "Supervisor restarts" in caplog.text
    assert value not in caplog.text
    assert value not in str(results)


@pytest.mark.parametrize("installed_before", [False, True])
async def test_closing_text_links_to_the_app_page(
    hass: HomeAssistant, supervisor: FakeSupervisor, installed_before: bool
) -> None:
    """The closing text links to the tabs Info and Configuration of the app's page.

    On both paths of the setup: it installed the app, or the app was installed
    and running before. The frontend's paths are /config/app/<app ID>/<tab>
    (supervisor-app-router.ts).
    """
    if installed_before:
        supervisor.install(PRODUCT.app_id, started=True, **FORM_OPTIONS)
        result = await start_user_flow(hass)
    else:
        result = await submit(hass, await start_user_flow(hass), {})
        result = await finish_progress(hass, result, "install_app")
        result = await answer_options(hass, result)
        result = await finish_progress(hass, result, "start_app")
        result = await finish_progress(hass, result, "wait_for_app")

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["description"] == (None if installed_before else "in_sidebar")
    assert result["data"]["slug"] == PRODUCT.app_id
    placeholders = result["description_placeholders"]
    assert placeholders["app_info_path"] == f"/config/app/{PRODUCT.app_id}/info"
    assert placeholders["app_config_path"] == f"/config/app/{PRODUCT.app_id}/config"


async def test_repository_added_before(
    hass: HomeAssistant, supervisor: FakeSupervisor
) -> None:
    """A repository that is there already is not an error."""
    supervisor.repositories.add(PRODUCT.repository_url)
    supervisor.store_apps.add(PRODUCT.app_id)

    result = await submit(hass, await start_user_flow(hass), {})
    result = await finish_progress(hass, result, "install_app")
    result = await answer_options(hass, result)
    result = await finish_progress(hass, result, "start_app")
    result = await finish_progress(hass, result, "wait_for_app")

    assert_entry_created(result, in_sidebar=True)
    assert ("store.add_repository", PRODUCT.repository_url) in supervisor.calls
    assert "store.reload" not in supervisor.names()


async def test_store_reloaded_once_when_it_does_not_know_the_app(
    hass: HomeAssistant, supervisor: FakeSupervisor
) -> None:
    """A repository added long ago may need a store reload to offer the app."""
    supervisor.repositories.add(PRODUCT.repository_url)
    supervisor.repository_apps.clear()
    supervisor.apps_after_reload.add(PRODUCT.app_id)

    result = await submit(hass, await start_user_flow(hass), {})
    result = await finish_progress(hass, result, "install_app")

    assert supervisor.names().count("store.reload") == 1
    assert ("store.install_addon", PRODUCT.app_id) in supervisor.calls
    assert result["step_id"] == ("app_options" if FORM_OPTIONS else "start_app")


async def test_app_not_in_the_store(
    hass: HomeAssistant, supervisor: FakeSupervisor
) -> None:
    """The repository does not offer the app even after a reload."""
    supervisor.repository_apps.clear()

    result = await submit(hass, await start_user_flow(hass), {})
    result = await finish_progress(hass, result, "install_app")

    assert_aborted(result, "app_not_found")
    assert "store.install_addon" not in supervisor.names()


@pytest.mark.parametrize(
    ("failing_call", "reason"),
    [
        ("store.add_repository", "add_repository_failed"),
        ("store.install_addon", "install_failed"),
    ],
)
async def test_install_fails(
    hass: HomeAssistant,
    supervisor: FakeSupervisor,
    failing_call: str,
    reason: str,
) -> None:
    """A failed step aborts with its reason and the Supervisor's message."""
    supervisor.failures[failing_call] = SupervisorError("No space left on device")

    result = await submit(hass, await start_user_flow(hass), {})
    result = await finish_progress(hass, result, "install_app")

    assert_aborted(result, reason, "No space left on device")
    assert "addons.start_addon" not in supervisor.names()


async def test_repository_error_aborts_at_once(
    hass: HomeAssistant, supervisor: FakeSupervisor
) -> None:
    """Only a timeout makes the flow look for the app in the store."""
    supervisor.failures["store.add_repository"] = SupervisorError("Invalid URL")

    result = await submit(hass, await start_user_flow(hass), {})
    result = await finish_progress(hass, result, "install_app")

    assert_aborted(result, "add_repository_failed", "Invalid URL")
    names = supervisor.names()
    assert names[names.index("store.add_repository") + 1 :] == []


async def test_slow_repository_is_waited_for(
    hass: HomeAssistant, supervisor: FakeSupervisor
) -> None:
    """The Supervisor goes on adding the repository after its client gave up."""
    supervisor.slow_repository = 2

    result = await submit(hass, await start_user_flow(hass), {})
    result = await finish_progress(hass, result, "install_app")

    assert result["step_id"] == ("app_options" if FORM_OPTIONS else "start_app")
    assert ("store.install_addon", PRODUCT.app_id) in supervisor.calls
    assert "store.reload" not in supervisor.names()


async def test_repository_never_arrives(
    hass: HomeAssistant, supervisor: FakeSupervisor, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A timeout after which the store does not get the app is a failure."""
    monkeypatch.setattr(f"{CONST}.REPOSITORY_ROUNDS", 3)
    supervisor.slow_repository = 10

    result = await submit(hass, await start_user_flow(hass), {})
    result = await finish_progress(hass, result, "install_app")

    assert_aborted(result, "add_repository_failed", TIMEOUT)
    # Once in the first step, then in each round
    assert supervisor.calls.count(("store.addon_info", PRODUCT.app_id)) == 1 + 3
    assert "store.install_addon" not in supervisor.names()


async def test_installation_that_ran_already(
    hass: HomeAssistant, supervisor: FakeSupervisor, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An installation from a closed dialog finishes; the second one fails.

    The flow continues with the installed app instead of aborting.
    """

    async def install_twice(slug: str) -> None:
        supervisor.call("store.install_addon", slug)
        supervisor.install(slug)
        raise AppAlreadyInstalledError("App is already installed")

    monkeypatch.setattr(supervisor.store, "install_addon", install_twice)

    result = await submit(hass, await start_user_flow(hass), {})
    result = await finish_progress(hass, result, "install_app")
    result = await answer_options(hass, result)
    result = await finish_progress(hass, result, "start_app")
    result = await finish_progress(hass, result, "wait_for_app")

    # The setup confirmed an installation: the app goes into the sidebar
    assert_entry_created(result, in_sidebar=True)
    assert SIDEBAR_WRITE in writes(supervisor)


async def test_store_reload_fails(
    hass: HomeAssistant, supervisor: FakeSupervisor
) -> None:
    """A failed store reload is a failure to add the repository."""
    supervisor.repository_apps.clear()
    supervisor.failures["store.reload"] = SupervisorError("Can't update the store")

    result = await submit(hass, await start_user_flow(hass), {})
    result = await finish_progress(hass, result, "install_app")

    assert_aborted(result, "add_repository_failed", "Can't update the store")


async def test_closing_the_dialog_cancels_the_background_job(
    hass: HomeAssistant, supervisor: FakeSupervisor
) -> None:
    """Core cancels a progress step's job when the flow goes away."""
    release = asyncio.Event()
    add_repository = supervisor.store.add_repository

    async def slow_add_repository(options: Any) -> None:
        await release.wait()
        await add_repository(options)

    supervisor.store.add_repository = slow_add_repository  # type: ignore[method-assign]
    result = await submit(hass, await start_user_flow(hass), {})
    assert result["step_id"] == "install_app"
    for _ in range(3):
        await asyncio.sleep(0)

    hass.config_entries.flow.async_abort(result["flow_id"])
    await hass.async_block_till_done()

    assert hass.config_entries.flow.async_progress() == []
    # Core's side only: the fake stops at the cancelled call, while the real
    # Supervisor finishes a request it has received (it does not cancel a
    # handler whose client went away); test_dialog_closed_during_the_download
    # models that
    assert writes(supervisor) == []


# Loop rounds that let cancellations and queued requests take effect
LOOP_ROUNDS = 50


class SupervisorInstallJobs:
    """Install requests as the real Supervisor handles them.

    Its request handler awaits the installation job and is not cancelled when
    its client goes away, so an installation it has received finishes even
    when Core cancels its request. A second request for the same app waits
    for the first (JobConcurrency.QUEUE) and is then refused with
    AppAlreadyInstalledError. Every download lasts until `download` is set.
    """

    def __init__(self, hass: HomeAssistant, supervisor: FakeSupervisor) -> None:
        """Take over the fake's install call."""
        self._hass = hass
        self._supervisor = supervisor
        self._queue = asyncio.Lock()
        self.download = asyncio.Event()
        self.answers: list[str] = []
        """How each request ended for Core, in the order they ended."""
        self.jobs: list[str] = []
        """How each job ended in the Supervisor, in the order they ended."""
        supervisor.store.install_addon = self._install_addon  # type: ignore[method-assign]

    async def _install_addon(self, slug: str) -> None:
        self._supervisor.call("store.install_addon", slug)
        job = self._hass.async_create_background_task(
            self._job(slug), f"Supervisor installs {slug}"
        )
        try:
            # Core cancels its own wait, never the job
            await asyncio.shield(job)
        except asyncio.CancelledError:
            self.answers.append("cancelled")
            raise
        except AppAlreadyInstalledError:
            self.answers.append("already installed")
            raise
        self.answers.append("installed")

    async def _job(self, slug: str) -> None:
        async with self._queue:
            if slug in self._supervisor.apps:
                self.jobs.append("already installed")
                raise AppAlreadyInstalledError(f"App {slug} is already installed")
            await self.download.wait()
            self._supervisor.apps[slug] = App(
                slug, dict(self._supervisor.install_options)
            )
            self.jobs.append("installed")


async def settle() -> None:
    """Let the event loop run a bounded number of rounds."""
    for _ in range(LOOP_ROUNDS):
        await asyncio.sleep(0)


async def run_until(condition: Callable[[], bool]) -> None:
    """Let the event loop run until a condition holds, for a bounded number of rounds."""
    for _ in range(LOOP_ROUNDS):
        if condition():
            return
        await asyncio.sleep(0)
    pytest.fail(f"no condition reached within {LOOP_ROUNDS} loop rounds")


def install_requests(supervisor: FakeSupervisor) -> int:
    """Return how many install requests reached the Supervisor."""
    return supervisor.names().count("store.install_addon")


def progressed_flows(hass: HomeAssistant) -> list[str]:
    """Collect the flows Core reports as progressed.

    data_entry_flow_progressed is what makes an open dialog ask for the next
    step; without an open dialog nobody asks.
    """
    flow_ids: list[str] = []

    @callback
    def collect(event: Event) -> None:
        flow_ids.append(event.data["flow_id"])

    hass.bus.async_listen(EVENT_DATA_ENTRY_FLOW_PROGRESSED, collect)
    return flow_ids


def progress_done(hass: HomeAssistant, flow_id: str) -> bool:
    """Return whether a flow stands at the end of a progress step.

    No public API shows the type of a flow's current step (async_get gives
    only its step ID, after a progress step the next one), hence the flow
    manager's private index.
    """
    step = hass.config_entries.flow._progress[flow_id].cur_step
    return step is not None and step["type"] is FlowResultType.SHOW_PROGRESS_DONE


async def test_browser_gone_during_the_download(
    hass: HomeAssistant, supervisor: FakeSupervisor
) -> None:
    """A setup whose browser went away during the download stops after it.

    The download finishes, but then nothing asks for the options or starts
    the app, and no service is added. Started again, the setup continues
    with the installed app: it asks for the options (Caddy), starts the app
    and adds the service.
    """
    install = SupervisorInstallJobs(hass, supervisor)
    progressed = progressed_flows(hass)
    first = await submit(hass, await start_user_flow(hass), {})
    assert first["step_id"] == "install_app"
    await run_until(lambda: install_requests(supervisor) == 1)

    # From here on nobody calls the first flow: its browser is gone
    install.download.set()
    await hass.async_block_till_done()

    assert install.jobs == ["installed"]
    assert install.answers == ["installed"]
    # Core reports the step as done, which only an open dialog acts on
    assert progressed == [first["flow_id"]]
    assert progress_done(hass, first["flow_id"])
    assert hass.config_entries.flow.async_get(first["flow_id"])["step_id"] == (
        "app_options" if FORM_OPTIONS else "start_app"
    )
    assert writes(supervisor) == [
        ("store.add_repository", PRODUCT.repository_url),
        ("store.install_addon", PRODUCT.app_id),
        SIDEBAR_WRITE,
    ]
    assert not supervisor.apps[PRODUCT.app_id].started
    assert hass.config_entries.async_entries(DOMAIN) == []

    result = await answer_options(hass, await start_user_flow(hass))
    assert len(hass.config_entries.flow.async_progress()) == 2
    result = await finish_progress(hass, result, "start_app")
    result = await finish_progress(hass, result, "wait_for_app")

    # The second setup found the app installed: the text for an app that was
    # there before, although the first setup put it in the sidebar
    assert_entry_created(result)
    assert writes(supervisor) == [
        ("store.add_repository", PRODUCT.repository_url),
        ("store.install_addon", PRODUCT.app_id),
        SIDEBAR_WRITE,
        *OPTIONS_WRITES,
        ("addons.start_addon", PRODUCT.app_id),
    ]
    assert supervisor.apps[PRODUCT.app_id].started
    # Core removed the first flow along with the entry
    assert hass.config_entries.flow.async_progress() == []


async def test_browser_gone_during_the_start(
    hass: HomeAssistant, supervisor: FakeSupervisor
) -> None:
    """A setup whose browser went away during the start adds no service.

    The start finishes and the app runs, but nothing waits for its
    announcement. Started again, the setup adds the running app at once.
    """
    supervisor.install(PRODUCT.app_id, **FORM_OPTIONS)
    first = await start_user_flow(hass)
    assert first["step_id"] == "start_app"

    # From here on nobody calls the first flow: its browser is gone
    await hass.async_block_till_done()

    assert supervisor.apps[PRODUCT.app_id].started
    assert progress_done(hass, first["flow_id"])
    assert (
        hass.config_entries.flow.async_get(first["flow_id"])["step_id"]
        == "wait_for_app"
    )
    assert "discovery.list" not in supervisor.names()
    assert hass.config_entries.async_entries(DOMAIN) == []

    result = await start_user_flow(hass)

    assert_entry_created(result)
    assert writes(supervisor) == [("addons.start_addon", PRODUCT.app_id)]
    assert hass.config_entries.flow.async_progress() == []


async def test_second_setup_while_the_download_runs(
    hass: HomeAssistant, supervisor: FakeSupervisor
) -> None:
    """A second setup during the first one's download waits for that download.

    The first setup's browser is gone. The second asks to confirm again, then
    waits for the same installation instead of requesting another, and adds
    the service; the first setup goes away with it.
    """
    install = SupervisorInstallJobs(hass, supervisor)
    first = await submit(hass, await start_user_flow(hass), {})
    await run_until(lambda: install_requests(supervisor) == 1)

    second = await start_user_flow(hass)
    assert second["type"] is FlowResultType.FORM
    assert second["step_id"] == "confirm_install"
    second = await submit(hass, second, {})
    assert second["step_id"] == "install_app"
    await settle()
    assert install_requests(supervisor) == 1

    install.download.set()
    second = await finish_progress(hass, second, "install_app")
    second = await answer_options(hass, second)
    second = await finish_progress(hass, second, "start_app")
    second = await finish_progress(hass, second, "wait_for_app")

    assert_entry_created(second, in_sidebar=True)
    assert install.jobs == ["installed"]
    assert writes(supervisor) == [
        ("store.add_repository", PRODUCT.repository_url),
        ("store.install_addon", PRODUCT.app_id),
        ("store.add_repository", PRODUCT.repository_url),
        # Both setups waited for the one download, both show the app
        SIDEBAR_WRITE,
        SIDEBAR_WRITE,
        *OPTIONS_WRITES,
        ("addons.start_addon", PRODUCT.app_id),
    ]
    assert first["flow_id"] != second["flow_id"]
    assert hass.config_entries.flow.async_progress() == []


async def test_dialog_closed_during_the_download(
    hass: HomeAssistant, supervisor: FakeSupervisor
) -> None:
    """A dialog closed during the download leaves the installation to finish.

    Closing it cancels Core's install request; the Supervisor installs the
    app all the same. A second setup sends its own request, which the
    Supervisor refuses after the first one has finished because the app is
    installed: the setup takes that as installed, asks for the options
    (Caddy), starts the app and adds the service.
    """
    install = SupervisorInstallJobs(hass, supervisor)
    first = await submit(hass, await start_user_flow(hass), {})
    await run_until(lambda: install_requests(supervisor) == 1)

    hass.config_entries.flow.async_abort(first["flow_id"])
    await run_until(lambda: install.answers == ["cancelled"])
    assert hass.config_entries.flow.async_progress() == []
    assert PRODUCT.app_id not in supervisor.apps

    second = await start_user_flow(hass)
    assert second["step_id"] == "confirm_install"
    second = await submit(hass, second, {})
    await run_until(lambda: install_requests(supervisor) == 2)
    # The first download still runs, the second request waits for it
    assert install.jobs == []

    install.download.set()
    second = await finish_progress(hass, second, "install_app")
    second = await answer_options(hass, second)
    second = await finish_progress(hass, second, "start_app")
    second = await finish_progress(hass, second, "wait_for_app")

    assert_entry_created(second, in_sidebar=True)
    assert install.answers == ["cancelled", "already installed"]
    assert install.jobs == ["installed", "already installed"]
    assert writes(supervisor) == [
        ("store.add_repository", PRODUCT.repository_url),
        ("store.install_addon", PRODUCT.app_id),
        ("store.add_repository", PRODUCT.repository_url),
        ("store.install_addon", PRODUCT.app_id),
        SIDEBAR_WRITE,
        *OPTIONS_WRITES,
        ("addons.start_addon", PRODUCT.app_id),
    ]


class DialogLeftWaitingError(AssertionError):
    """The known defect: no other failure counts as the expected one."""


@pytest.mark.xfail(
    strict=True,
    raises=DialogLeftWaitingError,
    reason=(
        "Closing one of two dialogs that wait for the same download cancels the "
        "AddonManager's install task that both flows await, so the other flow's "
        "progress task ends cancelled and Core never tells its dialog to go on; "
        "asyncio.shield around the shared install and start tasks in ha-shared's "
        "flow.py would fix it."
    ),
)
async def test_closing_one_of_two_dialogs_that_wait_for_one_download(
    hass: HomeAssistant, supervisor: FakeSupervisor
) -> None:
    """Closing one of two dialogs that wait for one download keeps the other going.

    Once the download has finished, the dialog still open is told to go on.
    """
    install = SupervisorInstallJobs(hass, supervisor)
    progressed = progressed_flows(hass)
    first = await submit(hass, await start_user_flow(hass), {})
    await run_until(lambda: install_requests(supervisor) == 1)
    second = await submit(hass, await start_user_flow(hass), {})
    assert second["step_id"] == "install_app"
    await settle()
    assert install_requests(supervisor) == 1

    hass.config_entries.flow.async_abort(first["flow_id"])
    # Not hass.async_block_till_done() while the download runs: with the
    # defect fixed the second flow's job waits for it
    await settle()
    install.download.set()
    # The download runs in the Supervisor, not in a task Core waits for
    await run_until(lambda: install.jobs == ["installed"])
    await hass.async_block_till_done()

    assert [flow["flow_id"] for flow in hass.config_entries.flow.async_progress()] == [
        second["flow_id"]
    ]
    if second["flow_id"] not in progressed:
        raise DialogLeftWaitingError(
            "Core fired no data_entry_flow_progressed event for the second flow"
        )
    step_id = hass.config_entries.flow.async_get(second["flow_id"])["step_id"]
    if step_id != ("app_options" if FORM_OPTIONS else "start_app"):
        raise DialogLeftWaitingError(f"the second flow stands at {step_id}")


async def test_stopped_app_is_started_without_installing(
    hass: HomeAssistant, supervisor: FakeSupervisor
) -> None:
    """An installed app that does not run is started, nothing installed."""
    supervisor.install(PRODUCT.app_id, **FORM_OPTIONS)

    result = await start_user_flow(hass)
    result = await finish_progress(hass, result, "start_app")
    result = await finish_progress(hass, result, "wait_for_app")

    assert_entry_created(result)
    assert writes(supervisor) == [("addons.start_addon", PRODUCT.app_id)]


async def test_start_fails(hass: HomeAssistant, supervisor: FakeSupervisor) -> None:
    """A failed start aborts with the Supervisor's message; the app stays."""
    supervisor.install(PRODUCT.app_id, **FORM_OPTIONS)
    supervisor.failures["addons.start_addon"] = SupervisorError("Port 443 is in use")

    result = await finish_progress(hass, await start_user_flow(hass), "start_app")

    assert_aborted(result, "start_failed", "Port 443 is in use")
    assert PRODUCT.app_id in supervisor.apps


async def test_start_refused_shows_no_option_value(
    hass: HomeAssistant, supervisor: FakeSupervisor, caplog: pytest.LogCaptureFixture
) -> None:
    """A start refused for the stored options: no value in the abort or the log.

    The Supervisor's start checks the stored options first and answers a
    refusal with all of them (". Got {...}").
    """
    caplog.set_level(logging.DEBUG)
    value = "header-key-0123456789-abcdefghijklmnopq"
    refusal = f"App {PRODUCT.app_id} has invalid options: Unknown secret 'header_key'"
    supervisor.install(PRODUCT.app_id, **FORM_OPTIONS)
    supervisor.failures["addons.start_addon"] = SupervisorError(
        f"{refusal}. Got {{'header_auth_key': '{value}'}}"
    )

    result = await finish_progress(hass, await start_user_flow(hass), "start_app")

    assert_aborted(result, "start_failed", refusal)
    assert value not in str(result["description_placeholders"])
    assert value not in caplog.text


async def test_slow_start_is_waited_for(
    hass: HomeAssistant, supervisor: FakeSupervisor
) -> None:
    """The client stops waiting after 60 s, the Supervisor goes on starting."""
    supervisor.install(PRODUCT.app_id, **FORM_OPTIONS)
    supervisor.slow_start = 3

    result = await finish_progress(hass, await start_user_flow(hass), "start_app")
    result = await finish_progress(hass, result, "wait_for_app")

    assert_entry_created(result)
    assert supervisor.names().count("addons.start_addon") == 1


async def test_start_that_never_ends(
    hass: HomeAssistant, supervisor: FakeSupervisor, monkeypatch: pytest.MonkeyPatch
) -> None:
    """After the Supervisor's own limit a stopped app is a failed start."""
    monkeypatch.setattr(f"{CONST}.START_LIMIT", 0)
    supervisor.install(PRODUCT.app_id, **FORM_OPTIONS)
    supervisor.slow_start = 0

    result = await finish_progress(hass, await start_user_flow(hass), "start_app")

    assert_aborted(result, "start_failed")
    assert "state: stopped" in result["description_placeholders"]["error"]


async def test_start_still_starting_after_the_limit(
    hass: HomeAssistant, supervisor: FakeSupervisor, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An app whose health check has not passed by the limit: its own reason."""
    monkeypatch.setattr(f"{CONST}.START_LIMIT", 0)
    supervisor.install(PRODUCT.app_id, **FORM_OPTIONS)
    supervisor.slow_start = 4

    result = await finish_progress(hass, await start_user_flow(hass), "start_app")

    assert_aborted(result, "still_starting")


def start_and_time_out(
    supervisor: FakeSupervisor, monkeypatch: pytest.MonkeyPatch, change: Any
) -> None:
    """Let the start outlast the client's timeout after a change of the app."""

    async def start(slug: str) -> None:
        supervisor.call("addons.start_addon", slug)
        change(slug)
        raise SupervisorTimeoutError(TIMEOUT)

    monkeypatch.setattr(supervisor.addons, "start_addon", start)


async def test_start_ends_in_an_error(
    hass: HomeAssistant, supervisor: FakeSupervisor, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A start the client gave up on fails in the Supervisor: no wait for the limit."""
    monkeypatch.setattr(f"{CONST}.START_LIMIT", 5)
    supervisor.install(PRODUCT.app_id, **FORM_OPTIONS)
    start_and_time_out(
        supervisor,
        monkeypatch,
        lambda slug: setattr(supervisor.apps[slug], "failed", True),
    )

    result = await finish_progress(hass, await start_user_flow(hass), "start_app")

    assert_aborted(result, "start_failed")
    assert "state error" in result["description_placeholders"]["error"]
    names = supervisor.names()
    assert names[names.index("addons.start_addon") :].count("addons.addon_info") == 1


async def test_error_of_an_earlier_start(
    hass: HomeAssistant, supervisor: FakeSupervisor, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The error state of an earlier start does not end the wait."""
    app = supervisor.install(PRODUCT.app_id, **FORM_OPTIONS)
    app.failed = True
    start_and_time_out(supervisor, monkeypatch, lambda slug: None)
    addon_info = supervisor.addons.addon_info
    reads = 0

    async def started_after_two_reads(slug: str) -> Any:
        nonlocal reads
        if supervisor.names().count("addons.start_addon"):
            reads += 1
            if reads == 3:
                supervisor.start(slug)
        return await addon_info(slug)

    monkeypatch.setattr(supervisor.addons, "addon_info", started_after_two_reads)

    result = await finish_progress(hass, await start_user_flow(hass), "start_app")
    result = await finish_progress(hass, result, "wait_for_app")

    assert_entry_created(result)


async def test_app_removed_while_starting(
    hass: HomeAssistant, supervisor: FakeSupervisor, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An app uninstalled during the wait ends it at once."""
    monkeypatch.setattr(f"{CONST}.START_LIMIT", 5)
    supervisor.install(PRODUCT.app_id, **FORM_OPTIONS)
    start_and_time_out(supervisor, monkeypatch, supervisor.apps.pop)

    result = await finish_progress(hass, await start_user_flow(hass), "start_app")

    assert_aborted(result, "start_failed", "the app is no longer installed")


async def test_still_starting_when_the_wait_ends(
    hass: HomeAssistant, supervisor: FakeSupervisor, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The Supervisor answered the start, the health check has not passed."""
    monkeypatch.setattr(f"{CONST}.DISCOVERY_ROUNDS", 3)
    supervisor.install(PRODUCT.app_id, **FORM_OPTIONS)

    async def start_with_health_check(slug: str) -> None:
        supervisor.call("addons.start_addon", slug)
        supervisor.apps[slug].startup_reads = 100

    monkeypatch.setattr(supervisor.addons, "start_addon", start_with_health_check)

    result = await finish_progress(hass, await start_user_flow(hass), "start_app")
    result = await finish_progress(hass, result, "wait_for_app")

    assert_aborted(result, "still_starting")


async def test_waits_while_the_app_is_starting(
    hass: HomeAssistant, supervisor: FakeSupervisor, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The Supervisor answered the start; the app is still in STARTUP."""
    supervisor.install(PRODUCT.app_id, **FORM_OPTIONS)

    async def start_with_health_check(slug: str) -> None:
        supervisor.call("addons.start_addon", slug)
        supervisor.apps[slug].startup_reads = 3

    monkeypatch.setattr(supervisor.addons, "start_addon", start_with_health_check)

    result = await finish_progress(hass, await start_user_flow(hass), "start_app")
    result = await finish_progress(hass, result, "wait_for_app")

    assert_entry_created(result)


async def test_running_app_is_added_at_once(
    hass: HomeAssistant, running_app: FakeSupervisor
) -> None:
    """A running app that announced itself needs no further step."""
    result = await start_user_flow(hass)

    assert_entry_created(result)
    # An app installed before keeps its user's sidebar choice
    assert "addons.set_addon_options" not in running_app.names()
    assert running_app.apps[PRODUCT.app_id].ingress_panel is False


async def test_waits_for_the_announcement(
    hass: HomeAssistant, running_app: FakeSupervisor, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The app announces itself a few seconds after its start."""
    running_app.messages.clear()
    list_messages = running_app.discovery.list
    rounds = 0

    async def late_announcement() -> Any:
        nonlocal rounds
        rounds += 1
        if rounds == 3:
            running_app.messages[PRODUCT.app_id] = dict(ANNOUNCEMENT)
        return await list_messages()

    monkeypatch.setattr(running_app.discovery, "list", late_announcement)

    result = await start_user_flow(hass)
    result = await finish_progress(hass, result, "wait_for_app")

    assert_entry_created(result)
    assert rounds == 3


async def test_no_announcement_within_a_minute(
    hass: HomeAssistant, running_app: FakeSupervisor, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The flow gives up after its rounds."""
    monkeypatch.setattr(f"{COMPONENT}.companion.const.DISCOVERY_ROUNDS", 3)
    running_app.messages.clear()

    result = await finish_progress(hass, await start_user_flow(hass), "wait_for_app")

    assert_aborted(result, "discovery_timeout")
    assert running_app.names().count("discovery.list") == 1 + 3


async def test_app_stops_while_waiting(
    hass: HomeAssistant, supervisor: FakeSupervisor
) -> None:
    """An app that stops after its start ends the wait at once."""
    supervisor.install(PRODUCT.app_id, **FORM_OPTIONS)
    del supervisor.announcements[PRODUCT.app_id]
    start = supervisor.start

    def start_and_crash(slug: str) -> None:
        start(slug)
        supervisor.stop(slug)

    supervisor.start = start_and_crash  # type: ignore[method-assign]

    result = await finish_progress(hass, await start_user_flow(hass), "start_app")
    result = await finish_progress(hass, result, "wait_for_app")

    assert_aborted(result, "app_stopped")


async def test_announcement_with_another_interface_version(
    hass: HomeAssistant, running_app: FakeSupervisor
) -> None:
    """An app that speaks another version of the interface is refused."""
    running_app.messages[PRODUCT.app_id] = {**ANNOUNCEMENT, "api": 2}

    result = await start_user_flow(hass)

    assert_aborted(result, "discovery_invalid")
    assert "version 2" in result["description_placeholders"]["error"]


async def test_supervisor_cannot_tell_about_the_app(
    hass: HomeAssistant, supervisor: FakeSupervisor
) -> None:
    """The first question to the Supervisor fails."""
    supervisor.failures["store.addon_info"] = SupervisorError("Supervisor is busy")

    result = await start_user_flow(hass)

    assert_aborted(result, "app_info_failed", "Supervisor is busy")


@pytest.mark.parametrize("slug", [PRODUCT.old_app_id, OLD_GIT, OLD_SLASH])
@pytest.mark.parametrize("started", [True, False])
async def test_old_app_installed(
    hass: HomeAssistant, supervisor: FakeSupervisor, slug: str, started: bool
) -> None:
    """The predecessor, also from the old repository under another spelling."""
    install_old_app(supervisor, slug, started=started)

    result = await start_user_flow(hass)

    assert_aborted(result, "old_app_installed")
    placeholders = result["description_placeholders"]
    assert placeholders["old_app_name"] == PRODUCT.old_app_name
    assert placeholders["old_app_id"] == slug
    assert placeholders["moving_url"] == MOVING_URL
    assert writes(supervisor) == []
    assert supervisor.names().count("addons.list") == 1


@pytest.mark.parametrize("version", ["dev", "3.1.0-dev2", None])
async def test_old_slug_with_a_development_version(
    hass: HomeAssistant, supervisor: FakeSupervisor, version: str | None
) -> None:
    """A version that cannot be compared: only the slug can tell.

    Where old and new slug are equal (Caddy) the app is ignored; otherwise
    its slug alone makes it the old app.
    """
    supervisor.install(OLD_GIT).version = version  # type: ignore[assignment]

    result = await start_user_flow(hass)

    if SAME_SLUG:
        assert result["step_id"] == "confirm_install"
    else:
        assert_aborted(result, "old_app_installed")


@pytest.mark.parametrize(
    "slug",
    [
        # Another developer's app, a local app of another slug, the bare slug
        f"abcd1234_my_{PRODUCT.app_slug}",
        f"local_nginx_{PRODUCT.app_slug}",
        PRODUCT.app_slug,
        # Not a repository ID
        f"ABCD1234_{PRODUCT.app_slug}",
        f"abc1234_{PRODUCT.app_slug}",
        f"core_{PRODUCT.app_slug}",
        "0123abcd_other_app",
    ],
)
async def test_apps_that_do_not_count(
    hass: HomeAssistant, supervisor: FakeSupervisor, slug: str
) -> None:
    """Only the one shape of an app ID makes an app this product's."""
    supervisor.install(slug, started=True, **FORM_OPTIONS)

    result = await start_user_flow(hass)

    assert result["step_id"] == "confirm_install"


@pytest.mark.parametrize(
    ("version", "step"),
    [
        ("3.0.0", "use_app"),
        ("3.0", "use_app"),
        ("3.12.1", "use_app"),
        # Before the integration API: Caddy's old app, for the tunnel nothing
        ("2.3.0", "old_app_installed" if SAME_SLUG else "confirm_install"),
        # A development build is neither old nor a copy
        ("dev", "confirm_install"),
        ("3.0.0-dev1", "confirm_install"),
        (None, "confirm_install"),
    ],
)
async def test_copy_needs_the_integration_api(
    hass: HomeAssistant, supervisor: FakeSupervisor, version: str | None, step: str
) -> None:
    """A copy counts from the first app version with the integration API."""
    supervisor.install(GIT_COPY, **FORM_OPTIONS).version = version  # type: ignore[assignment]

    result = await start_user_flow(hass)

    assert result.get("step_id", result.get("reason")) == step


async def test_stopped_copy_is_used(
    hass: HomeAssistant, supervisor: FakeSupervisor
) -> None:
    """A copy from the repository added with ".git" is named, then started."""
    supervisor.install(GIT_COPY, **FORM_OPTIONS).name = f"{PRODUCT.name} (Git)"
    supervisor.announcements[GIT_COPY] = dict(ANNOUNCEMENT)
    # Other apps do not count, even running ones
    supervisor.install("core_mosquitto", started=True)

    result = await start_user_flow(hass)

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "use_app"
    placeholders = result["description_placeholders"]
    assert placeholders["found_app_name"] == f"{PRODUCT.name} (Git)"
    assert placeholders["found_app_id"] == GIT_COPY
    assert writes(supervisor) == []
    assert supervisor.names().count("addons.list") == 1

    result = await submit(hass, result, {})
    result = await finish_progress(hass, result, "start_app")
    result = await finish_progress(hass, result, "wait_for_app")

    assert_entry_created(result, {**ENTRY_DATA, "slug": GIT_COPY})
    assert writes(supervisor) == [("addons.start_addon", GIT_COPY)]


async def test_running_copy_is_used(
    hass: HomeAssistant, supervisor: FakeSupervisor
) -> None:
    """A local copy that runs and announced itself is added after the question."""
    supervisor.install(LOCAL_COPY, started=True, **FORM_OPTIONS)
    supervisor.messages[LOCAL_COPY] = dict(ANNOUNCEMENT)

    result = await start_user_flow(hass)
    assert result["step_id"] == "use_app"
    result = await submit(hass, result, {})

    assert_entry_created(result, {**ENTRY_DATA, "slug": LOCAL_COPY})
    assert writes(supervisor) == []


async def test_copy_removed_while_the_form_is_open(
    hass: HomeAssistant, supervisor: FakeSupervisor
) -> None:
    """The flow decides afresh when the named copy is gone."""
    supervisor.install(GIT_COPY, **FORM_OPTIONS)
    result = await start_user_flow(hass)
    assert result["step_id"] == "use_app"

    del supervisor.apps[GIT_COPY]
    result = await submit(hass, result, {})

    assert result["step_id"] == "confirm_install"
    assert supervisor.names().count("addons.list") == 2
    assert writes(supervisor) == []


@pytest.mark.parametrize(
    ("copies", "chosen"),
    [
        # A running copy before a stopped one
        ({GIT_COPY: False, LOCAL_COPY: True}, LOCAL_COPY),
        ({GIT_COPY: True, LOCAL_COPY: False}, GIT_COPY),
        # Both stopped: the first by ID
        ({LOCAL_COPY: False, GIT_COPY: False}, min(GIT_COPY, LOCAL_COPY)),
    ],
)
async def test_one_of_several_copies(
    hass: HomeAssistant,
    supervisor: FakeSupervisor,
    copies: dict[str, bool],
    chosen: str,
) -> None:
    """Of several copies the flow names one."""
    for slug, started in copies.items():
        supervisor.install(slug, started=started, **FORM_OPTIONS)

    result = await start_user_flow(hass)

    assert result["step_id"] == "use_app"
    assert result["description_placeholders"]["found_app_id"] == chosen


async def test_own_id_before_a_copy(
    hass: HomeAssistant, supervisor: FakeSupervisor
) -> None:
    """The app under the product's own ID wins over a running copy."""
    supervisor.install(LOCAL_COPY, started=True, **FORM_OPTIONS)
    supervisor.install(PRODUCT.app_id, **FORM_OPTIONS)

    result = await finish_progress(hass, await start_user_flow(hass), "start_app")
    result = await finish_progress(hass, result, "wait_for_app")

    assert_entry_created(result)
    assert writes(supervisor) == [("addons.start_addon", PRODUCT.app_id)]


async def test_own_id_is_never_a_copy(
    hass: HomeAssistant, supervisor: FakeSupervisor, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The product's own app, listed while its info says "not installed".

    That happens while Core's AddonManager still runs its own installation.
    """
    supervisor.install(PRODUCT.app_id, started=True, **FORM_OPTIONS)
    store_info = supervisor.store.addon_info

    async def not_installed_yet(slug: str) -> StoreInfo:
        info = await store_info(slug)
        return StoreInfo(installed=False) if slug == PRODUCT.app_id else info

    monkeypatch.setattr(supervisor.store, "addon_info", not_installed_yet)

    result = await start_user_flow(hass)

    assert result["step_id"] == "confirm_install"


async def test_old_app_before_a_copy(
    hass: HomeAssistant, supervisor: FakeSupervisor
) -> None:
    """The old app's abort comes before a copy is offered."""
    install_old_app(supervisor)
    supervisor.install(LOCAL_COPY, started=True, **FORM_OPTIONS)

    result = await start_user_flow(hass)

    assert_aborted(result, "old_app_installed")
    assert supervisor.names().count("addons.list") == 1


async def test_list_of_apps_fails(
    hass: HomeAssistant, supervisor: FakeSupervisor
) -> None:
    """The Supervisor cannot list the installed apps."""
    supervisor.failures["addons.list"] = SupervisorError("Supervisor is busy")

    result = await start_user_flow(hass)

    assert_aborted(result, "app_info_failed", "Supervisor is busy")


async def test_no_supervisor(hass: HomeAssistant) -> None:
    """Without a Supervisor there is nothing to install apps with."""
    result = await start_user_flow(hass)

    assert_aborted(result, "not_hassio")


@pytest.mark.usefixtures("running_app", "config_entry")
async def test_one_entry_only(hass: HomeAssistant) -> None:
    """Core refuses a second entry before the flow starts."""
    result = await start_user_flow(hass)

    assert_aborted(result, "single_instance_allowed")


@pytest.mark.usefixtures("running_app")
async def test_user_flow_replaces_an_ignored_discovery(hass: HomeAssistant) -> None:
    """Adding the integration by hand works after its discovery was ignored."""
    MockConfigEntry(domain=DOMAIN, unique_id=DOMAIN, source=SOURCE_IGNORE).add_to_hass(
        hass
    )

    result = await start_user_flow(hass)

    assert_entry_created(result)
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1


def discovery_info(slug: str, config: dict[str, Any] = ANNOUNCEMENT) -> Any:
    """Return the discovery message as Core's hassio integration passes it on."""
    return HassioServiceInfo(
        config={**config, "addon": PRODUCT.name},
        name=PRODUCT.name,
        slug=slug,
        uuid="3f1e3c0b6a3e4b7f9b8a2c1d0e9f8a7b",
    )


async def start_discovery_flow(hass: HomeAssistant, info: Any) -> Any:
    """Start the flow from the app's discovery message."""
    return await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_HASSIO}, data=info
    )


@pytest.mark.parametrize("slug", [PRODUCT.app_id, LOCAL_COPY, GIT_COPY])
async def test_discovery_asks_and_adds(
    hass: HomeAssistant, running_app: FakeSupervisor, slug: str
) -> None:
    """The app's own announcement, also from a local copy, offers the entry."""
    result = await start_discovery_flow(hass, discovery_info(slug))

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "hassio_confirm"
    assert result["description_placeholders"]["app_name"] == PRODUCT.name
    flows = hass.config_entries.flow.async_progress()
    assert flows[0]["context"]["title_placeholders"] == {"name": PRODUCT.name}

    result = await submit(hass, result, {})

    assert_entry_created(result, {**ENTRY_DATA, "slug": slug})
    assert "addons.set_addon_options" not in running_app.names()


@pytest.mark.parametrize(
    "slug",
    [
        "0123abcd_other_app",
        f"abcd1234_my_{PRODUCT.app_slug}",
        f"local_nginx_{PRODUCT.app_slug}",
        PRODUCT.app_slug,
        f"core_{PRODUCT.app_slug}",
        # The old app of another slug (the tunnel's); where the slugs are
        # equal (Caddy) an app that announces itself has the API
        *([] if SAME_SLUG else [PRODUCT.old_app_id]),
    ],
)
async def test_discovery_from_another_app(hass: HomeAssistant, slug: str) -> None:
    """Only the product's app may announce itself to this integration."""
    result = await start_discovery_flow(hass, discovery_info(slug))

    assert_aborted(result, "not_own_app")


@pytest.mark.parametrize(
    ("values", "error"),
    [
        ({"host": "not a host"}, "the host name is not valid"),
        ({"port": "8099"}, "the port is not valid"),
        ({"port": 0}, "the port is not valid"),
        ({"token": "too-short"}, "the token is not valid"),
        ({"token": "a token with blanks 0123456789"}, "the token is not valid"),
        ({"token": "x" * 513}, "the token is not valid"),
    ],
)
async def test_discovery_with_invalid_values(
    hass: HomeAssistant, values: dict[str, Any], error: str
) -> None:
    """An announcement this integration cannot use is refused."""
    info = discovery_info(PRODUCT.app_id, {**ANNOUNCEMENT, **values})

    result = await start_discovery_flow(hass, info)

    assert_aborted(result, "discovery_invalid", error)


async def test_ignored_discovery_stays_ignored(hass: HomeAssistant) -> None:
    """The app's announcement does not bring back a dialog the user ignored.

    Core stops it before the flow starts (config_entries.py, an ignored entry
    of a single-entry integration blocks every source but "user").
    """
    MockConfigEntry(domain=DOMAIN, unique_id=DOMAIN, source=SOURCE_IGNORE).add_to_hass(
        hass
    )

    result = await start_discovery_flow(hass, discovery_info(PRODUCT.app_id))

    assert_aborted(result, "single_instance_allowed")


@pytest.mark.usefixtures("running_app", "config_entry")
async def test_discovery_with_an_entry(hass: HomeAssistant) -> None:
    """Core starts no discovery flow for a single-entry integration with its entry.

    So a new token reaches the entry through the coordinator (test_init.py),
    not through this step.
    """
    result = await start_discovery_flow(hass, discovery_info(PRODUCT.app_id))

    assert_aborted(result, "single_instance_allowed")


@pytest.mark.usefixtures("running_app")
async def test_second_discovery_while_one_waits(hass: HomeAssistant) -> None:
    """A second announcement does not open a second dialog."""
    await start_discovery_flow(hass, discovery_info(PRODUCT.app_id))

    result = await start_discovery_flow(hass, discovery_info(PRODUCT.app_id))

    assert_aborted(result, "already_in_progress")


@pytest.mark.usefixtures("running_app")
async def test_user_flow_ends_a_waiting_discovery(hass: HomeAssistant) -> None:
    """The discovery dialog goes away when the user adds the integration."""
    await start_discovery_flow(hass, discovery_info(PRODUCT.app_id))

    result = await start_user_flow(hass)

    assert_entry_created(result)
    assert hass.config_entries.flow.async_progress() == []
