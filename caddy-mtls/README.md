# Caddy mTLS Proxy for Home Assistant

[![Home Assistant app](https://img.shields.io/badge/Home%20Assistant-App-blue.svg)](https://www.home-assistant.io/docs/apps-and-integrations/)
[![License](https://img.shields.io/badge/License-Apache%202.0-green.svg)](../LICENSE)

A Home Assistant app that provides a Caddy reverse proxy with mutual TLS (mTLS) authentication. Secure your Home Assistant with client certificates and automatic HTTPS via Let's Encrypt.

## Features

- 🔒 **Automatic HTTPS** - Let's Encrypt certificates with automatic renewal
- 🔐 **mTLS Authentication** - Require client certificates for access
- 📱 **Easy Distribution** - certificate downloads in the app's web interface (inside Home Assistant, administrators only)
- 🚦 **Certificate status** - the web interface shows whether the Let's Encrypt certificate exists, and if not, the last error and what to check in the router; a Home Assistant notification while it is missing
- 🏠 **HTTPS at home without a certificate** - optional second port for your local network (private addresses only, never forwarded)
- 🔁 **No Home Assistant configuration needed** - the app asks Home Assistant whether it trusts it as a reverse proxy and adapts (option `forwarded_headers`); the web interface shows whether Home Assistant sees the visitors' own addresses and how to turn that on
- 🔑 **Header authentication** (optional) - for clients that cannot present a client certificate but can send one fixed header (for example a watch app): a pre-shared key on the same address; everyone else still needs a certificate
- 🧩 **Custom Caddyfile snippets** (for experts) - global options, extra directives for the public and the local-network site, extra sites (`import mtls` for the app's certificate check); checked at every start, and dropped as a whole if Caddy or the app's integrity check rejects them
- 🌐 **DNS Challenge Support** - Cloudflare, Route53, and Hetzner for when port 80 is unavailable
- 👥 **Multiple Users** - Generate individual certificates for each user/device
- 🔏 **A password per certificate** (since 3.1.0) - every certificate bundle (`.p12`) has a random password of its own, shown on the client's card in the web interface
- 🏠 **Home Assistant Native** - Full integration with HA app system
- 🧭 **Companion integration** (optional, since 3.0.0) - the integration **Caddy mTLS Proxy** installs the app and shows its state in Home Assistant, read from a status endpoint that only Home Assistant can reach (with a token) and that carries no secret; since 3.2.0 its switches and its **Configure** dialog hold the app's start settings and options (see [DOCS.md](DOCS.md#the-integrations-switches-and-configure))

## Quick Start

The app lives in `https://github.com/LinumIQ/ha-caddy-mtls` (since 3.0.0;
versions up to 2.3.0 came from `LinumIQ/ha-apps`). **Is the old app
(`2644ca2c_caddy_mtls`) still installed?** Then follow
[Moving from the old repository](DOCS.md#moving-from-the-old-repository)
instead: the integration's setup stops while the old app is installed, so
during the move the new app is installed directly as an app and the
integration is added last.

**With the integration** (recommended; Home Assistant 2026.11 or newer):
install the integration **Caddy mTLS Proxy** from the Marketplace. Home
Assistant then opens its setup (if it does not: restart Home Assistant if it
asks you to, then add the integration under Settings > Devices & services).
It installs the app, puts its web interface in the sidebar (**Caddy
mTLS**), asks for the domain and the e-mail address the app cannot start
without, and starts it; set further options with **Configure** on the
integration's entry or on the app's page (Configuration). As long as the
repository is not in the Marketplace's catalog, the Marketplace offers to
add it as a custom repository (needs a connected GitHub account).

[![Open the repository in the Marketplace of your Home Assistant.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=LinumIQ&repository=ha-caddy-mtls&category=integration)

**Directly as an app** (Home Assistant 2026.2 or newer for the button): it
adds the repository after a confirmation and opens the app's page. By hand:
Settings > Apps > App store, menu Repositories, add
`https://github.com/LinumIQ/ha-caddy-mtls`.

[![Open the app's page in your Home Assistant.](https://my.home-assistant.io/badges/supervisor_app.svg)](https://my.home-assistant.io/redirect/supervisor_app/?app=fdbe5e59_caddy_mtls&repository_url=https%3A%2F%2Fgithub.com%2FLinumIQ%2Fha-caddy-mtls)

1. **Install** the "Caddy mTLS Proxy" app
2. **Open** the app's page (Settings > Apps > Caddy mTLS Proxy)
3. **Configure** your domain and email:
   ```yaml
   domain: home.example.com
   email: admin@example.com
   ```
4. **Start** the app

Then, either way:

- **Download** client certificates from the app's web interface; each
  client's card shows the password of its bundle
- Optional: let Home Assistant see each visitor's own address - the card
  **Home Assistant connection** in the web interface shows the steps
  (Settings > System > Network > HTTP server > Reverse proxy). Without it the
  app still works; Home Assistant then sees every visitor under the
  app's address. See [DOCS.md](DOCS.md#home-assistant-core-configuration).

## Configuration

```yaml
# Required
domain: home.example.com
email: admin@example.com

# Upstream (default: Home Assistant Core; without upstream_port the app
# uses Core's own port as reported by the Supervisor)
upstream_host: homeassistant
# upstream_port: 8123

# mTLS settings (each client's bundle gets a password of its own, shown in
# the web interface - there is no password option)
mtls_enabled: true
client_names:
  - john-phone
  - john-laptop
  - mary-tablet

# CA certificate details
ca_country: AT
ca_state: Styria
ca_locality: Graz
ca_organization: LinumIQ
ca_common_name: Home Assistant mTLS CA

# DNS challenge (optional, for when port 80 is blocked)
acme_dns_provider: none # or: cloudflare, route53, hetzner
dns_api_token: ""

# Logging: Caddy's access log (one line per request) is off by default
log_level: info
access_log: false

# Visitor addresses for Home Assistant (X-Forwarded-For): auto passes them on
# when Home Assistant trusts the app, otherwise (with mTLS) removes them
forwarded_headers: auto # or: always, never (never needs mtls_enabled: true)

# Header authentication (optional): with a key (32-256 characters), a
# request that carries this header with exactly the key gets in without a
# client certificate - for clients that cannot present one
header_auth_name: X-Custom-PSK
header_auth_key: "" # empty = off; the web interface suggests a key
```

Custom Caddyfile snippets for experts go into the app's configuration
folder, sub-folder `caddy` (`global.caddy`, `site.caddy`, `lan.caddy`,
`sites.caddy`); see
[DOCS.md](DOCS.md#custom-caddyfile-snippets-since-230).

## Network Requirements

Caddy listens on ports 80 and 443 inside the app; on the Home Assistant
host they are published as **8080** and **8443** by default (since 2.0.0:
new Home Assistant OS installations, 2026.8 and later, serve Home Assistant
itself on ports 80 and 443). Forward the public ports from your router:

- **External TCP 80 -> host port 8080**: Let's Encrypt HTTP-01 challenge
  (unless using a DNS challenge), the CRL URL and the redirect to HTTPS
- **External TCP 443 -> host port 8443**: HTTPS traffic with mTLS
- **Domain**: Must point to your Home Assistant's public IP

The host ports can be changed in the app's **Network** settings (e.g. back
to 80/443 where Home Assistant does not use them). In the LAN, use
`https://<domain>:8443` (or the public URL with NAT loopback). See
[DOCS.md](DOCS.md#ports-8080-and-8443-on-the-host-since-200).

**HTTPS at home without a client certificate** (since 2.2.0): give container
port `4443/tcp` a host port (Network settings, **Show disabled ports**) and
let your local DNS resolve the domain to the host's IPv4 address. The port
answers private addresses only - **never forward it on the router**. See
[DOCS.md](DOCS.md#https-in-your-local-network-without-a-client-certificate-since-220).

## Certificate Management

### Adding Users

Click **Create client** in the app's web interface (no restart needed), or
add names to the `client_names` list and restart the app - at every
start, a name the app does not know yet gets a client certificate:

```yaml
client_names:
  - existing-user
  - new-user # Added: issued at the next start
```

A name has 1-64 characters (letters, digits, `.`, `_`, `-`) and does not
start with a dot. Removing a name from `client_names` does **not** revoke its
certificate, and the name of a revoked client is never issued again (the
app skips it with a warning).

### Revoking Access

Revoking happens in the app's web interface (**Open Web UI** on the app's
page, administrators only):

- **One client** (e.g. a lost phone): click **Revoke** next to the client.
  Caddy refuses its certificate at once, without a restart, and the serial is
  added to the certificate revocation list (CRL).
- **All client certificates** (e.g. the CA key may have leaked): open
  **Regenerate CA**, type `REGENERATE-CA` and confirm. Every existing bundle
  stops working at once; the active clients get new certificates (bundles
  with new passwords), which you download and distribute again. Revoked clients stay revoked - revoke the
  clients you want to drop for good *before* regenerating the CA.

Deleting certificate files in the app's configuration folder
(`app_configs/<app ID>/certs/`, in some apps `addon_configs/<app ID>/certs/`;
see [DOCS.md](DOCS.md#method-2-file-access)) or removing names from
`client_names` revokes nothing: that folder only holds copies for download,
and the CA and the list of accepted certificates live in the app's own
storage. See [DOCS.md](DOCS.md#certificate-revocation).

## Documentation

See [DOCS.md](DOCS.md) for detailed documentation including:

- DNS provider setup (Cloudflare, Route53, Hetzner)
- Certificate installation guides for all platforms
- The status endpoint for the companion integration and the discovery
  announcement (what they expose, to whom, how they are protected)
- Moving from the old repository
- Troubleshooting tips

## Architecture

```
Internet → Router:443 → host:8443 → Caddy :443 (mTLS, or the header key) → Home Assistant Core
Internet → Router:80  → host:8080 → Caddy :80  (HTTP-01, CRL, redirect to https)
                                       ↓
                                 Let's Encrypt
LAN (optional) ───────→ host:9443 → Caddy :4443 (no certificate, private addresses only)
```

## License

Apache License 2.0 - see [LICENSE](../LICENSE) and [NOTICE](../NOTICE) at the
repository root for details.

## Contributing

Contributions are welcome! Please open an issue or pull request on GitHub:
https://github.com/LinumIQ/ha-caddy-mtls

## Credits

- [Caddy](https://caddyserver.com/) - The HTTP/2 web server with automatic HTTPS
- [Home Assistant](https://www.home-assistant.io/) - Open source home automation
