# Working in this repository

Rules for people and agents who change `LinumIQ/ha-caddy-mtls`. The user-facing description
is `README.md` (what the Marketplace shows) and `caddy-mtls/DOCS.md` (the app's
documentation, shown in Home Assistant).

## What is here

One product, two parts, one version number. The number is kept in two files, and CI fails
when they differ ("Releasing"):

| | App | Integration |
|---|---|---|
| Folder | `caddy-mtls/` | `custom_components/caddy_mtls/` |
| Identity | slug `caddy_mtls`, full ID `fdbe5e59_caddy_mtls` | domain `caddy_mtls` |
| Version | `version:` in `caddy-mtls/config.yaml` | `version` in `manifest.json`, the same number |
| Installed by | the Supervisor's app store (this repository is an app repository: `repository.yaml`) | the Marketplace (`hacs.json`) |
| Reaches users | when the version is on `main` (the image follows, see below) | when the GitHub release `v<version>` of the same version exists |

```
README.md  LICENSE  NOTICE  AGENTS.md
repository.yaml        makes the repository an app repository
hacs.json              makes it installable by the Marketplace (only allowed keys)
shared.lock            the pinned commit of LinumIQ/ha-shared
pyproject.toml         ruff and pytest configuration of the integration
.github/               ci.yml, publish.yml, validate.yml, dependabot.yml, issue templates
scripts/sync-shared.sh copies the shared files of LinumIQ/ha-shared into this repository
caddy-mtls/            the app: config.yaml, Dockerfile, rootfs/, tests/, DOCS.md, README.md,
                       CHANGELOG.md, translations/, apparmor.txt, icon.png, logo.png,
                       requirements.in, requirements.txt
custom_components/caddy_mtls/   the integration
tests/                 the integration's tests (pytest)
```

The integration's own files are short: what both integrations share is the copy
`companion/` ("Shared files").

- `const.py`: the `Product` (names, repository, the options the setup asks for,
  `panel_title` equal to `panel_title` in `caddy-mtls/config.yaml`) and `OPTIONS_LAYOUT`,
  how **Configure** (the options flow of `companion/options_flow.py`) arranges the app's
  options. *Sections* (`OptionSection`) are the form's sections in their order, each with
  its option keys; the first is open, and so is a section that holds an error. *Hidden*
  options are never shown and always kept as they are (none here; the tunnel hides its
  development overrides). *Rules* (`OptionRule`) add what the Supervisor's description of
  the options lacks: a pattern with its form error (the `match(...)` of `config.yaml`, or a
  rule the app checks itself: the domain and the e-mail address as the setup checks them,
  the header key as `headerauth.py` does, which `tests/test_option_rules.py` compares) or
  "this integer is a port". A pattern is not applied to a value the app holds already (an
  untouched field never blocks a save) or to a `!secret` reference; the Supervisor's check
  of the complete set still sees both. The form itself is built from the installed app's
  option schema, so it offers what that app accepts: an option the layout does not place (a
  newer app under an older integration) appears by itself under **More settings**, under
  its key; one the installed app lacks is left out. Here, `tests/test_translations.py`
  keeps the layout and `config.yaml` equal: every option is in exactly one section or
  hidden, every `match(...)` has a rule with the same pattern, every `port` a port rule, and
  every placed option has its label `options.step.init.sections.<section>.data.<option>` in
  `translations/en.json` (a `list(...)` option also `selector.<option>.options.<value>` for
  each choice). A new app option therefore comes with its place and its texts.
- `switch.py`: the platform `switch`. `async_add_switches` of `companion/switch.py` adds
  **App**, **Start on boot**, **Watchdog**, **Auto update** and **Show in sidebar**;
  `PARALLEL_UPDATES = 0`, because a start can take a minute and each switch is a Supervisor
  call of its own.
- `binary_sensor.py`, `sensor.py`: the entities read from the app's status payload.
- `translations/en.json`, `icons.json`: every text and icon of the setup, Configure, the
  entities and the errors; `tests/test_translations.py` checks that each one exists.

