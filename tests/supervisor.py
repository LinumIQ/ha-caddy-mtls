"""A stand-in for the Supervisor client of Core's hassio integration.

It offers the calls the integration makes itself and the ones Core's
`AddonManager` makes for it, and behaves like the Supervisor where the
integration depends on it: adding a repository twice is an error, the store
knows an app only once its repository is added (or after a reload), an app
that is starting reports STARTUP, the discovery list holds the messages of
started apps only, and a change of an app's settings sets the fields it sends
and keeps the others.
"""

import asyncio
from dataclasses import dataclass, field
import re
from typing import Any

from aiohasupervisor import (
    StoreAppNotFoundError,
    StoreRepositoryAlreadyAddedError,
    SupervisorError,
    SupervisorNotFoundError,
    SupervisorTimeoutError,
)
from aiohasupervisor.models import (
    AddonBoot,
    AddonsConfigValidate,
    AddonsOptions,
    AddonState as SupervisorAppState,
    StoreAddRepository,
)

APP_VERSION = "3.0.0"
# What aiohasupervisor raises when the Supervisor answers too late (client.py)
TIMEOUT = "Timeout connecting to Supervisor"


@dataclass
class App:
    """An installed app."""

    slug: str
    options: dict[str, Any] = field(default_factory=dict)
    version: str = APP_VERSION
    name: str = "An app"
    started: bool = False
    startup_reads: int = 0
    """Reads of its state that still find it starting (STARTUP)."""
    failed: bool = False
    """Its last start failed (ERROR) until it is started again."""
    boot: AddonBoot = AddonBoot.AUTO
    """Start on boot: "auto" after an installation (config.yaml has no boot:)."""
    watchdog: bool = False
    auto_update: bool = False
    ingress_panel: bool | None = False
    """Show in sidebar: false after an installation, None without ingress."""
    schema: list[dict[str, Any]] | None = None
    """The UI schema of its options (`schema` of the app's info)."""
    network: dict[str, int | None] | None = None
    """Its container ports and their host ports (None: not published)."""

    @property
    def state(self) -> SupervisorAppState:
        """Return the state the Supervisor reports."""
        if self.startup_reads:
            return SupervisorAppState.STARTUP
        if self.failed:
            return SupervisorAppState.ERROR
        return (
            SupervisorAppState.STARTED if self.started else SupervisorAppState.STOPPED
        )


@dataclass(frozen=True)
class StoreInfo:
    """What `AddonManager` reads from the store's app info."""

    installed: bool
    available: bool = True

    def to_dict(self) -> dict[str, Any]:
        """Return the info for the manager's debug log."""
        return {"installed": self.installed, "available": self.available}


@dataclass(frozen=True, kw_only=True)
class InstalledInfo:
    """What the integration and `AddonManager` read from an installed app's info."""

    state: SupervisorAppState
    options: dict[str, Any]
    version: str
    boot: AddonBoot
    watchdog: bool
    auto_update: bool
    ingress_panel: bool | None
    schema: list[dict[str, Any]] | None
    network: dict[str, int | None] | None = None
    available: bool = True
    hostname: str | None = None
    update_available: bool = False


@dataclass(frozen=True)
class ListedApp:
    """An entry of the list of installed apps."""

    slug: str
    name: str
    version: str | None
    state: SupervisorAppState


@dataclass(frozen=True)
class Message:
    """A discovery message."""

    addon: str
    config: dict[str, Any]


