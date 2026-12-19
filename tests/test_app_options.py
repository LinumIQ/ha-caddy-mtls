"""Tests of the form that asks for the domain and e-mail before the first start."""

from typing import Any

from aiohasupervisor import SupervisorBadRequestError, SupervisorError
import pytest

from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from .const import DOMAIN, ENTRY_DATA, FORM_OPTIONS, INSTALL_OPTIONS, PRODUCT
from .supervisor import FakeSupervisor

pytestmark = pytest.mark.usefixtures("status")

# The app's password options, as the Supervisor describes them (UI schema)
PASSWORD_SCHEMA = [
    {"name": "dns_api_token", "optional": True, "type": "string", "format": "password"},
    {
        "name": "header_auth_key",
        "optional": True,
        "type": "string",
        "format": "password",
    },
]
DNS_TOKEN = "dns-api-token-0123456789"
HEADER_KEY = "header-key-9876543210"


async def start_user_flow(hass: HomeAssistant) -> Any:
    """Start the flow from "Add integration"."""
    return await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )


async def submit(hass: HomeAssistant, result: Any, user_input: Any = None) -> Any:
    """Answer the step the flow shows."""
    return await hass.config_entries.flow.async_configure(result["flow_id"], user_input)


def suggested(result: Any) -> dict[str, Any]:
    """Return the values the form shows filled in."""
    return {
        str(key): (key.description or {}).get("suggested_value")
        for key in result["data_schema"].schema
    }


async def test_asks_for_domain_and_email(
    hass: HomeAssistant, supervisor: FakeSupervisor
) -> None:
    """An app without a domain gets both values; its other options stay."""
    supervisor.install(PRODUCT.app_id)

    result = await start_user_flow(hass)

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "app_options"
    assert suggested(result) == {"domain": "", "email": ""}

    result = await submit(
        hass, result, {"domain": " home.example.com ", "email": "admin@example.com"}
    )

    assert result["type"] is FlowResultType.SHOW_PROGRESS
    assert result["step_id"] == "start_app"
    assert supervisor.apps[PRODUCT.app_id].options == INSTALL_OPTIONS | FORM_OPTIONS
    await hass.async_block_till_done()
    result = await submit(hass, result)
    await hass.async_block_till_done()
    result = await submit(hass, result)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == ENTRY_DATA


@pytest.mark.parametrize(
    ("user_input", "errors"),
    [
        (
            {"domain": "https://home.example.com/", "email": "admin@example.com"},
            {"domain": "invalid_hostname"},
        ),
        (
            {"domain": "home.example.com:8443", "email": "admin"},
            {"domain": "invalid_hostname", "email": "invalid_email"},
        ),
        (
            {"domain": " ", "email": "admin@example"},
            {"domain": "invalid_hostname", "email": "invalid_email"},
        ),
    ],
)
async def test_invalid_values(
    hass: HomeAssistant,
    supervisor: FakeSupervisor,
    user_input: dict[str, str],
    errors: dict[str, str],
) -> None:
    """Values the app would refuse are not saved."""
    supervisor.install(PRODUCT.app_id)

    result = await submit(hass, await start_user_flow(hass), user_input)

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "app_options"
    assert result["errors"] == errors
    assert suggested(result) == user_input
    assert "addons.set_addon_options" not in supervisor.names()


async def test_wildcard_domain(hass: HomeAssistant, supervisor: FakeSupervisor) -> None:
    """A wildcard certificate's domain is a valid answer, as for the app."""
    supervisor.install(PRODUCT.app_id)

    result = await submit(
        hass,
        await start_user_flow(hass),
        {"domain": "*.example.com", "email": "admin@example.com"},
    )

    assert result["step_id"] == "start_app"
    assert supervisor.apps[PRODUCT.app_id].options["domain"] == "*.example.com"


async def test_keeps_a_value_that_is_set(
    hass: HomeAssistant, supervisor: FakeSupervisor
) -> None:
    """With only the e-mail missing, the form shows the domain filled in."""
    supervisor.install(PRODUCT.app_id, domain="home.example.com")

    result = await start_user_flow(hass)

    assert result["step_id"] == "app_options"
    assert suggested(result) == {"domain": "home.example.com", "email": ""}


async def test_saving_fails(hass: HomeAssistant, supervisor: FakeSupervisor) -> None:
    """A refused option set aborts with the Supervisor's message."""
    supervisor.install(PRODUCT.app_id)
    supervisor.failures["addons.set_addon_options"] = SupervisorError(
        "Option 'email' does not exist in the schema"
    )

    result = await submit(hass, await start_user_flow(hass), FORM_OPTIONS)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "set_options_failed"
    assert (
        result["description_placeholders"]["error"]
        == "Option 'email' does not exist in the schema"
    )
    assert "addons.start_addon" not in supervisor.names()


@pytest.mark.parametrize(
    ("reason", "expected"),
    [
        # What the Supervisor answers: voluptuous' humanize_error appends the
        # whole refused set (api/apps.py, `options`)
        (
            "Missing required option 'email' in Caddy mTLS Proxy ({slug})",
            "Missing required option 'email' in Caddy mTLS Proxy ({slug})",
        ),
        # Should another part of a message ever repeat a password
        (
            "value {dns} of dns_api_token is too long",
            "value [hidden] of dns_api_token is too long",
        ),
    ],
)
async def test_refused_options_show_no_password(
    hass: HomeAssistant,
    supervisor: FakeSupervisor,
    caplog: pytest.LogCaptureFixture,
    reason: str,
    expected: str,
) -> None:
    """The Supervisor's message for refused options repeats them: not in the dialog, not in the log."""
    app = supervisor.install(
        PRODUCT.app_id, dns_api_token=DNS_TOKEN, header_auth_key=HEADER_KEY
    )
    app.schema = PASSWORD_SCHEMA
    refused = app.options | FORM_OPTIONS
    prefix = f"App {PRODUCT.app_id} has invalid options: "
    supervisor.failures["addons.set_addon_options"] = SupervisorBadRequestError(
        prefix
        + reason.format(slug=PRODUCT.app_id, dns=DNS_TOKEN)
        + f". Got {refused!r}"
    )

    result = await submit(hass, await start_user_flow(hass), FORM_OPTIONS)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "set_options_failed"
    error = result["description_placeholders"]["error"]
    assert error == prefix + expected.format(slug=PRODUCT.app_id)
    assert error in caplog.text
    for value in (DNS_TOKEN, HEADER_KEY, *FORM_OPTIONS.values()):
        assert value not in error
        assert value not in caplog.text
    assert "addons.start_addon" not in supervisor.names()