Most of `tests/` is word for word the same in both product repositories: `conftest.py`,
`supervisor.py` (the fake Supervisor), `test_config_flow.py`, `test_core.py`, `test_init.py`,
`test_options_flow.py`, `test_switch.py`, `test_translations.py` and the requirements
files. They test the shared `companion/` code, which has no tests in ha-shared, with each
product's own values (`tests/const.py`, `tests/__init__.py`, the product's `config.yaml`); a
case that does not apply to a product has an empty parameter set and is skipped. Change
them in both repositories alike. `test_app_options.py` (the setup's options step) exists
only here, `test_diagnostics.py` and `test_entities.py` differ per product.

## Rules that come from Home Assistant

- **Only one manifest-like file.** The Supervisor reads every file named `config.yaml`,
  `config.yml` or `config.json` outside hidden folders and outside `rootfs` as an app. The
  only such file here is `caddy-mtls/config.yaml`: no test fixture, tool configuration or
  copied file may carry one of these names.
- **No git submodules** (the Supervisor clones them onto every user's machine).
- **Exactly one folder under `custom_components/`**, and the whole repository stays far
  below 100 MiB / 50,000 files (Marketplace limits).
- **Options.** An option is readable from `/data/options.json` only when it is defined in
  `config.yaml` (`options` and `schema`). All persistent data lives in `/data`.
- **Ingress panel.** Every URL stays relative (the panel is served under Home Assistant's
  ingress path) and nothing is loaded from another host.
- **App ↔ integration.** The integration reads the app's `GET /integration/v1/status` with
  the token the app announces through the Supervisor's discovery. Released apps and
  integrations stay in the field: the payload only grows, and both sides ignore keys they do
  not know.
- **No option value in a message or a log line.** The Supervisor answers refused options
  with a message that ends in `. Got {...}`: the submitted set, passwords included; a start
  answers stored options it refuses the same way. `supervisor_message` of
  `companion/supervisor.py`, which every Supervisor message passes, cuts it before the
  values; every message from validating or saving options also goes through
  `options_message` (or `scrub_options_message` for a text), which removes the values of
  password options. An error that passes on the message of a start, a restart or an options
  call is raised `from None`, so that no traceback prints the Supervisor's own error. No
  option value goes into a log line at any level, the coordinator's data or the
  diagnostics.
- Home Assistant's own documentation for apps and integrations is the reference
  (developers.home-assistant.io); read the current pages, not memory: 2026 renamed add-ons
  to apps and introduced the Marketplace.

## Shared files

Some files are copies of [LinumIQ/ha-shared](https://github.com/LinumIQ/ha-shared): the
panel's styles, fonts and layout template (`caddy-mtls/rootfs/usr/lib/cert-mgr/static/shared/`,
`.../templates/_layout.html`), the panel mark (`.../static/brand/icon.svg`), the app's
`icon.png` and `logo.png`, `.../cert-mgr/integration_api.py`, and the integration's `brand/`
and `companion/` folders. Text copies start with a `GENERATED by scripts/sync-shared.sh`
line. **Never edit a copy**: change the source in ha-shared, then sync.

```sh
scripts/sync-shared.sh                  # sync from the commit in shared.lock (downloads it from GitHub)
scripts/sync-shared.sh --check          # CI: copies and workflow pins equal the pinned commit
scripts/sync-shared.sh --update         # pin the newest commit of ha-shared's main, sync
scripts/sync-shared.sh --update <sha>   # pin a given commit
HA_SHARED_DIR=../ha-shared scripts/sync-shared.sh   # use a local checkout as it is
```

The pin is one commit, held in `shared.lock` and in every
`uses: LinumIQ/ha-shared/.github/workflows/...@<sha>` line; `--update` moves both, so CI
runs the reusable workflows of the same commit whose files are copied. Commit the moved pin
together with the synced copies. Dependabot leaves these pins alone.

## Releasing

**One version number.** `version:` in `caddy-mtls/config.yaml` and `version` in
`custom_components/caddy_mtls/manifest.json` are always equal (CI fails when they differ),
and each version is a GitHub release `v<version>`. A change to either part raises both
numbers: a fix to the integration alone is also a new app version, and a change to the app
alone is also a new integration version. The reason is the Marketplace: it takes the newest
GitHub release of the repository as the integration's version, whatever the tag is called, so
the repository can have only one line of releases; and one number is what a user sees in the
app store, in the Marketplace and on GitHub. The releases `v1.0.0` and `v1.0.1` are versions
of the integration from before it took the app's number; they stay.

**What a version costs users.** Every version reaches Marketplace users as an update of the
integration, and Home Assistant then asks them for a restart; it reaches app users as an
update of the app. Both happen also when that part did not change, so a version is cut for a
change users should get, not for a trifle.

The two parts are updated separately: the Supervisor's store updates the app, the Marketplace
the integration, each when the user says so. One installation can therefore hold different
versions of the two, and the answer of `GET /integration/v1/status` only grows ("App ↔
integration" above).

**The order of a release:**

1. Raise both numbers to the same value and add the version's entry to
   `caddy-mtls/CHANGELOG.md`: what changed in the app and what changed in the integration.
   Every change to the app needs a new version: a version that is in the registry is never
   pushed again. That holds for every file of `caddy-mtls/` except `DOCS.md`,
   `CHANGELOG.md` and `README.md`, which the store reads from the repository and which are not
   in the image, and the tests in `tests/`, which are neither in the image nor read by the
   store: these can change without a new version.
2. Merge to `main`. The store offers the app version from this moment. `publish.yml` starts
   when the whole CI of that push has passed (both architectures built, the image tests run),
   builds both architectures again and publishes `ghcr.io/linumiq/app-caddy-mtls:<version>`
   (and `latest`, and the per-arch images `ghcr.io/linumiq/{amd64,aarch64}-app-caddy-mtls`),
   signed with cosign.
3. Check the images: an anonymous pull (`docker pull ghcr.io/linumiq/app-caddy-mtls:<version>`
   while logged out of ghcr.io) and the signatures of the multi-arch and both per-arch images
   ("Signatures" below).
4. Push the tag `v<version>` on that commit of `main`, without a release
   (`git push origin <commit>:refs/tags/v<version>`), and wait for the tag's two runs to pass:
   CI, which runs only the integration's checks for a tag (the tag is `v<version>`, and
   manifest and app name that version), and `validate.yml`. The tag comes first because users
   cannot see it: the Marketplace reads GitHub releases only, never a bare tag, so a wrong tag
   is deleted (`git push origin :refs/tags/v<version>`) before any user can see it. Never push
   it before the images exist: a version whose images cannot be published (for example an
   image that stayed unsigned) is not released; raise the version instead.
5. Create the GitHub release from that tag (`gh release create v<version> --verify-tag`, or
   "Choose a tag" with the existing tag in the web form), as a full release: the Marketplace
   skips a draft, and a pre-release for every user who has not switched pre-releases on. Its
   text says what changed in each part, as the `CHANGELOG.md` entry does. This release is what
   the Marketplace installs.

Details, and what to do when a step fails:

- **The window.** The store offers the new version as soon as it is on `main`; its image
  follows when the CI and the second build have finished. An update tried in between fails
  and works afterwards.
- **A red CI holds the image back** for as long as it stays red, a flaky test included,
  while the store already offers the version: re-run or fix it at once.
- **By hand** (Actions > Publish app > Run workflow, from `main`): this does not wait for
  CI, so use it only for a commit whose CI passed, e.g. to retry after a registry failure.
  A run whose version `main` no longer names publishes nothing: it is checked when the run
  starts and again right before each push, also in a re-run, so `latest` never moves back.
- **One publication at a time.** Of several runs waiting for it only the newest stays: a
  dispatch with `complete: true` that was still waiting when another run was queued has
  been cancelled and must be dispatched again.
- **`complete`.** When a run stopped half-way (per-arch images of the version pushed, the
  manifest not), the next run fails and names the images. Re-run the failed jobs of the run
  that pushed them (possible while `main` still names that version); or run Publish by hand
  with `complete: true`, which pushes every image of the version that is not in the
  registry, and the manifest, from the current commit of `main` without the builder's own
  check (only when the app did not change since); or raise the version. `complete: true` is
  also the way through a first publication that the builder's own check stops (it cannot
  always tell whether a new package exists).
- **The first publication of a package name** (as it went on 2026-12-08): the per-arch packages
  were created and public at once (GitHub's documented default: a package that a workflow
  creates inherits the visibility of the workflow's repository). The manifest job failed once:
  its copy step creates the multi-arch package, the registry took the tags `3.0.0` and `latest`
  and refused the signature that followed (`denied: permission_denied: write_package`; in
  LinumIQ/ha-linumiq-tunnel it refused the tag instead, and **Re-run failed jobs** was enough
  there). So the multi-arch image of 3.0.0 has no signature, while its per-arch images have
  one; that is why 3.0.1 followed the same day. Should a new package ever come out private, an
  organisation owner makes it public (Package settings > Change visibility): the Supervisor
  pulls anonymously, so every install and update fails until then. After a first publication
  check an anonymous pull, e.g. while logged out of ghcr.io:
  `docker pull ghcr.io/linumiq/app-caddy-mtls:<version>`.
- **Signatures.** Check a publication with cosign (no login needed), for the multi-arch
  name and both per-arch names:
  `cosign verify --certificate-identity-regexp '^https://github\.com/LinumIQ/ha-shared/\.github/workflows/app-publish\.yml@.+$' --certificate-oidc-issuer https://token.actions.githubusercontent.com ghcr.io/linumiq/app-caddy-mtls:<version>`.
  An image that was pushed but whose signing failed stays unsigned: a version in the
  registry is never pushed again, and a re-run and `complete: true` both skip an image
  that exists, its signature included. Raise the version then.
- **Scheduled checks.** GitHub turns off `validate.yml`'s nightly run after 60 days without
  activity in the repository; turn it on again under Actions > Validate.

## Checks

What CI runs (`ci.yml`, through ha-shared's `app-ci.yml` and `integration-ci.yml`), and how to
run it locally:

```sh
# app: unit tests (the panel tests are skipped without the pinned panel dependencies;
# install caddy-mtls/requirements.txt in a virtual environment and set
# CADDY_MTLS_TESTS_REQUIRE_PANEL=1 to turn a missing dependency into a failure, as CI does)
python3 -m unittest discover -s caddy-mtls/tests/unit -v

# integration (CI runs pytest once per Home Assistant release: tests/requirements.txt, the
# current one, and tests/requirements-min.txt, the oldest one supported; ruff once)
python -m pip install --require-hashes -r tests/requirements.txt
ruff check custom_components tests
ruff format --check custom_components tests
python -m pytest tests

# the one version number: CI fails unless both lines print the same version
jq -r .version custom_components/caddy_mtls/manifest.json
yq -r .version caddy-mtls/config.yaml

# repository
scripts/sync-shared.sh --check
yamllint --strict .
shellcheck -e SC1008,SC1083,SC1091,SC2016 -s bash <scripts, including the s6 run/finish files>
```

Docker only (CI runs them): the image build for amd64 and aarch64 (it also builds Caddy with
the pinned xcaddy and DNS modules), `caddy-mtls/tests/smoke.sh` and
`caddy-mtls/tests/apparmor-smoke.sh`. hadolint and the app linter need no Docker: hadolint
is a single program (`hadolint caddy-mtls/Dockerfile`; CI's action runs 2.15.1), the app
linter a Python program in `frenck/action-app-linter` (CI pins v2.21.3).

`validate.yml` runs the HACS action and hassfest on every push and pull request and every
night: both must stay green without `ignore`, and hassfest without a warning about the brand
images (a step fails on one; the Marketplace catalog requires all of it).

## Conventions

- Everything is pinned exactly: GitHub Actions by commit SHA with the version as a comment,
  Python requirements with hashes (`requirements.in` → `requirements.txt`), the base image
  in the Dockerfile, the Go builder image by digest.
- Workflows: `permissions: {}` at the top and the minimum per job, checkout with
  `persist-credentials: false`, inputs reach shell code only through `env:`.
- No secrets, keys, certificates, real domains or addresses in the repository, issues or
  examples: use `home.example.com`.
- A change of behaviour updates `DOCS.md`, `CHANGELOG.md` and, where users see it,
  `README.md` in the same change.
