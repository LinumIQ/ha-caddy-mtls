# shellcheck shell=bash disable=SC2034
# Build arguments (all optional; a plain `docker build .` works):
#   BUILD_FROM     the base image (default below; Supervisor 2026.04.0 and
#                  later and the builder actions no longer pass it)
#   BUILD_ARCH     amd64 | aarch64, BUILD_VERSION the app version: passed by
#                  the publish workflow (home-assistant/builder actions) and
#                  by the Supervisor's local build; only used in labels.
# The workflow sets the labels io.hass.* and org.opencontainers.image.* again
# explicitly (its values win); the LABEL block at the end keeps a local
# build (the Supervisor's, the tests') complete with the same values - name,
# description and url as in config.yaml (tests/unit/test_integration.py
# compares them). The labels differ only where the workflow knows more:
# org.opencontainers.image.revision and .created exist only in published
# images, and the version labels come from BUILD_VERSION (empty in a build
# without it, such as the tests').
ARG BUILD_FROM=ghcr.io/hassio-addons/base:21.0.11

# ---- Stage 1: Build a custom Caddy with DNS provider modules via xcaddy ----
# Built natively for the target platform: the publish workflow builds each
# architecture on a runner of that architecture (amd64 on ubuntu-24.04,
# aarch64 on ubuntu-24.04-arm), a local build (Supervisor, tests) builds for
# the machine it runs on. No BUILDPLATFORM/TARGETPLATFORM cross-compiling.
# golang 1.27.4-alpine3.24, multi-arch index digest 2026-11-23 (Go 1.27.4:
# security fixes in net/http and the toolchain, 2026-11-10)
FROM golang:1.27.4-alpine3.24@sha256:70bd7ddea8b6cbe5d6943cde279d6b67feb10cc924fb9100d1d8757c1575b280 AS caddy-builder

# Caddy 2.11.9: its security fixes (2.11.8, 2.11.9) are in features this
# app's Caddyfile does not use, but it brings golang.org/x/net 0.60.0,
# which fixes four denial-of-service flaws in the HTTP/2 server Caddy serves
# HTTPS with (GO-2026-6603, -6611, -6612, -6617). The DNS provider modules
# are pinned to release tags (Go's checksum database verifies their
# contents); all three implement the libdns v1 API that Caddy >= 2.10
# requires. hetzner v2 is a new major version (module path .../hetzner/v2)
# for the Hetzner Console's Cloud DNS API; v1 implemented the deprecated DNS
# Console API (dns.hetzner.com).
ARG CADDY_VERSION=v2.11.9
ARG XCADDY_VERSION=v0.4.7
ARG CADDY_DNS_CLOUDFLARE=github.com/caddy-dns/cloudflare@v0.2.4
ARG CADDY_DNS_ROUTE53=github.com/caddy-dns/route53@v1.6.3
ARG CADDY_DNS_HETZNER=github.com/caddy-dns/hetzner/v2@v2.0.1

ENV CGO_ENABLED=0

# hadolint ignore=DL3018
RUN apk add --no-cache git ca-certificates

SHELL ["/bin/ash", "-eo", "pipefail", "-c"]

# Install xcaddy and immediately use it to build a custom Caddy binary
# (kept in a single RUN layer to satisfy hadolint DL3059 and because the
# intermediate xcaddy binary is not needed in the final builder image).
# The build fails unless the binary reports the pinned version, lists
# every DNS provider module (one grep per module, each must match) and was
# built by this stage's Go. The complete build info (Go version and every
# linked module with its version and checksum) is printed into the build
# log, so the module set of each image can be checked against advisories.
RUN go install "github.com/caddyserver/xcaddy/cmd/xcaddy@${XCADDY_VERSION}" \
 && xcaddy build "${CADDY_VERSION}" \
        --with "${CADDY_DNS_CLOUDFLARE}" \
        --with "${CADDY_DNS_ROUTE53}" \
        --with "${CADDY_DNS_HETZNER}" \
        --output /caddy \
 && /caddy list-modules > /tmp/caddy-modules.txt \
 && grep -qx 'dns\.providers\.cloudflare' /tmp/caddy-modules.txt \
 && grep -qx 'dns\.providers\.route53' /tmp/caddy-modules.txt \
 && grep -qx 'dns\.providers\.hetzner' /tmp/caddy-modules.txt \
 && /caddy version | grep -q "^${CADDY_VERSION} " \
 && /caddy build-info | tee /tmp/caddy-build-info.txt \
 && grep -qx "go[[:space:]]$(go env GOVERSION)" /tmp/caddy-build-info.txt \
 && grep -E '^dep\s+github\.com/(caddy-dns|libdns)/' /tmp/caddy-build-info.txt

