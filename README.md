# Caddy mTLS Proxy

Reach your Home Assistant from the internet over HTTPS, and only from the devices you allow.

The **Caddy mTLS Proxy** app puts [Caddy](https://caddyserver.com/) in front of Home
Assistant. It gets a Let's Encrypt certificate for your domain and renews it, and by default
it requires a **client certificate** (mutual TLS, mTLS) from every visitor: a device without
one of your certificates does not even reach Home Assistant's login page. The app creates a certificate
authority and one client certificate per person or device; you download them from the app's
panel inside Home Assistant, revoke a single one when a phone is lost, and get a notification
before certificates expire.

This repository holds two parts:

- **the app**, which does the work: the proxy, the certificates and the panel;
- **the integration** (optional), which installs and starts the app for you and shows its
  state (the certificates, the connection to Home Assistant) as entities that you can use on
  dashboards and in automations.

The app works without the integration.

Requirements: Home Assistant OS or a Supervised installation (apps run under the
Supervisor), on a 64-bit ARM (aarch64) or x86-64 (amd64) machine; a domain that points to
your public IP address; port forwarding on your router from the public ports 443 and 80
(80 is not needed with a DNS challenge) to the app's host ports, 8443 and 8080 by default.
The app's documentation explains all of this step by step.

## Why an app and an integration?

Home Assistant has two places to install from. The app store (**Settings > Apps**) installs
apps: programs that run beside Home Assistant, each in its own container. The Marketplace
installs integrations, which run inside Home Assistant; it does not install apps.

The app does the work: the proxy, the certificates, the panel. The integration is how Caddy
mTLS Proxy is listed in the Marketplace: its setup installs and starts the app in one dialog,
and afterwards it shows the app's state as entities for dashboards and automations.

Installed on its own, the app does all it does with the integration. Either way, its own
page, **Settings > Apps > Caddy mTLS Proxy**, is where its settings and its start behaviour
are (see [Web interface, settings and start](#web-interface-settings-and-start)).

## Install with the Marketplace (recommended)

Needs Home Assistant 2026.11 or newer.

<!-- ha-marketplace:exclude-start -->
[![Open this repository in the Marketplace of your Home Assistant.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=LinumIQ&repository=ha-caddy-mtls&category=integration)
<!-- ha-marketplace:exclude-end -->

1. Install the integration **Caddy mTLS Proxy** from the Marketplace. Home Assistant then
   opens its setup. If it does not, restart Home Assistant if it asks you to, then go to
   **Settings > Devices & services > Add integration** and choose **Caddy mTLS Proxy**.
2. Confirm. The integration adds the app repository `https://github.com/LinumIQ/ha-caddy-mtls`
   to your Home Assistant, installs the app (the download takes a few minutes) and switches
   on its **Show in sidebar** (the app's panel appears in the sidebar as **Caddy mTLS**). It
   then asks for your domain and an e-mail address for Let's Encrypt, and starts the app.
   Keep the dialog open until the setup has finished: Home Assistant takes a setup to its next
   step only while its dialog is open. If the dialog was closed or the browser lost its
   connection, start the setup again (close the old dialog first if it is still open
   somewhere): **Set up** on the integration's page in the Marketplace, or **Settings >
   Devices & services > Add integration**. It continues from the state the app is in (see
   [the app's documentation](caddy-mtls/DOCS.md#the-integrations-setup-stopped-before-it-finished)).
3. Finish the last dialog (**Skip and finish**, or **Finish** once you have changed the
   name or the area); its text links to the app's panel and to the tabs **Configuration**
   and **Info** of the app's page. Home Assistant opens the service's page, where **Visit**
   opens the app's panel.

Then download the client certificates (see [Getting started](#getting-started)). If the app
was installed before you set up the integration, the setup leaves its **Show in sidebar**
as it is.

Until this repository is listed in the Marketplace's catalog, the Marketplace asks you to
add it as a custom repository first, which needs a GitHub account connected to the
Marketplace.

## Install only the app

If you do not want the integration, install the app directly. This button (Home Assistant
2026.2 or newer) asks you to add the repository and then opens the app's page, where you
click **Install**:

[![Open the Caddy mTLS Proxy app in your Home Assistant.](https://my.home-assistant.io/badges/supervisor_app.svg)](https://my.home-assistant.io/redirect/supervisor_app/?app=fdbe5e59_caddy_mtls&repository_url=https%3A%2F%2Fgithub.com%2FLinumIQ%2Fha-caddy-mtls)

Or by hand:

1. Go to **Settings > Apps > App store**, open the menu (⋮) and choose **Repositories**.
2. Add exactly this address (no trailing `/`, no `.git`):

   ```
   https://github.com/LinumIQ/ha-caddy-mtls
   ```

3. Install **Caddy mTLS Proxy** from the store, set `domain` and `email` on its
   **Configuration** tab (for example `home.example.com` and your address) and start it.

Without the integration, Home Assistant logs the error `Cannot find integration caddy_mtls`
each time it starts and each time the app starts: the app announces itself for the
integration, and nothing takes the announcement. It does no harm (see
[Troubleshooting](caddy-mtls/DOCS.md#cannot-find-integration-caddy_mtls-in-home-assistants-log)).

## Getting started

1. Forward the ports on your router (see Requirements above) and make your domain point to
   your public IP address.
2. Open the app's panel (see [Web interface, settings and start](#web-interface-settings-and-start)):
   the sidebar entry **Caddy mTLS**, **Visit** on the integration's service page, or **Open
   Web UI** on the app's page. The panel shows whether the public certificate was issued,
   and if not, the last error and what to check.
3. Create a client for each person or device and download its certificate bundle; install it
   on the device with the bundle's own password, which the client's card in the panel shows
   (the documentation has guides for iOS, Android, Windows, macOS and Linux).
4. On a device with a certificate, open your domain, for example `https://home.example.com`
   (at home `https://home.example.com:8443`, unless your router passes the public address
   back into your network).

## Web interface, settings and start

The app's own page, **Settings > Apps > Caddy mTLS Proxy**, holds its settings and its
start behaviour, with the integration or without. The integration's setup links to it in
its closing text.

**How do I open the web interface?** The sidebar entry **Caddy mTLS**, there while **Show
in sidebar** is on (the integration's setup switches it on when it installs the app; when
you install the app directly, Home Assistant leaves it off); **Visit** on the integration's
service page (**Settings > Devices & services > Caddy mTLS Proxy**, then the service
**Caddy mTLS Proxy**); the link in the setup's closing text; or **Open Web UI** on the app's
page, shown while the app runs.

**How do I change the settings?** On the app's page, tab **Configuration**: the options,
and the host ports under **Network**. The app reads them when it starts: when you **Save**
while it runs, Home Assistant asks whether to restart it, and the changes take effect once
it has restarted (meanwhile access to Home Assistant through the proxy pauses). The options
are described in [the app's documentation](caddy-mtls/DOCS.md#configuration). The warning
days before a certificate expires, a list of numbers, are set with **Edit in YAML** in that
tab's menu (see [Expiration Notifications](caddy-mtls/DOCS.md#expiration-notifications)).

**How do I choose whether the app starts with Home Assistant?** With **Start on boot** on
the app's page, tab **Info**: on, the Supervisor starts the app when the machine starts;
off, the app runs only once you start it there (**Start**). Beside it are **Watchdog** (the
Supervisor restarts the app after a crash or when its health check fails), **Auto update**
(the Supervisor installs a new version of the app by itself) and **Show in sidebar**.

## What the integration shows

One service, **Caddy mTLS Proxy**, with these entities:

| Entity | What it tells you |
|---|---|
| Running | whether the app is running |
| Problem | on when something needs your attention; its `messages` attribute says what |
| Public certificate | the state of the Let's Encrypt certificate |
| Public certificate expiry | when it expires |
| CA certificate expiry | when the app's certificate authority expires (diagnostic) |
| Client certificates | the number of active client certificates |
| Next client certificate expiry | when the next client certificate expires |
| Connection to Home Assistant | whether the app reaches Home Assistant, and whether Home Assistant gets the visitors' own addresses |

The integration has no switches and no settings of its own: the app's settings and its
switches **Start on boot**, **Watchdog**, **Auto update** and **Show in sidebar** are on the
app's page (see [Web interface, settings and start](#web-interface-settings-and-start)).

The integration checks the app every 30 seconds. A stopped app is a normal state: *Running*
is off and the other entities are unavailable until the app runs again. Removing the
integration leaves the app installed and running. The integration's diagnostics download
(on its page under **Settings > Devices & services**) shows the start settings and never
contains the app's token or its options.

Home Assistant's own Supervisor integration has an entity named *Running* for every app too
(disabled unless you enable it), so the entity ID of one of the two gets a suffix such as
`_2`.

## Moving from the old repository

Up to version 2.3.0 this app came from the repository `https://github.com/LinumIQ/ha-apps`.
Since 3.0.0 it is published from this repository only. For Home Assistant these are two
different apps: the old one is not updated into the new one, and nothing moves over by
itself. The new app creates a new certificate authority, so every device needs its new
client certificate. How to move, and what you set up again, is in the app's documentation:
[Moving from the old repository](https://github.com/LinumIQ/ha-caddy-mtls/blob/main/caddy-mtls/DOCS.md#moving-from-the-old-repository).

## Documentation and help

- [The app's documentation](https://github.com/LinumIQ/ha-caddy-mtls/blob/main/caddy-mtls/DOCS.md):
  ports, options, DNS challenge providers, installing client certificates, revocation,
  header authentication, troubleshooting. Home Assistant also shows it on the app's
  **Documentation** tab.
- [Changelog](https://github.com/LinumIQ/ha-caddy-mtls/blob/main/caddy-mtls/CHANGELOG.md)
  and [GitHub releases](https://github.com/LinumIQ/ha-caddy-mtls/releases): what changed
  in each version. The app and the integration carry the same version number. Each version is
  therefore offered twice: as an update of the app, and in the Marketplace as an update of the
  integration, after which Home Assistant asks for a restart. That is also so when only one of
  the two changed; the release notes say which.
- [Issues](https://github.com/LinumIQ/ha-caddy-mtls/issues): report a problem or suggest an
  improvement. Please do not post keys, certificates, DNS API tokens or your domain.

## Licence

Apache License 2.0, see [LICENSE](https://github.com/LinumIQ/ha-caddy-mtls/blob/main/LICENSE);
third-party parts are listed in [NOTICE](https://github.com/LinumIQ/ha-caddy-mtls/blob/main/NOTICE).
The LinumIQ name and logo and the product icons and logos are trademarks of LinumIQ and are
not covered by the licence.