class FakeSupervisor:
    """The Supervisor as the integration sees it through Core's client."""

    def __init__(self) -> None:
        """Start with an empty store and no apps."""
        self.repositories: set[str] = set()
        self.repository_apps: dict[str, set[str]] = {}
        """Apps a repository offers once it is added."""
        self.store_apps: set[str] = set()
        self.apps_after_reload: set[str] = set()
        """Apps the store offers only after a reload."""
        self.apps: dict[str, App] = {}
        self.install_options: dict[str, Any] = {}
        """Options of a freshly installed app."""
        self.announcements: dict[str, dict[str, Any]] = {}
        """Discovery config an app sends when it starts."""
        self.messages: dict[str, dict[str, Any]] = {}
        self.failures: dict[str, SupervisorError] = {}
        """Calls that fail, by name, with the error the Supervisor gives."""
        self.refusals: dict[str, SupervisorError] = {}
        """Fields of a settings change (keys of the request body: "options",
        "boot", "ingress_panel", ...) the Supervisor refuses, with its error;
        the call is recorded and changes nothing."""
        self.slow_repository: int | None = None
        """Adding a repository outlasts the client's timeout; its apps reach
        the store after this many reads of the store."""
        self.slow_start: int | None = None
        """A start outlasts the client's timeout; the app starts after this
        many reads of its state. A restart is answered while the app still
        starts (the Supervisor's own wait of 120 s ended)."""
        self.restart_seconds = 0.0
        """How long the Supervisor takes to answer a restart."""
        self.start_error = False
        """The app's next restart ends in the state error (answered as done)."""
        self.verdict: str | None = None
        """The message of the options check refusing every set; None: valid."""
        self.pending_repository: str | None = None
        self.calls: list[tuple[Any, ...]] = []
        self.store = _Store(self)
        self.addons = _Addons(self)
        self.discovery = _Discovery(self)

    def offer(self, repository: str, app_id: str) -> None:
        """Let a repository offer an app once it is added."""
        self.repository_apps.setdefault(repository, set()).add(app_id)

    def install(self, slug: str, *, started: bool = False, **options: Any) -> App:
        """Put an installed app in place, as if the user had installed it."""
        self.store_apps.add(slug)
        app = self.apps[slug] = App(slug, {**self.install_options, **options})
        if started:
            self.start(slug)
        return app

    def start(self, slug: str) -> None:
        """Start an app; it announces itself if it has an announcement."""
        self.apps[slug].started = True
        self.apps[slug].failed = False
        if (config := self.announcements.get(slug)) is not None:
            self.messages[slug] = config

    def stop(self, slug: str) -> None:
        """Stop an app."""
        self.apps[slug].started = False

    def add_repository(self, repository: str) -> None:
        """Add a repository and the apps it offers to the store."""
        self.repositories.add(repository)
        self.store_apps |= self.repository_apps.get(repository, set())

    def call(self, name: str, *args: Any) -> None:
        """Record a call and raise the failure set up for it."""
        self.calls.append((name, *args))
        if (error := self.failures.get(name)) is not None:
            raise error

    def names(self) -> list[str]:
        """Return the names of the calls so far."""
        return [call[0] for call in self.calls]


class _Store:
    def __init__(self, supervisor: FakeSupervisor) -> None:
        self._sv = supervisor

    async def add_repository(self, options: StoreAddRepository) -> None:
        sv = self._sv
        sv.call("store.add_repository", options.repository)
        if options.repository in sv.repositories:
            raise StoreRepositoryAlreadyAddedError(
                f"Can't add {options.repository}, already in the store"
            )
        if sv.slow_repository is not None:
            # The Supervisor goes on after its client gave up
            sv.pending_repository = options.repository
            raise SupervisorTimeoutError(TIMEOUT)
        sv.add_repository(options.repository)

    async def reload(self) -> None:
        self._sv.call("store.reload")
        self._sv.store_apps |= self._sv.apps_after_reload

    async def addon_info(self, slug: str) -> StoreInfo:
        sv = self._sv
        sv.call("store.addon_info", slug)
        if (pending := sv.pending_repository) is not None:
            if sv.slow_repository:
                sv.slow_repository -= 1
            else:
                sv.add_repository(pending)
                sv.pending_repository = None
        if slug not in sv.store_apps:
            raise StoreAppNotFoundError(f"App {slug} does not exist in the store")
        return StoreInfo(installed=slug in sv.apps)

    async def install_addon(self, slug: str) -> None:
        sv = self._sv
        sv.call("store.install_addon", slug)
        sv.apps[slug] = App(slug, dict(sv.install_options))