# ---- Stage 2: Final image on the hassio-addons base image (s6-overlay v3) ----
# hadolint ignore=DL3006
FROM ${BUILD_FROM}

# Build arguments of the final stage (labels only; see the top).
ARG BUILD_ARCH
ARG BUILD_VERSION

# Install runtime dependencies. The hassio-addons base already provides bash,
# jq, curl, tzdata, ca-certificates, s6-overlay and bashio. We need:
#   - openssl: cert generation / CRL management
#   - libcap:  setcap on the Caddy binary
#   - libcrypto3 + libssl3: the base image pins them in its apk world
#     (`libcrypto3=<ver>`, 3.5.9-r0 in base 21.0.11). Naming them here
#     replaces that pin, so they are upgraded together with `openssl`, which
#     always requires the exactly matching libraries from the current
#     repository (3.5.9-r1 since 2026-11-18, newer than the base image).
#     Without the names the build would fail with "unable to select
#     packages ... breaks: openssl".
#   - python3 + a virtualenv with the cert-mgr panel's dependencies (FastAPI,
#     Starlette, uvicorn, Jinja2, python-multipart), installed by pip from
#     requirements.txt with --require-hashes (wheels only, no compiler; pip
#     itself is removed again in the same layer). Alpine's py3-* packages are
#     not used: Alpine 3.24 ships py3-starlette 1.1.0, below the 1.3.1
#     security minimum (see requirements.in).
# hadolint ignore=DL3018
RUN apk add --no-cache \
        libcrypto3 \
        libssl3 \
        openssl \
        libcap \
        python3

COPY requirements.txt /tmp/cert-mgr-requirements.txt

# PIP_EXTRA_INDEX_URL (set by the base image to Home Assistant's wheel index)
# is unset: only PyPI is consulted, exactly as when requirements.txt was
# generated.
RUN set -eux; \
    unset PIP_EXTRA_INDEX_URL; \
    python3 -m venv /usr/lib/cert-mgr/.venv; \
    /usr/lib/cert-mgr/.venv/bin/pip install --no-cache-dir --disable-pip-version-check \
        --require-hashes --only-binary=:all: -r /tmp/cert-mgr-requirements.txt; \
    /usr/lib/cert-mgr/.venv/bin/pip uninstall --yes --disable-pip-version-check pip; \
    rm -f /tmp/cert-mgr-requirements.txt; \
    /usr/lib/cert-mgr/.venv/bin/python3 -c 'import fastapi, jinja2, pydantic, python_multipart, starlette, uvicorn; print("fastapi", fastapi.__version__, "starlette", starlette.__version__, "pydantic", pydantic.__version__)'

# The panel and the expiry monitor run with the virtualenv's interpreter.
# Python never writes bytecode at runtime (the code is precompiled below).
ENV PATH="/usr/lib/cert-mgr/.venv/bin:${PATH}" \
    PYTHONDONTWRITEBYTECODE=1

# Install the custom Caddy build from the builder stage and grant it the
# capability to bind to privileged ports (80/443) without running as root.
COPY --from=caddy-builder /caddy /usr/bin/caddy
RUN setcap cap_net_bind_service=+ep /usr/bin/caddy \
 && /usr/bin/caddy version

# Pre-create directories used at runtime
RUN mkdir -p /data/certs /data/caddy /data/www /etc/caddy

# Copy the s6-overlay services, scripts and assets. The services are defined
# in /etc/s6-overlay/s6-rc.d and started through the `user` bundle in
# /etc/s6-overlay/user-bundles.d (s6-overlay >= 3.2.3.2, base image 21.x): a
# bundle left in s6-rc.d/user makes s6-overlay's rc.init rewrite it at every
# start (a write into /etc/s6-overlay, which the AppArmor profile is not meant
# to allow).
COPY rootfs /

