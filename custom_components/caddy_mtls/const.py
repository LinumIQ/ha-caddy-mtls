"""Constants of the Caddy mTLS Proxy integration."""

from .companion.product import OptionKind, Product, StartOption

DOMAIN = "caddy_mtls"

PRODUCT = Product(
    domain=DOMAIN,
    name="Caddy mTLS Proxy",
    # panel_title in caddy-mtls/config.yaml
    panel_title="Caddy mTLS",
    repository_url="https://github.com/LinumIQ/ha-caddy-mtls",
    app_slug="caddy_mtls",
    app_folder="caddy-mtls",
    # Version 3 marks the new repository; older versions have no integration API
    first_api_version="3.0.0",
    old_app_id="2644ca2c_caddy_mtls",
    old_app_name="Caddy mTLS Proxy",
    # The app does not start without a domain and an e-mail address
    start_options=(
        StartOption(key="domain", kind=OptionKind.HOSTNAME),
        StartOption(key="email", kind=OptionKind.EMAIL),
    ),
    # The domain names the installation
    redact_keys=frozenset({"domain"}),
)

# public_certificate.state of the status payload (public_cert.Status.state;
# "unknown" there is unknown here)
CERTIFICATE_STATES = ("ok", "renewal_failing", "missing", "pending")

# upstream.state of the status payload (upstream.card_state; "unknown" there
# is unknown here)
UPSTREAM_STATES = (
    "accepted",
    "strip",
    "broken",
    "never",
    "unreachable",
    "reload_failed",
    "too_slow",
)
