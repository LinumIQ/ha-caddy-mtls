"""Constants of the Caddy mTLS Proxy integration."""

from .companion.product import (
    EMAIL_PATTERN,
    HOSTNAME_PATTERN,
    OptionKind,
    OptionRule,
    OptionSection,
    OptionsLayout,
    Product,
    StartOption,
)

DOMAIN = "caddy_mtls"

# Configure: the options of caddy-mtls/config.yaml in sections (the tests
# compare them with config.yaml), with the rules the Supervisor's UI schema
# does not carry
OPTIONS_LAYOUT = OptionsLayout(
    sections=(
        OptionSection(
            key="domain",
            options=("domain", "email", "acme_dns_provider", "dns_api_token"),
        ),
        OptionSection(
            key="home_assistant",
            options=("upstream_host", "upstream_port", "forwarded_headers"),
        ),
        OptionSection(
            key="clients",
            options=(
                "mtls_enabled",
                "client_names",
                "ca_common_name",
                "ca_organization",
                "ca_locality",
                "ca_state",
                "ca_country",
            ),
        ),
        OptionSection(
            key="header_auth", options=("header_auth_name", "header_auth_key")
        ),
        OptionSection(
            key="monitoring",
            options=(
                "log_level",
                "access_log",
                "cert_expiry_warn_days",
                "cert_check_interval_hours",
            ),
        ),
    ),
    rules=(
        # The app's own rule (init-caddy), as the setup checks it
        OptionRule(key="domain", pattern=HOSTNAME_PATTERN, error="invalid_hostname"),
        # As the setup checks it: the Supervisor's message for "email" names
        # no option
        OptionRule(key="email", pattern=EMAIL_PATTERN, error="invalid_email"),
        # port? in config.yaml: the UI schema says only "integer"
        OptionRule(key="upstream_port", port=True),
        # The match(...) of config.yaml
        OptionRule(
            key="client_names",
            pattern=r"^[A-Za-z0-9_-][A-Za-z0-9._-]{0,63}$",
            error="invalid_client_name",
        ),
        OptionRule(
            key="header_auth_name",
            pattern=r"^[A-Za-z][A-Za-z0-9-]{0,63}$",
            error="invalid_header_name",
        ),
        # The app's own rule for a key that is set (headerauth.py, KEY_RE,
        # KEY_MIN, KEY_MAX): it does not start with another one. Its error
        # text never repeats the key.
        OptionRule(
            key="header_auth_key",
            pattern=r"^[A-Za-z0-9._~+/=-]{32,256}$",
            error="invalid_header_key",
        ),
    ),
)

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
    options_layout=OPTIONS_LAYOUT,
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