class _Addons:
    def __init__(self, supervisor: FakeSupervisor) -> None:
        self._sv = supervisor

    def _app(self, slug: str) -> App:
        if (app := self._sv.apps.get(slug)) is None:
            raise SupervisorNotFoundError("App does not exist")
        return app

    async def list(self) -> list[ListedApp]:
        self._sv.call("addons.list")
        return [
            ListedApp(
                slug=app.slug, name=app.name, version=app.version, state=app.state
            )
            for app in self._sv.apps.values()
        ]

    async def addon_info(self, slug: str) -> InstalledInfo:
        self._sv.call("addons.addon_info", slug)
        app = self._app(slug)
        state = app.state
        if app.startup_reads:
            app.startup_reads -= 1
            if not app.startup_reads:
                self._sv.start(slug)
        return InstalledInfo(
            state=state,
            options=dict(app.options),
            version=app.version,
            boot=app.boot,
            watchdog=app.watchdog,
            auto_update=app.auto_update,
            ingress_panel=app.ingress_panel,
            schema=app.schema,
            network=None if app.network is None else dict(app.network),
        )

    async def addon_config_validate(
        self, slug: str, config: dict[str, Any]
    ) -> AddonsConfigValidate:
        sv = self._sv
        sv.call("addons.addon_config_validate", slug, dict(config))
        self._app(slug)
        # The bare set of options is checked; nothing is stored
        return AddonsConfigValidate(
            message=sv.verdict or "", valid=sv.verdict is None, pwned=False
        )

    async def set_addon_options(self, slug: str, options: AddonsOptions) -> None:
        sv = self._sv
        # Recorded as the request body: only the fields that are set go out
        body = options.to_dict()
        sv.call("addons.set_addon_options", slug, body)
        app = self._app(slug)
        for key in body:
            if (error := sv.refusals.get(key)) is not None:
                raise error
        if "options" in body:
            app.options = dict(body["options"] or {})
        if "boot" in body:
            app.boot = AddonBoot(body["boot"])
        if "watchdog" in body:
            app.watchdog = body["watchdog"]
        if "auto_update" in body:
            app.auto_update = body["auto_update"]
        if "network" in body:
            # A partial map replaces every stored host port (apps/app.py)
            app.network = dict(body["network"] or {})
        if "ingress_panel" in body and app.ingress_panel is not None:
            # An app without ingress keeps reporting None (apps/app.py)
            app.ingress_panel = body["ingress_panel"]

    async def start_addon(self, slug: str) -> None:
        self._sv.call("addons.start_addon", slug)
        app = self._app(slug)
        if self._sv.slow_start is not None:
            # The Supervisor goes on waiting for the app's health check
            app.startup_reads = self._sv.slow_start
            raise SupervisorTimeoutError(TIMEOUT)
        self._sv.start(slug)

    async def stop_addon(self, slug: str) -> None:
        self._sv.call("addons.stop_addon", slug)
        self._sv.stop(self._app(slug).slug)

    async def restart_addon(self, slug: str) -> None:
        # Stop, then start; answered once the start is decided (no timeout
        # on the client's side)
        sv = self._sv
        sv.calls.append(("addons.restart_addon", slug))
        app = self._app(slug)
        app.started = False
        if sv.slow_start is not None:
            # Its container runs, its health check has not passed
            app.startup_reads = sv.slow_start
        if sv.restart_seconds:
            await asyncio.sleep(sv.restart_seconds)
        if (error := sv.failures.get("addons.restart_addon")) is not None:
            app.startup_reads = 0
            raise error
        if sv.slow_start is not None:
            return
        if sv.start_error:
            app.failed = True
        else:
            sv.start(slug)


# One element of an option's type in config.yaml (supervisor apps/options.py,
# RE_SCHEMA_ELEMENT)
_ELEMENT = re.compile(
    r"^(?P<type>bool|email|url|port|device|str|password|int|float|match|list)"
    r"(?:\((?P<arguments>.*)\))?(?P<optional>\?)?$"
)
_UI_TYPES = {
    "str": ("string", None),
    "password": ("string", "password"),
    "email": ("string", "email"),
    "url": ("string", "url"),
    "match": ("string", None),
    "int": ("integer", None),
    "port": ("integer", None),
    "float": ("float", None),
    "bool": ("boolean", None),
    "list": ("select", None),
    "device": ("select", None),
}


def ui_schema(schema: dict[str, Any]) -> list[dict[str, Any]]:
    """Return the UI schema the Supervisor makes of config.yaml's schema.

    As `UiOptions` (supervisor apps/options.py): name, required or optional,
    type, format, the choices of a list(...), multiple for a list of one
    element, lengthMin and lengthMax from a range, a nested set as type
    "schema"; no pattern, no default.
    """
    result: list[dict[str, Any]] = []
    for name, value in schema.items():
        multiple = isinstance(value, list)
        element = value[0] if multiple else value
        if isinstance(element, dict):
            result.append(
                {
                    "name": name,
                    "type": "schema",
                    "optional": True,
                    "multiple": multiple,
                    "schema": ui_schema(element),
                }
            )
            continue
        match = _ELEMENT.match(element)
        assert match is not None, element
        kind, form = _UI_TYPES[match["type"]]
        node: dict[str, Any] = {"name": name}
        if multiple:
            node["multiple"] = True
        arguments = match["arguments"]
        if arguments is not None and match["type"] in (
            "str",
            "password",
            "int",
            "float",
        ):
            low, _, high = arguments.partition(",")
            if low:
                node["lengthMin"] = float(low)
            if high:
                node["lengthMax"] = float(high)
        node["optional" if match["optional"] else "required"] = True
        node["type"] = kind
        if form is not None:
            node["format"] = form
        if match["type"] == "list":
            node["options"] = arguments.split("|")
        elif match["type"] == "device":
            # The devices of the system: none here
            node["options"] = []
        result.append(node)
    return result


class _Discovery:
    def __init__(self, supervisor: FakeSupervisor) -> None:
        self._sv = supervisor

    async def list(self) -> list[Message]:
        sv = self._sv
        sv.call("discovery.list")
        # The Supervisor lists the messages of started apps only
        return [
            Message(addon=slug, config=dict(config))
            for slug, config in sv.messages.items()
            if slug in sv.apps and sv.apps[slug].started
        ]
