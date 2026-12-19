# Caddy mTLS Proxy - Documentation

This app provides a Caddy reverse proxy with mutual TLS (mTLS) authentication for Home Assistant. It automatically obtains SSL certificates from Let's Encrypt and generates client certificates for secure access.

## Features

- 🔒 **Automatic HTTPS** via Let's Encrypt
- 🔐 **mTLS Authentication** - require client certificates for access
- 📱 **Easy Certificate Distribution** - dedicated download page (admin-only ingress panel)
- 🌐 **DNS-01 Challenge Support** - for when port 80 is unavailable
- 👥 **Multiple Client Certificates** - generate certificates for each user/device
- 🔏 **A password per certificate** (since 3.1.0) - every client's `.p12` bundle has a random password of its own, shown on the client's card in the web UI
- 🛠️ **Web Certificate Manager** - add, revoke and regenerate certificates from the ingress UI
- ♻️ **Certificate Revocation List (CRL)** - revoked clients are rejected on the next handshake without restarts
- 📅 **Expiration Notifications** - per-cert sensors and persistent notifications as expiry approaches
- 🚦 **Public certificate status** - the web UI shows whether the Let's Encrypt certificate exists; if not, the last error and a port-forwarding checklist (plus a Home Assistant notification)
- 🏠 **HTTPS at home without a client certificate** (since 2.2.0, optional) - a second port for the local network, same domain and certificate, for private addresses only
- 🔁 **Works without editing Home Assistant** (since 2.2.0) - the app asks Home Assistant whether it trusts it as a reverse proxy and adapts; the web UI shows what Home Assistant sees and how to pass real visitor addresses on
- 🔑 **Header authentication** (since 2.3.0, optional) - for clients that cannot present a client certificate but can send one fixed header (for example a watch app): a pre-shared key on the same address
- 🧩 **Custom Caddyfile snippets** (since 2.3.0, for experts) - global options, extra directives for the two sites and extra sites, checked at every start
- 🧭 **Companion integration** (since 3.0.0, optional) - the integration **Caddy mTLS Proxy** installs the app and shows its state in Home Assistant; it reads a status endpoint that only Home Assistant can reach, with a token, and that carries no secret. Since 3.2.0 its switches and its **Configure** dialog hold the app's start settings and options (see [The integration's switches and Configure](#the-integrations-switches-and-configure))

## Requirements

### Network Requirements

1. **Domain Name**: You need a domain name pointing to your Home Assistant's public IP
2. **Port Forwarding**: On your router, forward external TCP port **80 to port
   8080** and external TCP port **443 to port 8443** of your Home Assistant
   host (the app's default host ports, see below)
3. **Firewall**: Ensure the external ports 80 and 443 are open

### Ports: 8080 and 8443 on the host (since 2.0.0)

Inside the app, Caddy listens on ports 80 (HTTP) and 443 (HTTPS). Since
Home Assistant 2026.8, **new Home Assistant OS installations serve Home
Assistant itself on ports 80 and 443** (Settings > System > Network; existing
installations keep their port, usually 8123), so an app cannot publish
those ports there. The app therefore publishes them on the host as **8080**
and **8443** by default:

| Inside the app | Default host port | Port forwarding on the router            |
| ----------------- | ----------------- | ---------------------------------------- |
| `80/tcp` (HTTP)   | `8080`            | external TCP 80 -> `<HA host>:8080`      |
| `443/tcp` (HTTPS) | `8443`            | external TCP 443 -> `<HA host>:8443`     |
| `4443/tcp` (HTTPS, local network, since 2.2.0) | none (off) | **never** - see [HTTPS in your local network](#https-in-your-local-network-without-a-client-certificate-since-220) |

- You can change the host ports in the app's **Network** settings, e.g.
  back to 80 and 443 on an installation where Home Assistant itself does not
  use them. The app log shows the published host ports on every start.
- `domain` is the bare host name (`home.example.com`), never with a port:
  only the host-side mapping changes, the public ports stay 80 and 443.
- The **public** ports stay 80 and 443: Let's Encrypt's HTTP-01 challenge
  always connects to port 80, the CRL URL in every client certificate is
  `http://<domain>/mTLS-CA.crl` (port 80), and the HTTP-to-HTTPS redirect
  points to `https://<domain>/` (port 443) - all of them reach the app
  through the router's port forwarding.
- **In your LAN**, either use the public URL (if your router supports NAT
  loopback / hairpin NAT) or `https://<domain>:8443` with `<domain>`
  resolving to the Home Assistant host (local DNS or hosts file) - both with
  a client certificate - or turn on the
  [local-network port](#https-in-your-local-network-without-a-client-certificate-since-220),
  which needs none. The certificate and the mTLS site are bound to the
  domain name, so `https://<ip-address>:8443` does not work. A plain-HTTP
  request to `http://<domain>:8080/` is redirected to `https://<domain>/` -
  port 443, i.e. the router path.

### HTTPS in your local network without a client certificate (since 2.2.0)

At home you may not want to install a client certificate on every device
(a wall tablet, a guest's phone). The app can serve the same Home
Assistant over HTTPS **without a client certificate** on a second port,
container port `4443/tcp`, for devices in your local network only. It uses
the same domain and the same Let's Encrypt certificate.

Why a second port and not "no certificate needed from the LAN" on the main
port: the address the app sees for a connection depends on your router
and on Docker; where it is wrong, such a rule would let the internet in
without a certificate. A separate port that your router does not forward
keeps the internet path certificate-only.

**Turn it on:**

1. Open **Settings > Apps > Caddy mTLS Proxy > Configuration**.
2. In the **Network** card, turn on **Show disabled ports** (a port without
   a host port counts as disabled and is hidden otherwise).
3. Enter a free host port for `4443/tcp`, for example `9443`. Keep the host
   ports of `80/tcp` and `443/tcp` as they are - do **not** use **Reset to
   defaults**, which also sets them back to 8080/8443.
4. Select **Save**, then restart the app.

The app's web interface (card **Local network**) and its log then show
the address, e.g. `https://home.example.com:9443/`. Without a host port the
port is off; there is no option for it.

**Make the name work at home.** The certificate is issued for your domain,
so the address must be `https://home.example.com:9443/`, not
`https://192.168.1.10:9443/` (the browser would refuse the certificate). In
your local network the name has to lead to the Home Assistant host: add a
local DNS record that points `home.example.com` to the host's **IPv4**
address (an A record) - in your router's DNS settings, in AdGuard Home (DNS
rewrites), in Pi-hole (Local DNS records) or in the Dnsmasq app (`hosts`).
Use the IPv4 address: if a device connects over IPv6 (for example because
the name also has a public AAAA record that your DNS passes on), the
connection either does not reach the app or arrives under an address
that hides the device, and the app answers it with a 403 that says to use
IPv4. Check what your devices get with `nslookup home.example.com`.

**Tip:** where host port 443 is free on your Home Assistant host (not on new
Home Assistant OS installations, which serve Home Assistant itself on 443),
give `4443/tcp` the host port 443: at home `https://home.example.com/` then
opens without a certificate, and away the same URL asks for one. **Before
you do, look at your router's port forwarding:** external TCP 443 must go to
the host port of `443/tcp` (the client-certificate port, 8443 by default),
never to host port 443 itself, which would then be the port without client
certificates. Installations from before 2.0.0 used host port 443 for
`443/tcp`, so an old forwarding rule may still point there. The card **Local
network** repeats this warning while the port uses host port 443.

**Only local addresses.** The port answers only connections from private
addresses (10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, 127.0.0.0/8,
169.254.0.0/16, fc00::/7, fe80::/10, ::1). Every other connection gets
`403 Forbidden` with the address the app saw. It also refuses the
app's Docker gateway address (for example `172.30.32.1`): Docker
forwards IPv6 connections to an app without IPv6, and connections from
the host itself, from that address, which hides where they really come
from - possibly from the internet. This rule is a second line of defence,
not the boundary:

- **Never forward this port on your router.** It needs no client
  certificate.
- A published port is reachable over IPv6 wherever your router's IPv6
  firewall lets connections in, without any port forwarding: keep your
  router's IPv6 firewall on (most routers block incoming IPv6 connections
  by default).

### Port 80 Availability

Let's Encrypt's HTTP-01 challenge requires that external TCP port 80 reaches
the app's HTTP port (host port 8080 by default). If you cannot forward
port 80:

- Use the DNS-01 challenge by configuring a DNS provider (Cloudflare, Route53, or Hetzner)
- Ensure no other service is using the external port 80

## Installation

Since 3.0.0 the app lives in its own repository,
`https://github.com/LinumIQ/ha-caddy-mtls`, next to its companion
integration **Caddy mTLS Proxy**. Versions up to 2.3.0 came from
`https://github.com/LinumIQ/ha-apps` and were called an "add-on" (Home
Assistant now calls add-ons apps). **Is the old app (`2644ca2c_caddy_mtls`)
still installed?** Then do not start with the integration (its setup stops
while the old app is installed): follow
[Moving from the old repository](#moving-from-the-old-repository) instead.

**With the integration (recommended; Home Assistant 2026.11 or newer).** The
integration installs and starts the app through Home Assistant's
Marketplace and shows the app's state in Home Assistant (certificates,
clients, the connection to Home Assistant; see
[Status endpoint and discovery](#status-endpoint-and-discovery-since-300)),
and its switches and its **Configure** dialog hold the app's start settings
and options (see [The integration's switches and Configure](#the-integrations-switches-and-configure)).
The app works without it as well; removing the integration leaves the app
installed and running.

[![Open the repository in the Marketplace of your Home Assistant.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=LinumIQ&repository=ha-caddy-mtls&category=integration)

1. Open the repository in the Marketplace (button above) and install the
   integration **Caddy mTLS Proxy**. As long as the repository is not in the
   Marketplace's catalog, the Marketplace offers to add it as a custom
   repository, which needs a connected GitHub account.
2. Home Assistant then opens the integration's setup. If it does not,
   restart Home Assistant if it asks you to (it asks only when an earlier
   copy of the integration was loaded since Home Assistant last started,
   for example after removing and installing it again), then go to
   **Settings > Devices & services > Add integration > Caddy mTLS Proxy**.
3. After a confirmation the integration adds the repository
   `https://github.com/LinumIQ/ha-caddy-mtls`, installs the app (the
   download takes a few minutes) and switches on its **Show in sidebar**
   (the web interface appears in the sidebar as **Caddy mTLS**). It then
   asks for the two options the app cannot start without, the domain and
   the e-mail address (see [Required Options](#required-options)), and
   starts the app. Keep the dialog open until the setup has finished (if it
   was closed before that, see [The integration's setup stopped before it finished](#the-integrations-setup-stopped-before-it-finished)).
   The last dialog's text links to the web interface. When you finish that
   dialog (**Skip and finish**, or **Finish** once you have changed the
   name or the area), Home Assistant opens the service's page, where
   **Visit** opens the app's panel. An app that was installed before keeps
   its **Show in sidebar** as it is.
4. Set the other options you need (client names, a DNS provider, ...; see
   [Configuration](#configuration)) with **Configure** on the integration's
   entry (**Settings > Devices & services > Caddy mTLS Proxy**), which
   restarts the app after saving, or on the app's page, **Settings > Apps >
   Caddy mTLS Proxy**, tab **Configuration**, and restart the app.

**Directly as an app (Home Assistant 2026.2 or newer for the button).** The
button adds the repository after a confirmation and opens the app's page:

[![Open the app's page in your Home Assistant.](https://my.home-assistant.io/badges/supervisor_app.svg)](https://my.home-assistant.io/redirect/supervisor_app/?app=fdbe5e59_caddy_mtls&repository_url=https%3A%2F%2Fgithub.com%2FLinumIQ%2Fha-caddy-mtls)

Or by hand: **Settings > Apps > App store**, menu **Repositories**, add
`https://github.com/LinumIQ/ha-caddy-mtls` (exactly this address: the app ID
`fdbe5e59_caddy_mtls` is derived from it), then open **Caddy mTLS Proxy**.

1. Install the "Caddy mTLS Proxy" app
2. Open its page (Settings > Apps > Caddy mTLS Proxy)
3. Configure the required options and those you need (see
   [Configuration](#configuration))
4. Start the app

**Then, either way:** open the app's web interface: **Open Web UI** on the
app's page (**Settings > Apps > Caddy mTLS Proxy**), shown while the app
runs. With the integration, **Visit** on its service page opens it too
(**Settings > Devices & services > Caddy mTLS Proxy**, then the service
**Caddy mTLS Proxy**). It has an entry in the sidebar, **Caddy mTLS**,
while **Show in sidebar** is on: the integration's setup switches it on
when it installs the app; when you install the app directly, Home
Assistant leaves it off. Change it on the app's page or, with the
integration, on its service page.

The card **Home Assistant connection** shows whether Home Assistant gets
the visitors' own addresses, and how to change that (see
[Home Assistant Core Configuration](#home-assistant-core-configuration)).
Until 2.1.x this step was a requirement: without it, every request was
answered `400: Bad Request`. Since 2.2.0 the app works without it.

## The integration's switches and Configure

With the integration (since 3.2.0), the controls of the app's page
(**Settings > Apps > Caddy mTLS Proxy**) are on the integration's pages as
well. The app's page stays and shows the same values; an app installed
without the integration has only that page.

- **Switches.** The service's page (**Settings > Devices & services > Caddy
  mTLS Proxy**, then the service **Caddy mTLS Proxy**) has five switches in
  its card **Configuration**. **App** starts and stops the app. **Start on
  boot**: the Supervisor starts the app when the machine starts; off, the
  app runs only once it is started. **Watchdog**: the Supervisor restarts
  the app after a crash or when its health check fails (see
  [The app shows "Start" although it is running](#the-app-shows-start-although-it-is-running--restarts-by-itself)).
  **Auto update**: the Supervisor installs a new version of the app by
  itself. **Show in sidebar**: the web interface's sidebar entry. Only
  administrators change them, as on the app's page; an automation can as
  well. A change made on the app's page shows within 30 seconds.
- **Configure**, the cog on the integration's entry (**Settings > Devices
  & services > Caddy mTLS Proxy**): the app's options in one form, in the
  sections **Domain and certificate**, **Home Assistant behind the proxy**,
  **Client certificates**, **Header authentication** and **Logs and
  certificate checks**; the host ports under **Network** (empty: not
  published; see [Ports](#ports-8080-and-8443-on-the-host-since-200)); the
  same four start settings under **Start and sidebar**; and under **More
  settings** options of a newer app that this version of the integration
  does not arrange yet. The form offers what the installed app accepts.
  A value the app would refuse at its start (a domain, an e-mail address,
  a client or header name, a header key of 32 to 256 characters) gets its
  error above its section, which the form then shows open; a value the app
  holds already and a `!secret` reference are left to the Supervisor.
  Saving has the Supervisor check the values first and saves nothing it
  refuses. With **Restart the app after saving** (on by default, shown
  while the app runs) changed options or ports restart the app, which
  pauses access to Home Assistant through the proxy, and the
  dialog waits until it runs again; if it does not start, the dialog says
  so (the settings are saved) and the app's log tells why. The dialog links
  to the web interface (**Open the web interface**) and to the app's page
  with its log.

## Moving from the old repository

**Sent here by the integration?** Its setup stops as long as the old app
(`2644ca2c_caddy_mtls`) is installed, even while it is stopped. Do not
uninstall the old app just to get past that: it holds your certificate
authority, and the steps below keep it, stopped, as your way back until the
new app works. During the move, install the new app **directly as an app**
(step 3; never through the integration), and add the integration as the
**last step** (step 9), after the old app is uninstalled. The integration
then finds the new app installed and running and only connects to it.

Up to 2.3.0 this app came from the repository
`https://github.com/LinumIQ/ha-apps` (app ID `2644ca2c_caddy_mtls`). From
3.0.0 it comes from `https://github.com/LinumIQ/ha-caddy-mtls` (app ID
`fdbe5e59_caddy_mtls`). For Home Assistant these are **two different apps**:
the old one gets no updates after 2.3.0, and **nothing moves over by
itself** - not the options, not the private storage, not the settings of
the app page.

What that means:

- **Certificate authority and client certificates.** The old app's private
  storage holds the client CA (with its key), every client certificate, the
  revocation list and Caddy's certificates. The new app cannot read it: at
  its first start it creates a **new CA** and new client certificates for the
  names in `client_names`, and it obtains its own public certificate from
  Let's Encrypt. Client certificates of the old app are **not accepted** by
  the new one: every device needs its new bundle (and the new CA
  certificate where you installed the CA). There is no supported way to
  carry the old CA over.
- **What you keep:** your domain and its DNS records, the port forwarding on
  the router (if the new app gets the same host ports), Home Assistant's
  reverse-proxy settings if they name the network `172.30.33.0/24` (the
  network of the apps; a single address of the old app has to be replaced,
  the card **Home Assistant connection** shows what to enter), the sensors
  `sensor.caddy_mtls_*_expiry` and the notifications (the same names; the new
  app takes them over).
- **What you set again:** the options, the host ports (8080, 8443 and, if
  used, 4443 under **Network**), **Show in sidebar**, **Start on boot**,
  **Watchdog** and automatic updates.
- **What Home Assistant loses with the old app ID.** The entities that
  Home Assistant's Supervisor integration keeps for each app (its update
  entity and, disabled unless you enabled them, whether it is running, its
  version, CPU and memory use and its start/stop switch) are removed by
  Home Assistant itself, up to 15 minutes after the old app is uninstalled.
  The new app's entities have other entity IDs, with `_2` at the end (for
  example `update.caddy_mtls_proxy_update_2`): both apps have the same name
  and are installed side by side for a while, and the IDs stay as they are
  when the old app is gone. The integration's own *Running* entity has the
  same name as the Supervisor integration's, so its entity ID can get a
  suffix too: `_3` if you add the integration while the old app's entities
  still exist, none once Home Assistant has removed them. An entity ID can
  be changed in the entity's settings.
  Automations, scripts and dashboard cards that name the old app ID
  `2644ca2c_caddy_mtls` (for example an action that restarts the app) or
  the old entities, and links to the old app's page or web interface (their
  address contains the old app ID), are not changed for you: change them by
  hand to the new entities and to `fdbe5e59_caddy_mtls`.

Steps:

1. In the old app, note its options: **Configuration**, menu (three dots)
   **Edit in YAML**, copy the text somewhere safe - it holds your passwords
   and keys (the YAML view shows the values of password options as plain
   text). Note the host ports under **Network** as well.
2. Make a backup of the old app (**Settings > System > Backups**), so that you
   can go back to it.
3. Install the new app **directly as an app, not through the integration**
   (the integration stops while the old app is installed):
   [open the app's page in your Home Assistant](https://my.home-assistant.io/redirect/supervisor_app/?app=fdbe5e59_caddy_mtls&repository_url=https%3A%2F%2Fgithub.com%2FLinumIQ%2Fha-caddy-mtls)
   (Home Assistant 2026.2 or newer; it adds the repository after a
   confirmation), or by hand: **Settings > Apps > App store**, menu
   **Repositories**, add `https://github.com/LinumIQ/ha-caddy-mtls`, then
   open **Caddy mTLS Proxy** from it (both apps have this name: the new
   one's page has `fdbe5e59_caddy_mtls` in its address). Click **Install**;
   do not start it yet.
4. **Stop the old app** and switch off its **Start on boot** and
   **Watchdog**: both apps use the same host ports, so only one of them can
   run. Leave the old app installed: until step 8 it is your way back (stop
   the new app, start the old one).
5. In the new app, paste the options (**Configuration**, **Edit in YAML**),
   set the host ports under **Network** as before, and switch on **Show in
   sidebar**, **Start on boot** and **Watchdog** as you had them. (The old
   option `client_cert_password` has no place in the new app: Home Assistant
   drops it when you save. Since 3.1.0 every bundle has a password of its
   own, see [Bundle passwords](#bundle-passwords-since-310).)
6. Custom Caddyfile snippets (since 2.3.0): the Supervisor creates the new
   app's folder `app_configs/fdbe5e59_caddy_mtls/` at the app's first start
   (and when a backup of the app is restored), not at installation, so it
   does not exist yet. Either start the new app once and stop it again (it
   creates the folder with its sub-folder `caddy/`; this one start without
   your snippets does no harm), or create the folder
   `app_configs/fdbe5e59_caddy_mtls/caddy/` yourself, with exactly this
   name (a folder with another name is simply not read; the card **Custom
   Caddy configuration** in the web interface names the right one).
   Then copy the files of `app_configs/2644ca2c_caddy_mtls/caddy/` into it
   (with the **Samba share** or a terminal app; older versions of those apps
   show `addon_configs`).
7. Start the new app and open its web interface: download the new bundles
   (**Client certificates**; each client's card shows its bundle's password)
   and install them, with the new CA certificate, on every device; remove the
   old ones there.
8. When everything works: uninstall the old app (this deletes its private
   storage, including the old CA - your backup keeps a copy). Its folder
   `app_configs/2644ca2c_caddy_mtls/` (copies of the old CA certificate and
   of the old client bundles, your old snippets) stays unless you switch on
   **Also delete the app's configuration folder** in the uninstall dialog;
   delete it when you no longer need it. Then remove the old repository
   under **Settings > Apps > App store**, menu **Repositories** - Home
   Assistant allows that only while no app from it is installed (the
   LinumIQ Tunnel app moved to a repository of its own as well).
9. Last, the integration (if you want it). If you were sent here by it, it
   is installed already: go to **Settings > Devices & services > Add
   integration > Caddy mTLS Proxy** (or **Add** where Home Assistant shows
   the app as discovered). Otherwise install **Caddy mTLS Proxy** from the
   Marketplace (see [Installation](#installation)); Home Assistant then
   opens its setup. Either way it finds the new app installed and running
   and only connects to it - it installs nothing, asks for no options, does
   not restart the app and leaves its **Show in sidebar** as you set it in
   step 5.

*(Steps 1 to 5 and 7 to 9 were carried out on Home Assistant OS 18.4 with
Home Assistant 2026.12.1; menus and buttons are named as in that version.
Step 6 was not part of that run.)*

## Home Assistant Core Configuration

The app forwards each request to Home Assistant. A reverse proxy normally
adds the visitor's address to the request (the header `X-Forwarded-For`), so
that Home Assistant can show and check the real address. Home Assistant
accepts that header **only from a proxy it trusts**; from any other proxy it
answers every request with **`400: Bad Request`** and writes a line such as
`A request from a reverse proxy was received from 172.30.33.3, but your HTTP
integration is not set-up for reverse proxies` into its log.

### What the app does (option `forwarded_headers`, since 2.2.0)

| `forwarded_headers` | Visitor addresses | Home Assistant needs to trust the app |
| ------------------- | ----------------- | ---------------------------------------- |
| `auto` (default)    | passed on if Home Assistant trusts the app; otherwise (with mTLS) removed | no |
| `always`            | always passed on  | yes - otherwise every request is answered `400: Bad Request` |
| `never`             | never passed on - **only with mTLS on** | no |

**`never` needs mTLS** (`mtls_enabled: true`), for every upstream. Without
client certificates the visitors are anyone on the internet; if the app
hid their addresses, each of them would look like a device in your local
network to Home Assistant. With `mtls_enabled: false` and
`forwarded_headers: never` the app refuses to start and says so in its
log; use `auto` and let Home Assistant trust the app, or turn mTLS on.

With `auto`, the app asks Home Assistant at every start whether it
accepts forwarded requests from the app (a request with and one without
the header):

- **Home Assistant trusts the app**: visitor addresses are passed on.
  Home Assistant sees each visitor's own address (logins, notifications,
  "local network only" users, IP bans work per visitor).
- **Home Assistant does not trust the app, mTLS on** (the default): the
  app removes the forwarding headers. It works, and **Home Assistant sees
  every visitor under the app's own address** (for example
  `172.30.33.3`). Visitors on the public port have a client certificate
  (or, with [header authentication](#header-authentication-since-230), the
  header key - treated like a certificate here), and visitors on the
  [local-network port](#https-in-your-local-network-without-a-client-certificate-since-220)
  come from private addresses, so this is an acceptable default, but it
  has consequences, which the web interface lists:
  - Logins, the "Login attempt failed" notifications and Home Assistant's
    logs show the app's address instead of the visitor's.
  - Home Assistant counts that address as a device in your local network:
    users marked **Can only log in from the local network** can log in, and
    webhooks marked **Only accessible from the local network** accept
    requests, from every device with a client certificate (or the header
    key).
  - If you set a limit of login attempts (IP banning), too many failed
    logins ban the app's address - that is everyone who uses the app -
    until you delete it from `ip_bans.yaml` and restart Home Assistant.
  - If you use the trusted networks login provider and its networks include
    the app's address, every device with a client certificate (or the
    header key) logs in without a password.
- **Home Assistant does not trust the app, mTLS off**: the addresses are
  still passed on, so every request is answered `400: Bad Request`. Without
  client certificates the visitors are anyone on the internet; they must
  never look like a device in your local network. The web interface and a
  Home Assistant notification say what to do.
- **Home Assistant does not answer** (for example while it starts - at boot
  the app starts before Home Assistant): the app keeps the last known
  mode and decides as soon as Home Assistant answers. While Home Assistant
  does not answer or restarts, the app asks every 2.5 seconds, so few
  requests are answered 400 before it decides; after 10 minutes without an
  answer it asks every 12 seconds until Home Assistant answers again. A
  Home Assistant that is only slow (no answer within 5 seconds) counts as
  "does not answer" after two unanswered questions in a row, or at once
  when the connection is refused; a pause of up to about 15 seconds changes
  nothing. If only the test question (the one with a visitor address) gets
  no answer within 5 seconds, the app asks it again every 12 seconds;
  after three such questions in a row it stops and the card says **Too slow
  to decide**, until Home Assistant restarts, the app starts or you
  select **Check again**.

The app keeps watching: it asks Home Assistant every 12 seconds with a
request that Home Assistant does not log, over a connection that Home
Assistant keeps open. When Home Assistant restarts (which is how a changed
HTTP setting takes effect - and how it drops unconfirmed settings after 5
minutes), that connection breaks; the app then asks again whether Home
Assistant trusts it and switches without a restart of its own (Caddy
reloads its configuration; open websocket connections, for example of the
Home Assistant app, reconnect). While Home Assistant trusts the app it
also asks once a minute, which Home Assistant does not log. While Home
Assistant does not trust it, the app asks only at its start, after a
Home Assistant restart (or after Home Assistant did not answer twice in a
row) and when you select **Check again** - **each of these questions writes
one line into Home Assistant's log** (the one quoted above). An upstream
other than Home Assistant that closes idle connections itself is not
watched for restarts: after changing its trusted proxies, select **Check
again** (or restart the app).

When the app stops passing visitor addresses on while it runs (Home
Assistant trusted it and no longer does; not when it decides for the first
time, for example after a start while Home Assistant was down), it raises
a Home Assistant notification
**"Caddy mTLS: Home Assistant no longer trusts the app - visitor addresses
are hidden"** with what that means and how to restore the trust. The
notification disappears when the addresses are passed on again (and at the
app's next start). If Caddy cannot be reloaded for a change, the card
turns red ("Change not applied", with the error), shows what Caddy still
runs, and the app retries.

### Passing the real visitor addresses on (recommended)

Let Home Assistant trust the app as a reverse proxy. **Home Assistant
2026.7 and later** keep these settings in the user interface:

1. In Home Assistant, open **Settings > System > Network**.
2. In the **HTTP server** card, open **Reverse proxy**, turn on **Trust
   X-Forwarded-For** and add `172.30.33.0/24` to **Trusted proxies** (the
   network of the apps on Home Assistant OS; the app's web interface
   shows the exact value for your installation).
3. Select **Save**, then **Save and restart**.
4. When Home Assistant is back, select **Confirm** in the dialog **Confirm
   new HTTP server configuration** within 5 minutes. Otherwise Home
   Assistant restores the previous settings and restarts again.

The app notices the restart and switches to passing the addresses on; or
select **Check again** in its web interface.

> **Home Assistant 2026.7 and later read the `http:` block of
> `configuration.yaml` only once**: at the first start of 2026.7 or later
> they import it (as a change to confirm within 5 minutes) and from then on
> ignore it - a block added later only brings the repair "HTTP YAML
> configuration is ignored after migration". Use the steps above.

**Home Assistant before 2026.7**: add this to `/config/configuration.yaml`
(merge it into an existing `http:` section) and restart Home Assistant:

```yaml
http:
  use_x_forwarded_for: true
  trusted_proxies:
    - 172.30.33.0/24
```

Up to 2.1.x this documentation suggested `172.30.32.0/23` (Supervisor's
whole network, which includes `172.30.33.0/24`); an existing entry with that
network works as well.

## Configuration

The options are on the app's **Configuration** tab (**Settings > Apps >
Caddy mTLS Proxy**), the host ports under **Network** there. With the
integration, **Configure** on its entry holds both as well (see
[The integration's switches and Configure](#the-integrations-switches-and-configure)).

### Required Options

| Option   | Description                                       | Example             |
| -------- | ------------------------------------------------- | ------------------- |
| `domain` | Your domain name (host name only: no port, path) | `home.example.com`  |
| `email`  | Email for Let's Encrypt                           | `admin@example.com` |

### Optional Options

| Option                      | Default          | Description                                                                                                             |
| --------------------------- | ---------------- | ----------------------------------------------------------------------------------------------------------------------- |
| `upstream_host`             | `homeassistant`  | Backend service hostname                                                                                                |
| `upstream_port`             | (unset)          | Backend service port. Unset with `upstream_host: homeassistant`: Home Assistant Core's own port, read from the Supervisor (80 on new Home Assistant OS installations since 2026.8, 8123 on older ones). Required for any other `upstream_host` |
| `mtls_enabled`              | `true`           | Enable client certificate authentication                                                                                |
| `client_names`              | `["user"]`       | Client certificate names; a name the app does not know yet gets a certificate at every start (see [Adding New Users](#adding-new-users)) |
| `log_level`                 | `info`           | App / Caddy log verbosity (`trace`, `debug`, `info`, `notice`, `warning`, `error`, `fatal`); `debug` and `trace` also turn the access logs on. Since 2.3.0 `trace` no longer turns on bashio's own trace output, which printed the whole options - passwords and keys included |
| `access_log`                | `false`          | Log every proxied request (Caddy's access log, ~1.5 KB per request); see [Logs](#logs)                                  |
| `forwarded_headers`         | `auto`           | Whether Home Assistant gets each visitor's own address (`auto`, `always`, `never`; `never` only with `mtls_enabled: true`); see [Home Assistant Core Configuration](#home-assistant-core-configuration) |
| `header_auth_name`          | `X-Custom-PSK`   | The header that carries the key (since 2.3.0); see [Header authentication](#header-authentication-since-230) |
| `header_auth_key`           | (empty)          | The pre-shared key: 32-256 characters (`A-Z a-z 0-9 . _ ~ + / = -`); empty = header authentication off (since 2.3.0) |
| `cert_expiry_warn_days`     | (unset)          | List of days-before-expiry thresholds (`1`-`365`) at which to fire a notification (one notification per crossed threshold per cert). Unset: `30`, `14`, `7` and `1`; an empty list (`[]`) turns these notifications off. See [Expiration Notifications](#expiration-notifications) for where to set it |
| `cert_check_interval_hours` | `6`              | How often the `cert-monitor` service polls certificate metadata and publishes sensor states (`1`-`168`)                 |

Up to 3.0.x the option `client_cert_password` (default `LinumIQ`) set one
password for all `.p12` bundles. Since 3.1.0 every bundle has a password of
its own and the option is gone: see
[Bundle passwords](#bundle-passwords-since-310).

### Upstream port (since 2.0.0)

With the default `upstream_host: homeassistant` and no `upstream_port`, the
app proxies to Home Assistant Core's own port as reported by the
Supervisor - 80 on new Home Assistant OS installations (2026.8 and later),
8123 on older ones; the log shows the resolved upstream on every start. If
you saved the app options before 2.0.0, they may contain
`upstream_port: 8123`; remove it to follow Core's port, or keep it if Core
really listens there. Without the Supervisor API (tests) 8123 is assumed. The
proxy talks plain HTTP to the upstream.

### CA Certificate Options

| Option            | Default                  | Description             |
| ----------------- | ------------------------ | ----------------------- |
| `ca_country`      | `AT`                     | Two-letter country code |
| `ca_state`        | `Styria`                 | State or province       |
| `ca_locality`     | `Graz`                   | City name               |
| `ca_organization` | `LinumIQ`                | Organization name       |
| `ca_common_name`  | `Home Assistant mTLS CA` | CA certificate name     |

### DNS Challenge Options (Optional)

Use these options when port 80 is not available:

| Option              | Default | Description                                              |
| ------------------- | ------- | -------------------------------------------------------- |
| `acme_dns_provider` | `none`  | DNS provider: `none`, `cloudflare`, `route53`, `hetzner` |
| `dns_api_token`     | (empty) | API token for the DNS provider                           |

The token never appears in the generated Caddyfile: Caddy reads it from the
app's environment (`{env.*}` placeholders). If the Caddyfile check at
start-up fails, its output is printed with the token replaced by
`<redacted>` (the Cloudflare module quotes a token it considers malformed in
its error message).

#### Cloudflare Setup

1. Go to [Cloudflare Dashboard](https://dash.cloudflare.com/profile/api-tokens)
2. Create a new API token with permissions:
   - Zone > Zone > Read
   - Zone > DNS > Edit
3. Copy the token to `dns_api_token`

#### AWS Route53 Setup

1. Create an IAM user with the following policy:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": [
        "route53:ListResourceRecordSets",
        "route53:GetChange",
        "route53:ChangeResourceRecordSets"
      ],
      "Resource": [
        "arn:aws:route53:::hostedzone/YOUR_ZONE_ID",
        "arn:aws:route53:::change/*"
      ]
    },
    {
      "Effect": "Allow",
      "Action": ["route53:ListHostedZonesByName", "route53:ListHostedZones"],
      "Resource": "*"
    }
  ]
}
```

2. Set `dns_api_token` to `ACCESS_KEY_ID:SECRET_ACCESS_KEY` (the access key
   ID, a colon, the secret access key). The app splits it at the first
   colon and passes both parts to Caddy's `route53` module (`access_key_id` /
   `secret_access_key`). Before 2.0.0 this format was rendered as a single
   positional argument, which the module rejects.

#### Hetzner DNS Setup

Since 2.0.0 the app uses the Hetzner module v2, which manages DNS zones in
the **Hetzner Console** through the Hetzner Cloud API. The previous module
(v1) used the deprecated DNS Console API (`dns.hetzner.com`) and its tokens
no longer work with the app.

1. Make sure the zone is managed in the [Hetzner Console](https://console.hetzner.cloud/)
   (zones from the old DNS Console have to be moved there)
2. In the project that holds the zone, go to **Security > API tokens** and
   create a token with **Read & Write** permission
3. Copy the token to `dns_api_token`

## Header authentication (since 2.3.0)

Some clients cannot present a client certificate, but can add one fixed HTTP
header to every request - for example a smartwatch app with settings like
"additional header: key / value". With a pre-shared key set, the app
accepts such requests on the same address and port as the client
certificates:

| `mtls_enabled` | `header_auth_key` | A request is passed on when ... |
| -------------- | ----------------- | ------------------------------- |
| `true`         | empty (default)   | the TLS handshake presented an active client certificate (as up to 2.2.0) |
| `true`         | set               | the connection presented an active client certificate, **or** the request carries the header `header_auth_name` with exactly the key |
| `false`        | set               | the request carries the header with exactly the key |
| `false`        | empty             | always (the app protects nothing) |

Every other request gets `403 Forbidden` (with mTLS on: `403 Forbidden: this
site needs a client certificate.` - the text does not name the header). The
local-network port and the plain-HTTP port keep their own rules.

**Use it only for a client that cannot use a client certificate.** A
certificate is the stronger protection (see "The attack surface" below).

### The options

- `header_auth_name` (default `X-Custom-PSK`): the header's name, 1-64
  characters - a letter first, then letters, digits or `-`. Names that
  browsers, Home Assistant or the proxy use are refused (for example
  `Authorization`, `Cookie`, `Host`, `Origin`, `Upgrade`, `X-Real-IP` and
  every name starting with `Accept`, `Content-`, `Sec-`, `Proxy-`, `If-`,
  `Cache-`, `X-Forwarded-`, `X-Hass`, `X-Ingress`, `X-Supervisor`, `X-HA-` or
  `CF-`).
- `header_auth_key` (default empty: off): 32 to 256 characters from
  `A-Z a-z 0-9 . _ ~ + / = -`. Nothing is trimmed: a key with a blank or a
  line break refuses the start, as do other characters (outside this set a
  value could act as a wildcard or a placeholder in Caddy's header matcher).
  Messages name at most the key's length, never the key.

**Making a key:** the card **Header authentication** in the web interface
has **Suggest a key** - it creates one in your browser from 32 random bytes
(43 characters); nothing is sent to the app or stored. Or run
`openssl rand -base64 32` (44 characters). Copy the key into
`header_auth_key` and into the client's settings, save, restart the app.

**Changing the key:** enter the new one, restart the app, change it in
every client. **Switching it off:** empty `header_auth_key` and restart.

### How the app handles the header

- The value is compared exactly and case-sensitively: no wildcard, prefix or
  placeholder ever applies; an empty or missing header never matches. The
  header's name is case-insensitive. If a client sends the header twice, one
  matching value is enough. Over HTTP/2 a trailing blank makes the value a
  different one (HTTP/1.1 drops trailing blanks before the comparison).
- The header is removed from the request before Home Assistant (or the
  upstream of a custom snippet) receives it - also on the local-network
  port.
- With mTLS on, a client certificate that **is** presented is checked in the
  TLS handshake as before (signed by the app's CA, valid, active): a
  revoked or unknown certificate ends the connection, also for a request
  that would carry the key. A client without a certificate completes the
  handshake and meets the key check.
- The forwarding headers follow the same rules as for visitors with a client
  certificate (`forwarded_headers` depends on `mtls_enabled` only).
- **Logs:** while a key is set, no line of the app's log contains request
  headers - Caddy's access log and the error line of a failed request
  normally list them - also when a client sends the key under a misspelt
  header name. With `access_log: true` each request line has a field `auth`
  instead: `certificate`, `header key`, `refused: no certificate, header
  absent`, `refused: no certificate, header present with a wrong value` or
  `refused: certificate not in the active list` (without mTLS: `refused:
  header absent` / `refused: header present with a wrong value`).
- The key is kept in the app's options (by the Supervisor, and included
  in backups of the app, like `dns_api_token`) and, while the app runs,
  inside its container (in the
  option cache of the app's scripts, and in a file with mode 0600 that
  Caddy reads per request). It is not in the generated Caddyfile, Caddy's
  saved configuration, the log, the web interface (which shows only its
  length) or a notification.

### Visitors without a certificate, browsers

Without a key, a visitor without a client certificate fails in the TLS
handshake. With a key, the handshake completes for everybody and the app
answers `403 Forbidden`. A browser whose certificate prompt was dismissed
therefore shows that 403 page instead of a connection error, and may keep
doing so: browsers can remember the choice (Chrome until it is restarted,
Firefox when "remember this decision" was ticked - not tested by us).
Restart the browser to be asked again.

### Example: a watch app

In the app's settings: the URL `https://home.example.com`, the additional
header's name `X-Custom-PSK` (your `header_auth_name`) and as its value the
key. The app has to send the header with **every** request. Requests it
makes without it are refused like any other - the app makes no exception
for any path. An app that renews its access token (`/auth/token`) or logs in
through the phone's browser without the header therefore fails there: give
such an app a Home Assistant **long-lived access token** (your user profile
in Home Assistant, tab Security, "Long-lived access tokens") instead of a
login.

### Without mTLS

With `mtls_enabled: false` and a key, the key is the only protection in
front of Home Assistant's login page; the log and the card say so.

### The attack surface

Without a key, nobody without a client certificate gets past the TLS
handshake: Caddy reads no HTTP request of theirs. With a key, the handshake
completes for everybody, so Caddy's HTTP handling (HTTP/1.1 and HTTP/2) is
reachable from the internet and the key check decides (HTTP/3 is not
reachable: the app publishes TCP ports only, no UDP port). The key
is a static secret sent in every request and seen by everything on the way
(the phone app, a TLS-inspecting proxy); Caddy compares it with a plain
string comparison and limits no attempts - hence the minimum of 32
characters (the suggestion has 256 random bits). Home Assistant's own login
and access tokens still stand behind it.

## Custom Caddyfile snippets (since 2.3.0)

For experts who know Caddy's Caddyfile: four optional files in the
app's configuration folder, sub-folder `caddy` - `app_configs/<slug>/caddy/`,
or `addon_configs/<slug>/caddy/` in apps that still use the old name (see
[Method 2: File Access](#method-2-file-access) for the slug and how to reach
the folder; the web interface names it):

| File          | Imported ... |
| ------------- | ------------ |
| `global.caddy` | at the **start** of the global options block, before the app's own options: for an option given twice Caddy keeps the later one, so the app's `email`, `storage`, `admin`, `grace_period` and its logs win - do not repeat them (a second `log default` is an error) |
| `site.caddy`  | in the public site: after the authentication (client certificate / header key) and after the header removal, before the proxy to Home Assistant; the directives run in the order written |
| `lan.caddy`   | in the local-network site (only while that port is on): after its private-address checks, before the proxy; in the order written |
| `sites.caddy` | at the end of the configuration: further sites and named snippets; a site uses the app's ports only - 80, 443 and (while it is on) 4443 - without `bind` |

`import mtls` (in `sites.caddy`, only with `mtls_enabled: true`) gives a site
the app's strict client certificate check - the app's certificate
settings and `client_auth` with `require_and_verify`, its CA and its active
clients - always strict, also while a header key is set. With mTLS off it
does not exist, and a file that uses it is rejected.

**Applied when the app starts, from copies.** At every start the app
reads the four files and uses checked copies of them. Change a file, then
restart the app; until then the four files are not read again, also not
when the app reloads Caddy for a revoked client. Files they **refer to**
(a site's `tls` certificate and key, a `trust_pool` file, CA files of a
`transport`, ...) are a different matter: Caddy reads those at every reload,
so a change of such a file takes effect at the next reload. Refer to regular
files only. If such a file cannot be read to its end at run time (for
example a named pipe), Caddy's reload does not finish: the panel reports
that reloading Caddy failed, and the change takes effect after a restart of
the app (whose check then refuses the snippets). If Caddy refuses
the configuration with the snippets while the app applies a change - say
the key file of a `tls` line was removed - the app drops the
snippets and reloads with its own configuration, so that the change (for
example a revocation) takes effect: the panel says so next to the change,
the card **Custom Caddy configuration** turns red with Caddy's message and a
Home Assistant notification appears; the snippets are read again at the next
start. A file counts when it is a regular file (not a symbolic link), at
most 256 KiB, UTF-8 text and not blank; anything else is ignored (the log
and the card say why). `lan.caddy` counts only while the local-network port
is on. Windows line endings and a UTF-8 byte-order mark are fine. A file may
import a snippet by its name (`import mtls`), but no other file. The app
writes a `README.txt` into the folder at every start.

**All or nothing, never down because of a snippet.** Caddy validates the
configuration with the files, and the app checks that its own sites came
out as it wrote them: its routes for the domain are unchanged except for
your directives at their place, no other site answers the app's domain
(also not with a path, a port or without a host name), the TLS settings for
the domain, `admin`, `storage`, the app's logs and listeners are
unchanged, `strict_sni_host` stays on, and - while a header key is set - a
log you add drops request headers as well. If either check fails, **none**
of the four files is used: the app starts with its own configuration, the
log shows a warning block with the reason, the card **Custom Caddy
configuration** turns red and a Home Assistant notification appears. A check
that does not finish within 60 seconds - Caddy waits for a file a snippet
refers to that cannot be read to its end, for example a named pipe - counts
as a rejection.
**Do not rely on a snippet for a restriction without checking the card after
the restart.**

What is refused (all four files are then dropped):

- a site on another port than 80, 443 or (while it is on) 4443, or with
  `bind` - inside the container other ports belong to the app (2019:
  Caddy's admin interface, which the app uses to apply revocations; 8099:
  the web interface), and the app publishes no other port;
- a second site for the app's own host name (also with a path or a port),
  a site without a host name, and a wildcard site that covers the app's
  name (`*.example.com` while the domain is `home.example.com`);
- changes to the app's TLS and certificate settings - global options
  such as `key_type`, `ocsp_stapling`, `cert_issuer`, `acme_ca`,
  `default_sni`, switching `strict_sni_host` off -, to `admin`, `storage`,
  `grace_period` and the app's logs (a log of your own is fine, also one
  that includes the access logs; while a header key is set it must drop
  request headers: `format filter { ...; request>headers delete }`);
- a certificate of a site of yours that covers the app's domain (`tls
  <certificate> <key>`), a certificate file given by a relative path or that
  is not a regular file, and certificates loaded from a folder or from
  Caddy's storage, which the app cannot check;
- imports of files, and files that are not UTF-8 text.

Give every file a snippet refers to by its **absolute path** (for example
`/config/caddy/printer.crt` - the app's configuration folder is `/config`
in here - or a file in Home Assistant's `/ssl` folder): a relative path
is resolved in a directory of the app's own that holds none of your
files. For the same reason give `file_server` a `root` - without one it
serves that directory, which holds the app's own start script.

A snippet runs with Caddy's rights: whatever Caddy can read - the app's
files, its environment with the DNS credentials - a snippet can put into a
response (for example with a placeholder). Do not paste snippets you do not
understand.

Example - a response header on the public site (`site.caddy`):

```caddyfile
header Strict-Transport-Security "max-age=31536000"
```

Example - another device in your network, reachable from outside with a
client certificate (`sites.caddy`; the name needs a certificate of its own,
so it must resolve to your public address like the app's domain, or use
`acme_dns_provider`):

```caddyfile
printer.home.example.com {
	import mtls
	reverse_proxy 192.0.2.50:80
}
```

## Downloading Client Certificates

### Method 1: Web Interface (Recommended)

1. Open the app's web UI (**Open Web UI** on the app's page, **Visit** on
   the integration's service page, or the sidebar entry **Caddy mTLS**
   while **Show in sidebar** is on; admin only)
2. Click the download button for each client certificate
3. Click **Password of the .p12 bundle** on the same card for the bundle's
   password (see [Bundle passwords](#bundle-passwords-since-310))

> The download links are served through Home Assistant Ingress and require an
> authenticated admin session. There are intentionally no QR codes: a QR
> scanned from another device would land on a session-less request and be
> rejected.

### Method 2: File Access

At every start (with mTLS on) the app copies these files into the `certs`
folder of its own configuration folder in Home Assistant:

- `mTLS-CA.crt` - the CA certificate,
- `mTLS-CA.crl` - the certificate revocation list,
- `mTLS-client-<name>.p12` - the bundle of each **active** client.

The bundles' passwords are not copied: the web interface shows each on its
client's card.

The folder is `<app ID>/certs/` in Home Assistant's app configuration
folders. The app ID ends in `_caddy_mtls` and starts with a hash of the
exact repository address you added: `fdbe5e59_caddy_mtls` for
`https://github.com/LinumIQ/ha-caddy-mtls` (an address with a trailing `/`
or `.git` gives another one; versions up to 2.3.0 from
`https://github.com/LinumIQ/ha-apps` had `2644ca2c_caddy_mtls`),
`local_caddy_mtls` for a local copy in the `local_apps` (formerly `addons`)
folder. **The web interface shows the exact folder** under **Client
certificates**.

Depending on the app and its version, the parent folder appears as
`app_configs` or under its earlier name `addon_configs`; the content is the
same:

- **Samba share** app: from version 12.10.0 the shares `app_configs` and
  (still) `addon_configs`, folder `<slug>/certs/`; before 12.10.0 only the
  share `addon_configs`;
- **Terminal & SSH** app: from version 10.5.0 `/app_configs/<slug>/certs/`,
  before that `/addon_configs/<slug>/certs/`;
- **File editor** app: from version 6.1.0 `/app_configs/<slug>/certs/`,
  before that `/addon_configs/<slug>/certs/` - in both cases only with its
  option `enforce_basepath: false`;
- **Advanced SSH & Web Terminal** (community app):
  `/addon_configs/<slug>/certs/`.

The copy is refreshed only when the app starts: a client you create,
regenerate or revoke in the web interface, and a regenerated CA, show up there
after the next restart. With mTLS off the app neither copies nor removes
anything there. Since 2.3.0 the bundle of a client that is no longer
active is removed from the folder at the start (before, it stayed there).
The copies are for download only: deleting them revokes nothing.

## Installing Client Certificates

Each bundle has a password of its own: the web interface shows it on the
client's card under **Client certificates** (click **Password of the .p12
bundle**). Enter it with its hyphens where a step below asks for the
bundle's password.

### iOS / iPadOS

1. Download the .p12 file (tap download link)
2. Go to **Settings → Profile Downloaded**
3. Tap **Install** and enter your device passcode
4. Enter the bundle's password when prompted
5. Go to **Settings → General → About → Certificate Trust Settings**
6. Enable full trust for the CA certificate

### Android

1. Download the .p12 file
2. Go to **Settings → Security → Encryption & credentials**
3. Tap **Install a certificate → VPN & app user certificate**
4. Select the downloaded .p12 file
5. Enter the bundle's password
6. Name the certificate and tap OK

### Windows

1. Download the .p12 file
2. Double-click the file to open the Certificate Import Wizard
3. Select **Current User** and click Next
4. Click Next to confirm the file path
5. Enter the bundle's password
6. Select **Automatically select the certificate store**
7. Click Finish

### macOS

1. Download the .p12 file
2. Double-click to open in Keychain Access
3. Select **login** keychain
4. Enter the bundle's password when prompted
5. The certificate will be added to your keychain

### Linux (Firefox)

1. Download the .p12 file
2. Open Firefox and go to **Settings → Privacy & Security → Certificates**
3. Click **View Certificates → Your Certificates** tab
4. Click **Import** and select the .p12 file
5. Enter the bundle's password

### Linux (Chrome/Chromium)

1. Download the .p12 file
2. Go to **Settings → Privacy and security → Security → Manage certificates**
3. Click **Import** and select the .p12 file
4. Enter the bundle's password

## Public certificate status (since 2.0.1)

The first card of the web interface shows the state of the server
certificate that Caddy gets from Let's Encrypt for your `domain` (the one
browsers see; not the mTLS client certificates). It reloads itself every
30 seconds:

- **Valid** (green): issuer, expiry date and days left, and whether Caddy
  serves this certificate on port 443 right now. Caddy renews it
  automatically.
- **Requesting** (blue): the app has just started and Caddy is asking
  Let's Encrypt for a certificate - usually less than a minute.
- **Missing** (red): no certificate yet (or the stored one expired) -
  `<domain>` is not reachable over HTTPS. The card shows Let's Encrypt's
  last error with its time (for example `connection: 203.0.113.7: Fetching
  http://<domain>/.well-known/acme-challenge/...: Connection refused` when
  the router does not forward port 80 yet), the result of each challenge
  type, and a checklist with **this app's real host ports**: the router
  forwards external TCP 80 to `<HA host>:8080` and TCP 443 to
  `<HA host>:8443` (or the ports you set in the Network settings), the domain
  resolves to your public IP address, no other device answers on those
  ports, Home Assistant itself does not use host ports 80/443 if you gave
  them to the app, and the connection has a public IPv4 address (no
  carrier-grade NAT / DS-Lite). Caddy retries on its own with growing delays
  (1, 2, 2, 5, 10 minutes, ...); **after fixing the forwarding, restart the
  app to retry immediately**.
- **Renewal failing** (yellow): the certificate is still valid, but Caddy
  could not renew it - the same error and checklist; fix it before the
  certificate expires.

While there is no certificate, the `cert-monitor` service checks every
minute (also during the first 30 minutes after every start) and, after two
minutes without a certificate, raises a Home Assistant notification **"Caddy
mTLS: no public certificate for `<domain>`"** with the last error and the
same checklist. It dismisses the notification as soon as the certificate
exists. The app log gets one line when the state changes, e.g. `No public
certificate for <domain> after 2 minutes - last error: ...` and later
`Public certificate for <domain>: Let's Encrypt (E7), valid until ...`.

Sources: the certificate in Caddy's storage
(`/data/caddy/certificates/<issuer>/<domain>/<domain>.crt`) and Caddy's
certificate events, which it also writes to `/data/caddy/log/acme.log` (JSON,
readable only inside the app, rotated at 1 MB). Only events since the
current start count.

## Status endpoint and discovery (since 3.0.0)

The companion integration **Caddy mTLS Proxy** (in the same repository; see
[Installation](#installation)) reads the app's state from a small status
endpoint of the app. Without the integration nothing uses it, and the app
works exactly as before; the sensors and notifications of
[Expiration Notifications](#expiration-notifications) and
[Public certificate status](#public-certificate-status-since-201) stay as
they are.

**What it exposes.** `GET /integration/v1/status` on the port of the web
interface (8099). The port is not published on the host: only Home
Assistant and other apps (those on Home Assistant's internal network and
those on the host network) can connect to it at all. The answer is a JSON document (`Cache-Control:
no-store`):

```json
{
  "api": 1,
  "app": "caddy_mtls",
  "domain": "home.example.com",
  "mtls_enabled": true,
  "public_certificate": {"state": "ok", "not_after": "2027-03-01T12:00:00+00:00", "issuer": "Let's Encrypt (R12)"},
  "ca": {"not_after": "2036-11-27T10:00:00+00:00"},
  "clients": {"active": 2, "revoked": 1, "next_expiry": "2027-11-27T10:00:00+00:00"},
  "upstream": {"state": "accepted"},
  "problem": false,
  "messages": []
}
```

- `public_certificate.state` is the state of the card **Public certificate**
  (`ok`, `renewal_failing`, `missing`, `pending`, `unknown`), from the
  certificate in Caddy's storage and Caddy's certificate log - the endpoint
  never probes port 443 itself. `not_after` and `issuer` are `null` without a
  certificate.
- `ca.not_after`: when the client CA expires. `clients`: how many client
  certificates are active and revoked, and when the first active one
  expires (no names).
- `upstream.state` is the state of the card **Home Assistant connection**
  (resp. **Upstream connection**): `accepted`, `strip`, `broken`, `never`,
  `unreachable`, `reload_failed`, `too_slow`, `unknown`.
- `problem` is `true` in the cases the app raises a Home Assistant
  notification for, plus an unreachable upstream: no valid public
  certificate (`missing`), every request answered 400 (`broken`), the
  upstream unreachable, a forwarding mode Caddy could not apply, visitor
  addresses hidden because Home Assistant stopped trusting the app, custom
  Caddyfile snippets rejected. `messages` explains each in one short
  sentence (at most 5, each at most 200 characters). A failing renewal of a
  certificate that is still valid is not a problem (the card is yellow).
- Times are ISO 8601 in UTC. New keys may be added; `api` changes only for
  an incompatible change.

**What it never contains.** No password, key or token, no e-mail address,
no client names, nothing from an option of type password and no error text
of Caddy, the ACME server or a custom snippet (such texts can quote a key or
the e-mail address): only states, counts, dates, the domain and short texts
written by the app.

**Who can read it.** Only Home Assistant Core, and only with the app's
integration token:

- The request must come from Home Assistant Core's address on the internal
  network, `172.30.32.1` (Core runs on the host network and reaches the apps
  through that gateway address). The address is the one of the TCP
  connection, never one named in a header: the web interface's server
  ignores `X-Forwarded-For`, `Forwarded` and `X-Real-IP`. The ingress proxy that serves the web
  interface and the apps on the internal network get `403`. Apps that run
  on the host network connect from the same address as Core and pass this
  check: the token is what tells Core apart. The other way round, that
  address gets nothing of the web interface (`403`) but its health check,
  `/_health` (also as `//_health`), which answers `200` `ok` to every
  address.
- It must carry `Authorization: Bearer <token>`, compared in constant time;
  without it or with another token: `401`. Other paths below
  `/integration/` answer `404`, other methods than GET and HEAD `405`.
- Each refusal is one line in the app log (method, path, peer and status;
  never a header value). The exception is `503` (no token, see below): the
  integration asks every 30 seconds, so it is logged at most once an hour.
- Paths are judged as the router sees them (repeated leading slashes
  collapsed), and the status route itself answers only a request that
  passed these checks.

**The token.** At its first start the app creates a random token (32 bytes,
URL-safe text) in its private storage, `/data/integration_token` (mode
0600). It stays the same across restarts and updates, is part of the app's
backups (a restored app still answers the Home Assistant it belongs to), is
never logged and never shown in the web interface. Only if the file is
empty or damaged, larger than 1 KiB or not a regular file of its own (a
symbolic link is never followed, a FIFO never read, a file with a second
hard link never used) does the app create a new one in its place (one
warning line; the file a link leads to stays as it is). If the file cannot be written, or a folder has
that name, the integration API answers `503` and the rest of the app works
as before.

**Discovery.** When its web interface is up, the app announces itself to
the Supervisor for the integration `caddy_mtls`: its host name on the
internal network (`fdbe5e59-caddy-mtls`), port 8099, the token and the API
version (`discovery: [caddy_mtls]` in the app's configuration). The
Supervisor passes such messages only to Home Assistant Core - other apps
cannot read them -, keeps them across restarts, passes a message on again
when it changed and after each start of the app (Supervisor 2026.11.0 or
newer), and removes it when the app is uninstalled. The integration finds
the app and its token this way; nothing has to be typed in. The
announcement runs in the background and is repeated with a growing pause
until the Supervisor takes it (one log line on success, one per failed
attempt, never with the token). Without the integration, Core has no
integration to pass the message to and logs an error each time it gets the
message - at its own start and after each start of the app (see
[Troubleshooting](#cannot-find-integration-caddy_mtls-in-home-assistants-log));
the app is not affected.

## Web Certificate Manager

The ingress panel exposes a dashboard with the following capabilities
(Home Assistant opens it for administrators only, and the app answers only
the Supervisor's ingress proxy, `172.30.32.2` - nothing else from the
networks and nothing inside the app's own container, `127.0.0.1`, where
every request Caddy proxies arrives: a site routed back to the web
interface gets `403`. Only the health check `/_health` answers every
address. See `ALLOWED_INGRESS_IPS` in
[Running outside Home Assistant](#running-outside-home-assistant-tests)):

- **Public certificate** - the card described in
  [Public certificate status](#public-certificate-status-since-201).
- **Home Assistant connection** (since 2.2.0) - whether Home Assistant
  accepts this app as a reverse proxy and sees each visitor's address,
  or sees every visitor as the app (and what that means), or answers
  every request `400: Bad Request` (red, also a Home Assistant
  notification), or does not answer at all; with the steps to change it and
  **Check again**. See
  [Home Assistant Core Configuration](#home-assistant-core-configuration).
- **Local network** (since 2.2.0) - the local-network port: on (with its
  URL) or off (with the steps to turn it on).
- **Header authentication** (since 2.3.0) - off (what it is for, how to turn
  it on) or on (the header's name, the key's length - never the key - and
  what it means); both with **Suggest a key**, which creates a key in your
  browser. See [Header authentication](#header-authentication-since-230).
- **Custom Caddy configuration** (since 2.3.0) - shown only when custom
  files exist: in use (the files, the folder), or not in use (red, with
  Caddy's or the integrity check's message and what to do - also when a
  reload dropped them), and ignored entries. See
  [Custom Caddyfile snippets](#custom-caddyfile-snippets-since-230).

- **Add a client** - issues a new client certificate (its bundle with a
  password of its own), adds it to the active allowlist and reloads Caddy
  in-place. A name has 1-64 characters (letters, digits, `.`, `_`, `-`) and
  does not start with a dot - the same rule as for `client_names`. A name
  that already exists (also a revoked one) is rejected with an error
  message.
- **Revoke a client** - revokes the cert in the CA database, regenerates
  the CRL, removes the client from the active allowlist and reloads
  Caddy. Subsequent handshakes from that client are rejected.
- **Regenerate a client** - revokes the old serial (it remains in the
  CRL) and issues a fresh certificate under the same name, in a new bundle
  with a new password.
- **Regenerate the CA** - destructive: a new CA, new certificates for the
  active clients (new bundles with new passwords); every existing client
  bundle stops working. Revoked clients stay revoked (they stay in the list
  as history and are not re-issued). Requires you to type `REGENERATE-CA`
  in the confirmation field; any other value is rejected with an error
  message.
- **Downloads** - CA certificate, CRL and per-client `.p12` bundles.
- **Bundle passwords** (since 3.1.0) - on each active client's card, shown
  after a click on **Password of the .p12 bundle**. See
  [Bundle passwords](#bundle-passwords-since-310).

## Adding New Users

The recommended path is the Web Certificate Manager (above): no restart is
needed. The `client_names` option works as well - at every start, the
app issues a certificate for each listed name it does not know yet:

1. Go to the app configuration
2. Add new names to the `client_names` list
3. Restart the app
4. Download the new certificates from the web interface (each client's card
   shows its bundle's password)

Names have 1-64 characters (letters, digits, `.`, `_`, `-`) and do not
start with a dot; Supervisor refuses the configuration otherwise. The
option never revokes anything: removing a name keeps its certificate valid
(use **Revoke** in the panel), and a listed name whose client was revoked
is skipped with a warning in the log - a revoked name is never issued
again, so pick a new name for a replacement device.

## Bundle passwords (since 3.1.0)

<a id="changing-the-certificate-password"></a>

Every client's `.p12` bundle has a password of its own. The app makes it
together with the bundle whenever it issues a certificate - at the start for
a new name in `client_names`, and with **Create client**, **Regenerate** and
**Regenerate CA** in the web interface: a new certificate always comes with
a new password, never with one of an earlier bundle. A password has 20
characters in four groups of five, joined by hyphens (for example
`k7m2p-x9q4w-h3n8r-t5v6y`; the hyphens are part of it): lowercase letters
and digits without `i`, `l`, `o`, `0` and `1`, which are easy to mix up,
drawn from the kernel's random source (about 99 bits).

- **Where you see it:** in the web interface under **Client certificates**,
  on the client's card - click **Password of the .p12 bundle**. A click on
  the password selects all of it; **Copy** appears only when Home Assistant
  is opened over HTTPS (browsers let a page copy only there). Revoked clients
  show none. Give each user the password of their own bundle, by another way
  than the bundle itself: whoever has both can use the certificate.
- **Where it is kept:** beside the bundle in the app's private storage,
  `/data/certs/mTLS-client-<name>.p12.password` (mode 0600), and nowhere
  else: it is not copied to the `certs` folder of the app's configuration
  folder (see [Method 2: File Access](#method-2-file-access)) and never
  written to the log, a URL, a notification or the integration's status
  document. The web interface's page is sent with `Cache-Control: no-store`,
  so that the browser keeps no copy of it. The app's backups contain its
  private storage: a backup holds the bundles together with their
  passwords - keep it as safe as the bundles.
- **At every start** the app checks that each active client's bundle opens
  with its password. A bundle that is missing or does not open is exported
  again from the client's key and certificate with the same password; a
  bundle without a usable password file gets a new password. Each repair is
  one line in the log, without the password. The key and the certificate
  never change here, so devices that imported the bundle keep working. If
  the key or the certificate is missing, a warning says so: use
  **Regenerate** for that client.

### After the update from 3.0.x or earlier

Up to 3.0.x one option, `client_cert_password` (default `LinumIQ`),
protected all bundles. 3.1.0 no longer has it. At its first start every
active client's bundle gets a password of its own, with one line per client
in the log (`The .p12 bundle of client '<name>' now has a password of its
own: ...`).

- Devices that imported a bundle keep working and need nothing: the
  certificates and keys stay the same.
- A bundle downloaded before the update still opens with the old password.
  If such a copy may have reached someone else, use **Regenerate** for that
  client: it issues a new certificate and revokes the old one. For a new
  device, download the bundle again and use the password on the client's
  card; with mTLS on, the copies in the `certs` folder are replaced at the
  start as well.
- The bundles of revoked clients stay as they were; their certificates are
  revoked, whatever the password.
- A saved value of `client_cert_password` is ignored: the Supervisor no
  longer passes it to the app. Until you save the configuration again, the
  Supervisor logs a warning at every start of the app and about once a day
  (**Settings > System > Logs**, Supervisor: `Option 'client_cert_password'
  does not exist in the schema for Caddy mTLS Proxy (fdbe5e59_caddy_mtls)`),
  and the configuration's YAML view (**Edit in YAML**) still shows the
  value. Saving the configuration once removes it, and the warning stops
  (to do it now: delete its line in **Edit in YAML**, then **Save**).

## Certificate Revocation

### Revoking a single client (recommended)

Use the **Revoke** button in the Web Certificate Manager. The client is
removed from the allowlist of accepted certificates and Caddy is reloaded
immediately, so its next connection is refused; its serial is added to the
CRL served at `http://<your-domain>/mTLS-CA.crl`.

### Revoking all client certificates

If you have lost control of the CA itself (e.g. compromised key), use
**Regenerate CA** in the Web Certificate Manager (typed confirmation
required). This creates a new CA, invalidates every existing client
bundle and issues new certificates for the **active** clients - download
and distribute them again. Revoked clients stay revoked; revoke the clients
you want to drop for good before regenerating the CA.

Deleting files in the app's `certs` folder (`app_configs/<slug>/certs/`,
in some apps `addon_configs/<slug>/certs/`) or removing names from
`client_names` revokes nothing: that folder only holds copies for download.

## Expiration Notifications

When the app starts, a `cert-monitor` long-run service publishes a
sensor entity per certificate to Home Assistant via the Supervisor
proxy:

- `sensor.caddy_mtls_ca_expiry`
- `sensor.caddy_mtls_client_<slug>_expiry` for each active client

Home Assistant entity ids allow only lowercase letters, digits and single
underscores, so `<slug>` is the client name in lowercase with every run of
other characters replaced by `_` (no `_` at the start or end): `alice-phone`
and `Alice.Phone` become `alice_phone`, i.e.
`sensor.caddy_mtls_client_alice_phone_expiry`. If two clients end up with the
same slug, the one created later gets a short hash of its name appended
(`Alice.Phone` after `alice-phone`: `alice_phone_1dbb0f`). The friendly name
shows the client name as it is.

The sensor value is the number of days remaining until the certificate
expires (`unit_of_measurement: d`), with the exact `not_after` timestamp
in the attributes. Use these in automations / Lovelace cards.

Whenever a certificate's days-remaining first drops to or below one of
the `cert_expiry_warn_days` thresholds, a persistent notification is
raised in Home Assistant. Each (certificate, threshold) pair fires at
most once - rotating the certificate (which changes its serial) resets
the state.

`cert_expiry_warn_days` is optional. While it is not set, the thresholds
are 30, 14, 7 and 1 days; an empty list (`[]`) turns these notifications
off (the sensors stay). Options saved while `[30, 14, 7, 1]` was the
option's default in the app hold that list, which works the same.

To set it, use **Configure** on the integration
(**Settings > Devices & services > Caddy mTLS Proxy**, section **Logs and
certificate checks**: one number per row; emptied, the option is unset;
see [The integration's switches and Configure](#the-integrations-switches-and-configure)), or
the app's **Configuration** tab. That tab shows a list of numbers as one
number field (empty for a list of more than one number) and cannot set a
list with it: open the menu (three dots), **Edit in YAML**, and write the
list, for example:

```yaml
cert_expiry_warn_days:
  - 60
  - 14
  - 3
```

## Troubleshooting

### "400: Bad Request"

A bare page with `400: Bad Request` (after selecting the client certificate)
comes from Home Assistant, not from the app: Home Assistant received the
visitor's address from a proxy it does not trust. Open the app's web
interface: the card **Home Assistant connection** is red and says why -
`forwarded_headers: always`, or mTLS is off (then the app never hides the
visitor addresses). Let Home Assistant trust the app (see
[Passing the real visitor addresses on](#passing-the-real-visitor-addresses-on-recommended)),
or with mTLS on set `forwarded_headers` to `auto`. With mTLS off,
`forwarded_headers: never` is no way out - the app refuses to start with
it ([why](#what-the-app-does-option-forwarded_headers-since-220)). If the
card says **Change not applied**, Caddy could not be reloaded for a change of
the forwarding mode: the card shows the error and what Caddy still runs; the
app retries, and a restart of the app applies it as well. Up to 2.1.x
this was the answer to every request until Home Assistant trusted the
app; since 2.2.0 `forwarded_headers: auto` avoids it.

### No public certificate / "not reachable over HTTPS"

Open the app's web interface: the **Public certificate** card shows the
last error from Let's Encrypt and a checklist with the host ports to forward
(see [Public certificate status](#public-certificate-status-since-201)).
`connection` errors such as `Connection refused` or `Timeout during connect`
mean Let's Encrypt could not reach the app through the router; `dns`
errors mean the domain does not resolve to your public IP address. Restart
the app after fixing it - Caddy would otherwise wait for its next retry.

### The app shows "Start" although it is running / restarts by itself

Home Assistant offers **Stop** only while the app is in the state
`started`. It derives the state from Docker:

- `startup` right after every (re)start, until the first successful health
  check - the app page shows **Start** during this time. The health check
  probes Caddy's admin API and the web interface; during the first two
  minutes Docker runs it every 5 seconds, so this normally lasts 5 seconds.
- `started` after the first successful health check. A failing health check
  (since 2.0.1: 5 failures in a row, checked once a minute) leaves the state
  at `started`, but marks the app **unhealthy**.
- `stopped` (exit code 0) or `error` (any other exit code) when the
  container has ended.

So a page that switches between Start and Stop means that the app really
restarts. The usual reason is the **Watchdog** switch on the app's Info
page (with the integration also on its service page): the Supervisor
restarts an app that is unhealthy or has stopped on its own. Look at
**Settings > System > Logs > Supervisor** for lines such as

- `Watchdog found app Caddy mTLS Proxy is unhealthy, restarting...`
- `Watchdog found app Caddy mTLS Proxy is failed, restarting...` and
  `App Caddy mTLS Proxy exited with non-zero exit code 137` (a crash)
- `Watchdog found app Caddy mTLS Proxy is stopped, restarting...` (the
  container ended with exit code 0 without a stop request - up to 2.0.0 also
  after a Caddy crash)

(the wording of current Supervisor versions; older ones say "add-on" and,
for a crash, `exited with code 137`) and at the app log for the reason (a new
start begins with the base image's banner, which names the app and its
version). Since 2.0.1 a Caddy crash ends the app with
Caddy's exit code (128 + signal number when it was killed, e.g. 137), so
the Supervisor shows `error` instead of a normal stop; before, a crash looked
like a stop (exit code 0) and was restarted silently by the Watchdog.

### Stopping takes long or logs s6 warnings

A stop takes a few seconds: s6 stops Caddy (which gives open requests up to
10 seconds), the web interface and the monitor, then the init service. The
Supervisor waits up to 60 seconds (`timeout` in the app configuration)
before it kills the container. Warnings such as `finish script lifetime
reached maximum value` or `unable to stop service init-caddy: command exited
111` appeared on every stop up to 2.0.0 and are fixed in 2.0.1.

### The local-network port answers "403 Forbidden"

The port answers private addresses only. The message names the address the
app saw. A public address means the connection did not come from your
local network - or came over IPv6 with a public address: let the domain
resolve to the host's IPv4 address in your local DNS. "The address of
Docker" means Docker hid the real address (an IPv6 connection, or one from
the Home Assistant host itself): connect over IPv4 from another device.
Devices that come through a VPN (for example Tailscale, whose addresses
100.64.0.0/10 are not private, or a VPN app on the same host, whose
connections arrive under Docker's address) are refused as well: they use
the client-certificate address `https://<domain>/`.

### "403 Forbidden" with a header key set

The request had neither an active client certificate nor the header with
exactly the key. With `access_log: true`, the request's line says which
(field `auth`): `header absent` - the client sends no header of that name
(check its spelling in the client; the name's case does not matter);
`header present with a wrong value` - check for a blank or a line break
copied with the key; `certificate not in the active list` - restart the
app. A 403 only when an app renews its token or logs in: use a
long-lived access token (see [Example: a watch app](#example-a-watch-app)).
No log line at all, and the client reports a connection error: the TLS
connection itself failed. Reports in Garmin's developer forum say that some
watches' own TLS stack fails against ECDSA server certificates (Caddy's
default); the app does not change that - try the connection through the
phone (not tested by us).

### My custom snippet is ignored

The card **Custom Caddy configuration** and the log at the start say what
happened. File not listed: it is not in `app_configs/<slug>/caddy/` (in some
apps `addon_configs/<slug>/caddy/`), its
name is not exactly one of the four, or it was ignored (symbolic link,
larger than 256 KiB, blank, `lan.caddy` while the local-network port is off
- the reason is shown). Listed, red: it was rejected - the message says why,
and none of the files is in use; "Caddy could not reload with your custom
files while applying a change" means a file a snippet refers to (a
certificate or key, ...) broke after the start: fix it and restart the
app. Listed, green: it is in use - after a change, restart the app.

### "Connection refused" errors

- Ensure the external ports 80 and 443 are forwarded to the app's host
  ports - **8080 and 8443 by default** since 2.0.0 (the app log shows the
  published host ports on every start; see
  [Ports](#ports-8080-and-8443-on-the-host-since-200))
- After updating from 1.x: an installation whose Network settings were never
  customised now publishes 8080/8443 instead of 80/443 - adjust the port
  forwarding or set the host ports back in the app's **Network** settings
- Check that no other service is using these host ports
- Verify your domain points to the correct IP

### "Certificate not trusted" on clients

- Make sure you've installed the CA certificate (not just the client certificate)
- On iOS, enable full trust for the CA in Certificate Trust Settings
- On Android, you may need to enable the certificate in your browser settings

### Let's Encrypt rate limits

- Let's Encrypt has rate limits (50 certificates per domain per week)
- If you hit limits, wait before requesting new certificates
- Use staging environment for testing (not currently exposed in this app)

### DNS-01 challenge failures

- Verify your API token has the correct permissions
- Check that the domain is managed by the selected DNS provider
- Wait a few minutes for DNS propagation

### The integration's setup stopped before it finished

The app is installed but does not run, or **Settings > Devices & services**
does not list Caddy mTLS Proxy, or lists it only as discovered: the setup's
dialog was closed, or the browser lost its connection to Home Assistant (a
closed tab, a phone that went to sleep), before the setup had finished
(while the app was downloading, while the form for the domain and the
e-mail address was open, or while the app was starting). Home Assistant
takes a setup to its next step only while its dialog is open: a download or
a start that is under way still finishes, but what follows it does not
happen (after the download nothing asks for the two options or starts the
app, and nothing adds the service).

Close the old dialog first if it is still open somewhere (on another
device, or one that still shows the download), then start the setup again:
**Set up** on the integration's page in the Marketplace, **Add** where Home
Assistant shows Caddy mTLS Proxy as discovered, or **Settings > Devices &
services > Add integration > Caddy mTLS Proxy**. It continues from the
state the app is in: while the download still runs it asks you to confirm
again and then waits for it, it asks for the two options if they are empty
and starts an installed app, and it adds a running app as soon as the app
has announced itself (it waits up to a minute for that).

### "Cannot find integration caddy_mtls" in Home Assistant's log

Home Assistant writes this error, often followed by
`Error doing job: Task exception was never retrieved` for the same cause
(`UnknownHandler`, from `IntegrationNotFound`), when the app is installed
and its integration is not: the app announces its status endpoint for the
integration (see
[Status endpoint and discovery](#status-endpoint-and-discovery-since-300)),
and nothing is there to take the announcement. Home Assistant logs this
each time it starts while the app runs, and each time the app starts while
Home Assistant runs. It does no harm: nothing is set up or left behind, and
the app works without the integration. It stops once the integration is
installed (see [Installation](#installation)).

## Running outside Home Assistant (tests)

The image can be started without Supervisor (this is what the smoke tests in
`tests/` do):

- Supervisor normally provides `/data/options.json` and the Supervisor API.
  Outside it, copy an `options.json` into `/data` **and** into bashio's cache
  `/tmp/.bashio/addons.self.options.config.cache` (bashio reads the options
  from there instead of asking the API). Without a Supervisor token the
  app logs `Host ports: unknown (no Supervisor API)` and the expiry
  monitor publishes nothing.
- `ACME_CA_URL` (environment variable, test-only - Supervisor offers no way to
  set it): replaces the ACME directories of Let's Encrypt and ZeroSSL, as the
  global `acme_ca` option and, with a DNS provider, as the site's `ca`. The
  smoke tests point it at a closed local port (`http://127.0.0.1:9/directory`)
  so that no request leaves the container; it is also useful with a local
  test CA such as Pebble. Only plain `http(s)://` URLs are accepted.
- `ALLOWED_INGRESS_IPS` (environment variable, test-only, default
  `172.30.32.2`; comma-separated addresses): the client addresses the
  certificate manager panel answers. Until 2.3.0 the default also held
  `127.0.0.1`; since 3.0.0 the container's own loopback address is refused
  (every request Caddy proxies arrives from it), and the smoke tests, which
  play the ingress proxy from inside the container, set
  `ALLOWED_INGRESS_IPS=127.0.0.1`. `/_health` answers every address.
- `INTEGRATION_CLIENTS` (environment variable, test-only, default
  `172.30.32.1`; comma-separated addresses or networks, empty = nobody):
  the peers the integration API answers (see
  [Status endpoint and discovery](#status-endpoint-and-discovery-since-300)).
  A peer in this list never reaches the panel, even if
  `ALLOWED_INGRESS_IPS` lists it too. `INTEGRATION_TOKEN_FILE` (default
  `/data/integration_token`) moves the token file. Without
  `SUPERVISOR_TOKEN` the app is not announced for discovery.
- `SUPERVISOR_URL` (environment variable, test-only, default
  `http://supervisor`): where the `cert-monitor` sends sensors and
  notifications, and the web interface its discovery message (the
  announcement takes only an `http://` or `https://` URL, follows no
  redirect and logs one line per failed attempt); with `SUPERVISOR_TOKEN`
  the smoke tests point it at a fake Supervisor inside the container
  (`tests/fake-supervisor.py`).
  `CERT_MONITOR_PUBLIC_CERT_GRACE_SECONDS` (default 120) and
  `CERT_MONITOR_FAST_INTERVAL_SECONDS` (default 60) shorten the public
  certificate notification's delay and check interval for the tests.
- `CADDY_MTLS_CUSTOM_RETRY_SECONDS` (default 60; test-only): how often the
  monitor retries the notification about rejected custom snippets (or its
  dismissal) until the Supervisor took it.
- `CADDY_MTLS_UPSTREAM_CONTROL_SECONDS` (default 12),
  `CADDY_MTLS_UPSTREAM_TEST_SECONDS` (default 60) and
  `CADDY_MTLS_UPSTREAM_FAST_SECONDS` (default 2.5) (environment variables,
  test-only): how often the monitor watches Home Assistant (a request without
  forwarding headers, which Home Assistant does not log), how often it
  repeats the test request while Home Assistant trusts the app under
  `forwarded_headers: auto`, and how often it watches while nothing has been
  decided and Home Assistant does not answer.
- Without the Supervisor API the app reaches `homeassistant:8123`
  (`upstream_port` unset) only where a host of that name exists; the tests
  set `upstream_host`/`upstream_port` or provide the name.

Tests (all but the unit tests need docker; run them against an image built
from this directory):

```sh
# in a checkout of https://github.com/LinumIQ/ha-caddy-mtls
docker build --build-arg BUILD_ARCH=amd64 --build-arg BUILD_VERSION=dev \
    -t caddy-mtls-test caddy-mtls
caddy-mtls/tests/smoke.sh caddy-mtls-test
caddy-mtls/tests/apparmor-smoke.sh caddy-mtls-test caddy-mtls/apparmor.txt
python3 -m unittest discover -s caddy-mtls/tests/unit -v
# not in CI (pulls Home Assistant Core, about 2 GB; about 10 minutes); the
# optional old image is a 2.1.x of the old repository LinumIQ/ha-apps:
caddy-mtls/tests/real-core.sh caddy-mtls-test [ghcr.io/linumiq/amd64-addon-caddy-mtls:2.1.3]
```

The build arguments are optional (`BUILD_FROM` defaults to the base image
the Dockerfile names; `BUILD_ARCH` and `BUILD_VERSION` only fill labels).
The unit tests of the web interface (`test_ui.py`), of the integration
API's wiring (`test_integration.py`) and of the bundle passwords' panel
side (`test_bundle_passwords.py`) need the panel's dependencies
(`pip install --require-hashes --only-binary=:all: -r
caddy-mtls/requirements.txt`); without them they are skipped. For
`test_integration.py` and `test_bundle_passwords.py`,
`CADDY_MTLS_TESTS_REQUIRE_PANEL=1` turns a missing dependency into a
failure instead. `test_bundle_passwords.py` also runs the app's shell
helpers: it needs bash, jq, flock and openssl with its legacy provider
(skipped with "... not installed" otherwise).

- `tests/smoke.sh <image>` boots the image several times with
  `--network none` (no external traffic): the panel, the CA and client
  certificates, real mTLS handshakes before and after adding, revoking and
  regenerating clients (also without the CA database's copy or the `.crt`),
  "Regenerate CA", the bundle passwords (one file per bundle, 0600, new with
  every certificate, the bundle opens with it and not with `LinumIQ`, shown
  on the client's card of a page sent with `no-store`, in no log line and not
  in the integration's status document), the CRL, the plain-HTTP site, two
  restarts as Supervisor does them (a new container with the previous
  `/data`: new and invalid `client_names`, bundles as 3.0.1 left them - one
  shared password, no password files - that get a password of their own
  once, also in the `certs` copies, keys and certificates unchanged),
  `mtls_enabled: false`,
  one start per DNS provider (dummy tokens; the rendered `dns` directive must
  pass `caddy validate` and Caddy must run with it), the log hygiene (no
  access log by default, silent health probes, `access_log: true`), the
  "Public certificate" card in all states and its notification at a fake
  Supervisor, clean stops (< 10 s, exit code 0, no s6 warnings) and a Caddy
  crash (the app ends with exit code 137). For `forwarded_headers` it
  runs a fake Home Assistant (`tests/fake-upstream.py`: refuses
  `X-Forwarded-For` with `400: Bad Request` unless told to trust the proxy,
  echoes the request headers otherwise) in a container whose network
  namespace the app shares: the start probe, the headers that arrive in
  each mode (spoofed client headers included), the switch at run time in
  both directions (after a "restart" of the fake and by the periodic test),
  the number of refused requests (= Home Assistant log lines) per phase,
  "Check again", the card in every state, both notifications, a failed
  reload (red card, what Caddy really runs, one ERROR line, the repair), the
  last known mode while the upstream is down, `always`, `never` and `auto`
  without mTLS, `never` without mTLS refused at the start, the texts for an
  upstream that is not Home Assistant. Header authentication (2.3.0, group
  `auth`): the gate on HTTP/1.1 and HTTP/2 (no key, wrong and similar
  values, the key, certificates, the header twice, trailing blanks,
  websocket upgrades), the header never reaching the upstream, the key file
  emptied or removed at run time (refuses everybody without a certificate),
  revocation in the handshake also with the key, the list of active
  certificates regenerated before every reload (and what a stale list does),
  a forwarding-mode switch, the key in no log, file, process or panel page
  at `access_log: true`, `log_level: debug` and `trace`, mTLS off, refused
  starts. Custom snippets (group `custom`): harmless files of all four kinds
  (each takes effect; `site.caddy` only after the gate), a broken file
  (all dropped, the app starts, card, notification), ignored entries
  (symbolic link, oversized file, FIFO, blank file), the break-outs and
  other changes of the app's own sites (all rejected; requests without
  certificate and key still get 403), global options that lose to the
  app's own, files edited after the start, `import mtls` without mTLS.
  `SMOKE_ONLY="auth custom"` runs only the named groups (`main`, `no-mtls`,
  `access-log`, `acme`, `fwd`, `lan`, `dns`, `bad`, `auth`, `custom`);
  `SMOKE_FIXTURES_DIR` collects the configurations Caddy built for the
  integrity check (the unit tests' fixtures).
  Prints PASS/FAIL per check; exit 0 = all passed, 1 = a check failed,
  2 = usage error.
- `tests/apparmor-smoke.sh <image> <apparmor.txt>` (needs root or sudo and an
  AppArmor kernel) loads the profile in enforce mode, boots the image under
  it with a header key and a custom file, adds and revokes a client, shows
  the "Public certificate" card, raises and dismisses the notification at a
  fake Supervisor, makes the bundle passwords (at the start and in the
  panel) and shows them, restarts it with a new client name and bundles to
  repair (one without its password file, one missing, a stale temporary
  file), sends requests through the header-authentication gate and fails on
  any AppArmor denial (kernel log and, if auditd runs, the audit log).
- `tests/unit/` (standard library only, also run by CI): the expiry
  monitor's entity ids and notification thresholds, the public certificate
  state (Caddy's log events, storage, checklist) and the notification's
  state machine with a mocked Supervisor; the forwarding headers
  (`upstream.py`: the probe's classification against a fake Home Assistant
  on 127.0.0.1, the decision for every combination of option, mTLS and the
  last result, the snippet, the state file, the trusted-proxy suggestion,
  the monitor's cadence and noise rules over a simulated day, the
  notification); header authentication (`headerauth.py`: the option rules,
  the key file, scrubbing; `caddyctl.py`: the fingerprint list derived from
  the active folder - never the hash of an empty certificate - and the
  reload that regenerates it first); the custom snippets (`customconf.py`:
  which files count, the import rule, Caddy's messages, the integrity check
  against configurations Caddy built, `fixtures/customconf/`); the bundle
  passwords (`test_bundle_passwords.py`: `cert-helpers.sh` in init-caddy's
  shell options - the generator's format, alphabet and even use of the
  random bytes, the issuance, the repair at the start in every case, the
  files' names -, the card, the routes and logs of the real panel); the
  panel's templates (with Jinja2, inside the image).
- `tests/real-core.sh <image> [<2.1.x image>]` (not in CI) runs Home
  Assistant Core 2026.11.3 on an `--internal` Docker network as
  `homeassistant:8123`, onboards a test user and checks against it: 2.1.x
  answered `400: Bad Request`; `always` is red with a notification; `auto`
  loads the page through the mTLS port with the app's address in Core's
  log; an `http:` block in `configuration.yaml` is ignored by Core (repair
  "yaml_still_present_after_migration"); the reverse-proxy settings set
  through Core's own API (what **Settings > System > Network > HTTP server**
  does) make the running app switch to passing addresses on, with the
  client's real address in Core's log; removing them switches back; the
  websocket (`/api/websocket`) works through the proxy in both modes. With
  the monitor's default intervals: the first start with Core down (the
  switch within 5 s of Core's first answer, no "addresses hidden"
  notification), a Core restart right after the app's start, trust
  removed while passing addresses on (noticed within one control interval,
  the "addresses hidden" notification), Core paused
  for 15 s (nothing happens) and for 40 s (unreachable, no 502 claim). With
  a header key (2.3.0): the page, the API and the websocket of the real Core
  with the key and no client certificate, 403 without it. It counts the
  lines that each phase writes into Core's log.
  `REALCORE_PREFIX`, `REALCORE_SUBNET` and `REALCORE_EVIDENCE` set the name
  prefix, the test network and a directory for the logs.

## Maintainers: Python dependencies

`requirements.in` lists the panel's direct dependencies (with the security
minimums); `requirements.txt` is generated from it with hashes by
`pip-compile` in the image's Python version - the command is in the header of
`requirements.in`. The image installs it into a virtualenv
(`/usr/lib/cert-mgr/.venv`) with `pip --require-hashes --only-binary=:all:`;
the build fails if a downloaded wheel does not match its hash. Alpine's
`py3-*` packages are not used (Alpine 3.24's `py3-starlette` 1.1.0 is below
the 1.3.1 security minimum).

## Logs

View app logs in Home Assistant:

1. Go to **Settings → Apps → Caddy mTLS Proxy**
2. Click the **Log** tab

What the log shows with the default `log_level: info` (since 2.0.1):

- the start-up (options, certificates, the published host ports), Caddy's
  messages including every certificate event (obtaining, renewing, errors),
  warnings and errors, and one line per change of the public certificate
  state;
- **not** every request: Caddy's access log (`handled request`, about
  1.5 KB per request - opening the Home Assistant frontend through the proxy
  makes several hundred) is off unless `access_log: true`; the health checks
  (Caddy's admin API, the web interface) and the web interface's own
  requests are not logged; `openssl` no longer prints each issued client
  certificate.

`log_level: debug` (or `trace`) turns all of these on again, including the
access logs.

While a header key is set (since 2.3.0), no log line contains request
headers; each access-log line says instead how the request was let in or why
it was refused (field `auth`, see
[Header authentication](#header-authentication-since-230)).

## Support

For issues and feature requests, please visit:
https://github.com/LinumIQ/ha-caddy-mtls/issues