# Normalise the permissions of everything copied from rootfs/ (the build
# context's modes depend on the checkout's umask; the base image keeps its own
# s6 services under /package, so these directories hold only this app's
# files and the base's bundle definitions), make every executable asset
# executable in one place and precompile the panel + monitor. The build fails
# on a base image whose s6-overlay does not start bundles from
# user-bundles.d (base < 21: none of the app's services would start).
RUN if [ -e /etc/s6-overlay/s6-rc.d/user ] \
        || [ ! -f /etc/s6-overlay/user-bundles.d/user/type ]; then \
        echo "BUILD_FROM: s6-overlay without user-bundles.d (need base 21.x)" >&2; \
        exit 1; \
    fi \
    && find /etc/s6-overlay/s6-rc.d /etc/s6-overlay/user-bundles.d /etc/s6-overlay/scripts \
        /etc/caddy /usr/lib/cert-mgr \
        -path /usr/lib/cert-mgr/.venv -prune \
        -o -type d -exec chmod 0755 {} + -o -type f -exec chmod 0644 {} + \
    && chmod a+x \
        /etc/s6-overlay/scripts/init-caddy \
        /etc/s6-overlay/scripts/lib/cert-helpers.sh \
        /etc/s6-overlay/scripts/lib/dns-provider.sh \
        /etc/s6-overlay/scripts/lib/state.sh \
        /etc/s6-overlay/s6-rc.d/init-caddy/up \
        /etc/s6-overlay/s6-rc.d/caddy/run \
        /etc/s6-overlay/s6-rc.d/caddy/finish \
        /etc/s6-overlay/s6-rc.d/cert-mgr/run \
        /etc/s6-overlay/s6-rc.d/cert-monitor/run \
    && /usr/lib/cert-mgr/.venv/bin/python3 -m compileall -q \
        /usr/lib/cert-mgr/app.py /usr/lib/cert-mgr/monitor.py \
        /usr/lib/cert-mgr/public_cert.py /usr/lib/cert-mgr/upstream.py \
        /usr/lib/cert-mgr/lan.py /usr/lib/cert-mgr/headerauth.py \
        /usr/lib/cert-mgr/caddyctl.py /usr/lib/cert-mgr/customconf.py \
        /usr/lib/cert-mgr/integration_api.py /usr/lib/cert-mgr/integration_status.py

# Health monitoring: probe Caddy's local admin API and the cert-mgr
# ingress port. We deliberately avoid hitting the public HTTPS port
# because that would require a valid (ACME-issued) TLS certificate to
# be present, which isn't true during the brief startup window or when
# ACME challenges are temporarily failing - both of which are normal,
# recoverable conditions that should not flap the app.
# Supervisor shows the app as "started" after the first healthy probe
# (until then: "startup", and the UI offers "Start"): during the start
# period Docker probes every 5 s (--start-interval). Afterwards once a
# minute; only 5 failed probes in a row (about 5 minutes) make the app
# "unhealthy" - which Supervisor's Watchdog, if enabled, answers with a
# restart. Neither probe logs a line (admin.api is excluded from Caddy's
# log, uvicorn has no access log at log_level info).
# Exec form (hadolint DL3025); the shell is needed for the `&&` chain.
HEALTHCHECK --start-period=2m --start-interval=5s --interval=60s --timeout=15s --retries=5 \
    CMD ["/bin/sh", "-c", "curl --silent --fail --max-time 5 http://127.0.0.1:2019/config/ > /dev/null && curl --silent --fail --max-time 5 http://127.0.0.1:8099/_health > /dev/null || exit 1"]

# Image labels (the Supervisor reads only io.hass.arch and io.hass.version;
# the rest is description). Name, description and url are config.yaml's,
# word for word: the publish workflow sets them from there.
# org.opencontainers.image.created and .revision are left to the publish
# workflow, which knows them.
LABEL \
    io.hass.name="Caddy mTLS Proxy" \
    io.hass.description="Caddy reverse proxy with mutual TLS (mTLS) client certificate authentication and automatic HTTPS via Let's Encrypt." \
    io.hass.type="app" \
    io.hass.url="https://github.com/LinumIQ/ha-caddy-mtls" \
    io.hass.arch="${BUILD_ARCH}" \
    io.hass.version="${BUILD_VERSION}" \
    maintainer="LinumIQ <opensource@linumiq.com>" \
    org.opencontainers.image.title="Caddy mTLS Proxy" \
    org.opencontainers.image.description="Caddy reverse proxy with mutual TLS (mTLS) client certificate authentication and automatic HTTPS via Let's Encrypt." \
    org.opencontainers.image.vendor="LinumIQ" \
    org.opencontainers.image.authors="LinumIQ <opensource@linumiq.com>" \
    org.opencontainers.image.licenses="Apache-2.0" \
    org.opencontainers.image.url="https://github.com/LinumIQ/ha-caddy-mtls" \
    org.opencontainers.image.source="https://github.com/LinumIQ/ha-caddy-mtls" \
    org.opencontainers.image.documentation="https://github.com/LinumIQ/ha-caddy-mtls/blob/main/caddy-mtls/DOCS.md" \
    org.opencontainers.image.version="${BUILD_VERSION}"
