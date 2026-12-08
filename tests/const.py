"""Values the tests of the Caddy mTLS Proxy integration share."""

from typing import Any

from custom_components.caddy_mtls.const import DOMAIN, PRODUCT

COMPONENT = f"custom_components.{DOMAIN}"

HOST = "fdbe5e59-caddy-mtls"
PORT = 8099
TOKEN = "app-token-0123456789_abcdefghijklmnop"
NEW_TOKEN = "new-app-token-9876543210_zyxwvutsrq"
ANNOUNCEMENT: dict[str, Any] = {"host": HOST, "port": PORT, "token": TOKEN, "api": 1}
ENTRY_DATA: dict[str, Any] = {
    "slug": PRODUCT.app_id,
    "host": HOST,
    "port": PORT,
    "token": TOKEN,
}
STATUS_URL = f"http://{HOST}:{PORT}/integration/v1/status"
# The section the app's documentation and the abort text link to
MOVING_URL = (
    "https://github.com/LinumIQ/ha-caddy-mtls/blob/main/caddy-mtls/DOCS.md"
    "#moving-from-the-old-repository"
)

# Options of a freshly installed app (config.yaml), and what the setup's form
# enters
INSTALL_OPTIONS: dict[str, Any] = {
    "domain": "",
    "email": "",
    "upstream_host": "homeassistant",
    "mtls_enabled": True,
}
FORM_OPTIONS: dict[str, Any] = {
    "domain": "home.example.com",
    "email": "admin@example.com",
}

STATUS: dict[str, Any] = {
    "api": 1,
    "app": "caddy_mtls",
    "domain": "home.example.com",
    "mtls_enabled": True,
    "public_certificate": {
        "state": "ok",
        "not_after": "2027-03-01T12:00:00+00:00",
        "issuer": "Example CA",
    },
    "ca": {"not_after": "2036-11-27T10:00:00+00:00"},
    "clients": {
        "active": 2,
        "revoked": 1,
        "next_expiry": "2027-11-27T10:00:00+00:00",
    },
    "upstream": {"state": "accepted"},
    "problem": False,
    "messages": [],
}
