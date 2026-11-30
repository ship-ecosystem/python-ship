# python-ship

[![Quality](https://github.com/ship-ecosystem/python-ship/actions/workflows/quality.yml/badge.svg)](https://github.com/ship-ecosystem/python-ship/actions/workflows/quality.yml)
[![Docker integration](https://github.com/ship-ecosystem/python-ship/actions/workflows/docker-integration.yml/badge.svg)](https://github.com/ship-ecosystem/python-ship/actions/workflows/docker-integration.yml)
[![PyPI Version](https://img.shields.io/pypi/v/python-ship)](https://pypi.org/project/python-ship/)
[![Python Versions](https://img.shields.io/pypi/pyversions/python-ship)](https://pypi.org/project/python-ship/)
[![PyPI Downloads](https://img.shields.io/pypi/dm/python-ship)](https://pypistats.org/packages/python-ship)
[![License](https://img.shields.io/pypi/l/python-ship)](https://github.com/ship-ecosystem/python-ship/blob/main/LICENSE.md)

A framework-agnostic, cross-platform Docker development environment for
Python web apps, with portable production releases. It is the Python member
of the Ship ecosystem, alongside [PHP Ship](https://github.com/ship-ecosystem/php-ship):
the same commands, the same `ship.json` vocabulary and the same release
artifact, for any ASGI or WSGI app — a plain callable, Django, FastAPI or
Flask built in, anything else through a community adapter.

Ship supports Uvicorn, Hypercorn, Gunicorn, and Granian. See
[upgrading an existing project](docs/upgrading.md) for configuration and data migrations.

## Contents

- [Why not just write a Compose file?](#why-not-just-write-a-compose-file)
- [Requirements](#requirements)
- [Quick start](#quick-start)
- [Commands](#commands)
  - [Image build output](#image-build-output)
- [Services](#services)
  - [Silo on older CPUs](#silo-on-older-cpus)
- [Configuration (`ship.json`)](#configuration-shipjson)
  - [Adding a service later](#adding-a-service-later)
  - [Multiple instances of a service](#multiple-instances-of-a-service)
  - [Custom service names and an external network](#custom-service-names-and-an-external-network)
- [Dependencies and `ship uv`](#dependencies-and-ship-uv)
- [Web servers: ASGI and WSGI](#web-servers-asgi-and-wsgi)
- [Background tasks (Celery)](#background-tasks-celery)
- [Production releases](#production-releases)
  - [Python security floor](#python-security-floor)
- [HTTPS / TLS](#https--tls)
- [Backing up data volumes](#backing-up-data-volumes)
- [Frontend dev server (Vite HMR)](#frontend-dev-server-vite-hmr)
- [File ownership in dev](#file-ownership-in-dev)
- [Debugging (debugpy)](#debugging-debugpy)
- [Faster file sync on Windows/macOS (Mutagen)](#faster-file-sync-on-windowsmacos-mutagen)
- [Running more than one project at once](#running-more-than-one-project-at-once)
- [Customizing the stack](#customizing-the-stack)
- [Extending ship](#extending-ship)
- [Architecture](#architecture)
- [Contributing](#contributing)
- [License](#license)

## Why not just write a Compose file?

You can, and every project that uses Ship ends up with one — Ship generates
it. What Ship adds is everything around that file that each project would
otherwise rebuild by hand:

- **One cross-platform CLI.** `ship` is a Python executable, so `ship up`,
  `ship exec` and `ship db` run natively on Windows, macOS and Linux, with no
  shell scripts and no requirement to keep the project inside WSL.
- **A portable release artifact, not just a dev tool.** `ship release --tag`
  builds real production images (no bind mount, no uv or pip, a non-root
  user) from the same `ship.json` and packages them with a final Compose
  file, `.env.production`, and a deploy script into `dist/ship/<tag>/`. The
  server needs nothing but Docker — see
  [Production releases](#production-releases).
- **A real database shell without a published port.** `ship db` opens
  the database client inside the database container, reading its credentials from
  that container's own environment.
- **Not tied to a framework.** The core knows nothing about Django or
  FastAPI; both are [`FrameworkAdapter`](https://github.com/ship-ecosystem/python-ship/blob/main/src/python_ship/contracts.py)
  implementations on the same public extension point a third party uses —
  the [Starlette example](https://github.com/ship-ecosystem/python-ship/tree/main/examples/community-adapter)
  is one. A plain ASGI callable needs no framework, `requirements.txt` or
  `pyproject.toml` at all.
- **Postgres and MySQL, Redis, RabbitMQ and Celery, four S3-compatible
  stores, Meilisearch, Mailpit, Selenium and Playwright, Node; Uvicorn,
  Hypercorn, Gunicorn and Granian** — `ship init` picks one option per group;
  nothing is hardcoded to one choice.

## Requirements

- Python 3.11+ to run the `ship` CLI itself — or just
  [uv](https://docs.astral.sh/uv/getting-started/installation/), which
  installs `ship` with a Python it manages.
- Docker Desktop (or Docker Engine with Compose v2). This is what actually
  runs your project; `ship` drives `docker compose`.
- [uv](https://docs.astral.sh/uv/) on the host. `ship init` offers to install
  it with Astral's official installer if it's missing, and makes no changes to
  the project if you decline.
- An ASGI or WSGI app. Nothing else: no framework, no dependency manifest, no local
  database, no Node install.

## Quick start

```sh
uv tool install python-ship   # or: pipx install python-ship
cd your-project
ship init                     # pick your services interactively
ship up                       # build and start
ship manage migrate           # Django only: registered when manage.py is detected
ship uv add httpx             # add a dependency; `ship up` rebuilds the image
ship shell                    # drop into the app container
ship down
```

`ship init` detects Django (`manage.py`), FastAPI and Flask (instances or factories), then suggests the compatible target and server. Pick the service types you need, or confirm an app-only setup. The wizard asks for the app's Compose service name and the names of any services you selected. A framework-free app works too — save this
as `main.py` and run `ship init`:

```python
async def app(scope, receive, send):
    if scope["type"] != "http":
        return
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": b"Hello from Ship"})
```

`ship init` writes `ship.json`, the Docker templates under `docker/ship/`, and
a project-root `ship` launcher. Commit those files. Run `./ship up` on Linux
or macOS and `python ship up` on Windows. The installed `ship` command also
works. In scripts and CI, pass everything as options and add
`--no-interaction`:

```sh
ship init -n --framework django --app project.asgi:application --database postgres --cache redis
```

New projects start with Python 3.14 and publish the app's HTTP port in development
and production. The terminal wizard lets you change both choices and offers
named service instances in a separate step. Review the summary before writing
the files. Use Ctrl+U to return to the previous prompt.

Production is a separate pair of commands, not a flag on `ship up` — see
[Production releases](#production-releases) for `ship build`/`ship release`.

## Commands

| Command | What it does |
|---|---|
| `ship init` | Picks the framework, app target, server, services and published ports. Writes `ship.json`, the project launcher, and Docker templates under `docker/ship/`. Run `ship init --help` for automation flags. |
| `ship up` | Regenerates `docker/ship/docker-compose.generated.yml` from `ship.json`, builds the development images, then starts the stack and waits for container healthchecks and an HTTP response. |
| `ship build` | Builds every project-owned production image, tagged locally. Needs `.env.production` as soon as a selected service has a required credential. See [Production releases](#production-releases). |
| `ship release --tag <tag> [--force] [--no-env]` | Builds the same images (re-tagged) and assembles the portable release under `dist/ship/<tag>/`. |
| `ship down [--volumes]` | `docker compose down`. `--volumes` also deletes named volumes (database and storage data — use with care). |
| `ship ps [OPTIONS] [SERVICE...]` | Shows development containers, including stopped ones, and their published ports. Passes filters and formatting options to Compose. |
| `ship run [--env NAME=value] [--] COMMAND [ARGS...]` | Runs a setup command in a disposable development container with the project bind-mounted. Works before `ship up`. |
| `ship exec <service> <cmd...>` | Runs a command inside a running service. The generic escape hatch every shortcut below wraps. |
| `ship shell [service]` | Opens a shell (`sh`) in a service; defaults to the app. |
| `ship logs [service] [-f]` | Shows logs for one service, or all of them. `-f`/`--follow` streams. |
| `ship db [instance]` | Opens the database's client (`psql`/`mysql`/`mariadb`/`mongosh`/`sqlcmd`) with credentials from its own container. Name one of `additionalServices`' databases to open that instance instead. |
| `ship check` | Validates `ship.json`, generated files, both Compose models, and production credentials in `.env.production` without Docker. `ship config:test` is an alias. |
| `ship doctor` | Shows the installed and published versions and the state and health of every container, with a recovery hint for anything that crashed. |
| `ship uv <args...>` | Runs uv dependency commands (`add`, `remove`, `lock`, `tree`, ...) in a temporary container with the project's Python. See [Dependencies](#dependencies-and-ship-uv). |
| `ship npm/pnpm/yarn <args...>` | Runs the selected, exactly pinned tool in the Node frontend service. The manifest and lockfile remain authoritative. |
| `ship package-manager TOOL[@VERSION] [--yes]` | Switches the frontend tool, records the pin and reinstalls. Uses a disposable Node container before the stack starts. Restores recorded files and dependencies after installation failure. |
| `ship test [-- ARGS...]` | Runs Cypress on demand, or Python pytest against the selected Selenium/Playwright service. Install/configure the application's test client first. |
| `ship manage <args...>` | Runs `python manage.py` in the app — only registered for Django projects. |
| `ship flask <args...>` | Runs the `flask` CLI in the app (`FLASK_APP` is set) — only registered for Flask projects. A community adapter registers its own commands the same way. |
| `ship --version` | Shows the installed python-ship version. |
| `ship help [COMMAND]` | Lists commands by workflow or shows help for one command. |

Every proxied command forwards its arguments exactly as typed (including
flags such as `ship manage migrate --database=other`), and returns the inner
command's exit code. `--project-directory PATH` before any command runs it
against another project. Without a terminal (CI, piped input), `exec`-style
commands pass `-T` to Compose, so `ship db < dump.sql` works.

For setup before the stack starts, use `ship run python -V` or `ship run npm ci`.
Standalone frontend install commands such as `ship npm ci` also use a
disposable Node container when the service is stopped. Commands that need a
running database should run after `ship up`.

### Image build output

Ship shows a spinner and the latest Docker build step on a dimmed line below
it. CI and non-interactive sessions show a plain progress line. Docker still
uses its build cache.
Successful build logs are hidden by default. A failed build prints Docker's
diagnostics and returns Docker's exit code.

Once the build finishes, `ship up` shows Compose's container startup progress.
The same build display applies to production `build` and `release`, and to
`ship test` when it builds the Cypress image. Test output streams live.

To stream the full build log, put `-v` or `--verbose` before the command:

```sh
ship -v up
ship -v build
```

## Services

`ship init` groups services (database, cache, storage, search, mail, testing,
frontend) and lets you pick one per group. "Wired" means the container runs,
is healthchecked where it can be, and the right variables are injected into
the app; it does not install the Python client library your app uses to
read them — that stays your app's decision.

| Service | Wired automatically | Still needed in the app |
|---|---|---|
| PostgreSQL (`postgres`, or `pgsql`) | `DB_HOST`/`DB_PORT`/`DB_DATABASE`/`DB_USERNAME`/`DB_PASSWORD`, `ship db` | A driver such as `psycopg[binary]`, and settings that read `DB_*` |
| MySQL (`mysql`) | The same `DB_*` variables, a separate `DB_ROOT_PASSWORD` the app never receives, `ship db` | A driver such as `mysqlclient` or `PyMySQL` |
| MariaDB (`mariadb`) | `DB_HOST`/`DB_PORT`/`DB_DATABASE`/`DB_USERNAME`/`DB_PASSWORD`, separate admin credential and `ship db` | A Python MySQL/MariaDB driver and framework settings |
| MongoDB (`mongodb`) | Separate application/admin users, structured connection settings and encoded `MONGODB_URI` at application start, `ship db` | A MongoDB client; select/configure the framework backend explicitly |
| SQL Server (`sqlserver`) | Application database/login, separate admin credential, `DB_*`, `ship db` | A Python driver and any native libraries it needs; an appropriate production license |
| Valkey (`valkey`) | `REDIS_HOST`/`REDIS_PORT`, persistent Redis-compatible protocol | A Redis-compatible client; construct the connection from the injected settings |
| Memcached (`memcached`) | `MEMCACHED_HOST`/`MEMCACHED_PORT`; ephemeral cache | A Memcached client; do not use it for persistent queues |
| Elasticsearch (`elasticsearch`) | Authenticated single-node service, `ELASTICSEARCH_*` | An Elasticsearch client and suitable host resources |
| Typesense (`typesense`) | Persistent service, `TYPESENSE_HOST`/`PORT`/`PROTOCOL`/`API_KEY` | A Typesense client and application collection schemas |
| Centrifugo (`centrifugo`) | HTTP publishing API, token secret and WebSocket endpoint; optional Redis/Valkey engine | Application publishing/token logic and browser client; production origins and real credentials |
| Mercure (`mercure`) | Server-Sent Events hub, `MERCURE_URL` for internal publishing, `MERCURE_PUBLIC_URL` for subscribers and JWT settings | Application JWT and event publishing logic. Set `MERCURE_JWT_SECRET`, `MERCURE_JWT_ISSUER`, `MERCURE_PUBLIC_URL` and `MERCURE_ALLOWED_ORIGINS` in production |
| Cypress (`cypress`) | On-demand development browser container and internal base URL | Cypress tests/configuration; run `ship test` |
| Redis (`redis`) | `REDIS_URL`; RDB snapshots plus an append-only log | `redis` |
| RabbitMQ (`rabbitmq`, broker group) | `AMQP_URL`; management UI on `127.0.0.1:${RABBITMQ_MANAGEMENT_PORT:-15672}` in development | A client such as `kombu` or `pika`, or just Celery |
| Celery (`celery`, tasks group) | A worker container from the app's image; `CELERY_BROKER_URL`, `CELERY_RESULT_BACKEND`, `CELERY_APP` | `celery` in your dependencies — see [Background tasks](#background-tasks-celery) |
| Mailpit (`mailpit`) | `MAIL_HOST`/`MAIL_PORT` (SMTP), web UI on `127.0.0.1:${MAILPIT_WEB_PORT:-8025}`. Development only | Nothing for `smtplib`; point your framework's mail settings at the variables |
| Meilisearch (`meilisearch`) | `MEILISEARCH_URL`/`MEILISEARCH_KEY` | `meilisearch` (or plain HTTP) |
| Garage / SeaweedFS / RustFS / Silo | `AWS_ENDPOINT`/`AWS_USE_PATH_STYLE_ENDPOINT`/`AWS_DEFAULT_REGION`/`AWS_ACCESS_KEY_ID`/`AWS_SECRET_ACCESS_KEY`/`AWS_BUCKET` | `boto3` with path-style addressing. Garage creates its bucket; with the others, create `AWS_BUCKET` once. Silo has two image variants — see [Silo on older CPUs](#silo-on-older-cpus) |
| Selenium (`selenium`) | A Chrome grid, `SELENIUM_REMOTE_URL`, `APP_URL`. Development only | `selenium` in your test dependencies |
| Playwright (`playwright`) | A browser server, `PLAYWRIGHT_WS_URL`, `APP_URL`. Development only | `playwright==1.65.1` — the client must match the server version |
| Node.js (`node`) | A Node container for `ship npm`, Vite's port published. Development only | See [Frontend dev server](#frontend-dev-server-vite-hmr) |

Connecting a Django app to the injected variables:

```python
import os

DATABASES = {"default": {
    "ENGINE": "django.db.backends.postgresql",
    "HOST": os.environ["DB_HOST"], "PORT": os.environ["DB_PORT"],
    "NAME": os.environ["DB_DATABASE"], "USER": os.environ["DB_USERNAME"],
    "PASSWORD": os.environ["DB_PASSWORD"],
}}
CACHES = {"default": {"BACKEND": "django.core.cache.backends.redis.RedisCache",
                      "LOCATION": os.environ["REDIS_URL"]}}
```

A FastAPI or framework-free app passes the same values to its own clients:
`psycopg.connect(host=os.environ["DB_HOST"], ...)`,
`redis.from_url(os.environ["REDIS_URL"])`, or
`boto3.client("s3", endpoint_url=os.environ["AWS_ENDPOINT"], ...,
config=Config(s3={"addressing_style": "path"}))`. The
[Django](https://github.com/ship-ecosystem/python-ship/tree/main/tests/fixtures/django_app) and
[FastAPI](https://github.com/ship-ecosystem/python-ship/tree/main/tests/fixtures/fastapi_app)
fixtures the test suite runs are complete working examples.

Browser tests reach the app at `APP_URL` (`http://ship-app.test:8000`):
browsers force a single-label host such as `app` to HTTPS, so the app gets a
dotted alias whenever a testing service is selected.

```python
import os
from playwright.sync_api import sync_playwright

with sync_playwright() as playwright:
    browser = playwright.chromium.connect(os.environ["PLAYWRIGHT_WS_URL"])
    page = browser.new_page()
    page.goto(os.environ["APP_URL"])
```

Built-in images use reviewed tags or digests; release registry references are pinned to their repository digest. Representative images:

| Service | Image |
|---|---|
| PostgreSQL | `postgres:18.7-alpine` |
| MySQL | `mysql:9.7.4` |
| Redis | `redis:8.10.3-alpine3.23` |
| RabbitMQ | `rabbitmq:4.4.1-management-alpine` |
| Mailpit | `axllent/mailpit:v1.34.0` |
| Meilisearch | `getmeili/meilisearch:v1.57.0` |
| Garage | `dxflrs/garage:v2.5.0` (built from `docker/ship/garage/`) |
| SeaweedFS | `ghcr.io/chrislusf/seaweedfs:4.47` |
| RustFS | `rustfs/rustfs:1.0.6` |
| Silo | `pgsty/silo:RELEASE.2026-11-12T00-00-00Z` |
| Selenium | `selenium/standalone-chromium:4.53.0-20261120` |
| Playwright | `mcr.microsoft.com/playwright:v1.65.1-noble` |
| Node.js | Reviewed digest-pinned Node 22/24/26 image (`node` field) |

Ship rebuilds PostgreSQL, MySQL, Typesense, Elasticsearch, SeaweedFS and the development-only Cypress image
with distribution package updates. Portable releases include the rebuilt
production service images. Run `ship init --force` after reviewing local template
edits to pick up the updated Python runtime Dockerfile.

### Silo on older CPUs

Silo publishes two images of every release, and they don't run on the same
set of machines:

| `siloImage` | Image | What's in it |
|---|---|---|
| `standard` (default) | `pgsty/silo:<release>` | The server on a RHEL 9 base, with a shell and the usual tools. |
| `distroless` | `pgsty/silo:<release>-distroless` | The server binary only. No shell, so `ship shell silo` can't open one. |

RHEL 9 requires a CPU with the x86-64-v2 instruction set. On an older CPU —
or a virtual machine configured with a generic CPU model — the standard
image's container fails to start. `ship init` explains this and asks which
image to use whenever Silo is selected (`--silo-image` sets it
non-interactively), and records the answer in `ship.json`:

```json
"siloImage": "distroless"
```

Pick `distroless` if *any* machine that will run the stack might be affected.
To check a Linux machine, run
`/lib64/ld-linux-x86-64.so.2 --help | grep x86-64-v2`; `x86-64-v2 (supported,
searched)` means the standard image runs there. Both images are the same Silo
release on the same data volume, so you can switch later.

## Configuration (`ship.json`)

`ship init` writes this file; you rarely need to edit it by hand. Its field
names match PHP Ship's `ship.json`, so a team using both reads one format:

```json
{
    "framework": "django",
    "app": "project.asgi:application",
    "python": "3.13",
    "services": {
        "database": "postgres",
        "cache": "redis"
    },
    "additionalServices": [
        {"group": "database", "service": "mysql", "name": "analytics"}
    ],
    "extensions": []
}
```

- `$schema` — the shared [ship.json schema](https://github.com/ship-ecosystem/spec/blob/main/schemas/ship.schema.json),
  written by `ship init` so editors validate and complete the file. PHP Ship
  uses the same schema.
- `framework` — the adapter: `generic` (any ASGI or WSGI callable), `django`,
  `fastapi`, `flask`, or a community adapter's key.
- `app` — the ASGI or WSGI target to serve, `module:callable`. A module
  under `src/` works too. Flask factories may use `app:create_app()`; project code is never imported on the host for detection.
- `python` — the Python branch built into the image (`ARG PYTHON_VERSION`).
  Keep it a bare branch (`"3.13"`) so every build gets that branch's latest
  patch release. See [Python security floor](#python-security-floor).
- `server` — the web server: `uvicorn`, `hypercorn` or `granian` for an ASGI
  app; `gunicorn` or `granian` for a WSGI app; or a community server's key.
  Omitted, Ship uses the one recommended for the app. See
  [Web servers](#web-servers-asgi-and-wsgi).
- `services` — one selected service per group; a group without an entry
  means "none". PostgreSQL is `postgres`; `pgsql`, PHP Ship's original name,
  is accepted too (and in `additionalServices` and `serviceNames`), so service identifiers stay aligned across the ecosystem. Language-specific fields remain producer-specific.
- `additionalServices` — extra, named instances (a second database, a second
  Redis, ...). See [Multiple instances of a service](#multiple-instances-of-a-service).
- `extensions` — entry point names of installed community adapters, services
  and servers to load. See [Extending ship](#extending-ship).
- `serviceNames` / `externalNetwork` — rename Compose services and attach the
  app and HTTP services to pre-existing Docker networks. `externalNetwork` accepts a name or nonempty list of names. See
  [Custom service names and an external network](#custom-service-names-and-an-external-network).
- `name` — the Compose project name; defaults to the directory name. See
  [Running more than one project at once](#running-more-than-one-project-at-once).
- `siloImage` — `"standard"` (default, omitted) or `"distroless"`. See
  [Silo on older CPUs](#silo-on-older-cpus).
- `publishPorts` — legacy production publishing setting. Existing projects
  without `portPublishing` keep their existing policy. New projects use
  `portPublishing`.
- `portPublishing` — selects generated host ports independently for development
  and production. It takes precedence over `publishPorts`. Use the Compose
  service name after any rename, followed by the container port. TCP is
  implicit. Append `/udp` or `/sctp` for those protocols. An empty list leaves
  all endpoints internal. Development binds to `127.0.0.1`.

  ```json
  "portPublishing": {"development": ["app:8000"], "production": ["app:8000"]}
  ```

  The interactive wizard lets you choose these endpoints and their host port
  numbers. It keeps existing choices where possible and suggests another
  number if two selected endpoints would use the same port and protocol.
  The host port settings go in `.env` and `.env.production`.
- `hostUser` — defaults to `true`. See [File ownership in dev](#file-ownership-in-dev).
- `deployCommands` — commands that run exactly once per deploy, **before**
  the app starts — migrations, typically:
  ```json
  "deployCommands": ["python manage.py migrate --noinput"]
  ```
  `ship release` writes them into the release's `deploy-commands.sh` rather
  than running them itself; that script starts the infrastructure services,
  waits for them to be healthy, runs each command in a one-off app container,
  and stops at the first failure. This is deliberately not where boot steps
  live: those run at every container start (see
  [Production releases](#production-releases)), which is exactly wrong for a
  migration — several containers would run it at once. Ship never runs
  migrations on its own.
- `processes` — extra long-running processes from the app's image: a worker,
  a scheduler. Name → command:
  ```json
  "processes": {
      "worker": "celery -A project worker --loglevel=info",
      "beat": "celery -A project beat"
  }
  ```
  Each becomes its own Compose service with the app's image, environment and
  networks, no published ports, and a 60s stop grace period so a worker can
  finish its job. They run only in production. Start development workers explicitly, or use a development override. Write each as a shell command, `$VAR` included — Ship escapes every
  `$` so Compose doesn't blank out a variable meant for the container — or as
  an argument list (`["python", "worker.py"]`) to skip the shell.
- `node` — frontend Node branch (`22`, `24` or `26`, default `24`).
- `build` — explicit public build values and temporary BuildKit credentials; see [build settings](docs/build-environment.md).
- `nodeAssets` — build npm/pnpm/Yarn assets into the production image. See
  [Frontend dev server](#frontend-dev-server-vite-hmr).
- `djangoCollectstatic` — run `collectstatic` at every production boot
  (Django only). The files stay in the container, so serve them from the app
  (for example with WhiteNoise) or from a proxy that shares the volume.

Processes may also use `{ "command": ..., "healthcheck": ..., "http": ... }`.
The HTTP block declares a container port, open role, optional health path and
public URL setting name. It becomes an endpoint in `release.json`.

Setup uses arrow-key selections, service checkboxes and Ctrl+U to go back.
Piped input accepts service types by number or name, separated by commas.
`-n` never asks questions. The final preview
precedes writes. Scriptable flags include `--name`, repeated `--additional-service
GROUP=PROVIDER:NAME`, `--process NAME=COMMAND_OR_JSON`, `--network`,
`--deploy-command`, `--remove-instance`, `--remove-process` and `--no-network`.

Host-port collisions are handled with environment variables, not `ship.json`
— see [Running more than one project at once](#running-more-than-one-project-at-once).

### Adding a service later

Add the entry to `ship.json`'s `services` (e.g. `"cache": "redis"`) and run
`ship up` — it reads `ship.json` fresh every time. The exception is Garage,
which needs build files in `docker/ship/garage/`; add that one by re-running
`ship init`.

Re-running `ship init` works for every service. Every prompt defaults to the
current selection, so pressing Enter keeps it. Settings such as `publishPorts`,
`hostUser`, `deployCommands` and `extensions` carry over from the existing
`ship.json`. It reads the old file leniently, so one invalid field doesn't
discard the rest.

Init shows a table for each environment file with its values and changes.
It masks credentials and custom values in the output, leaves new credential
placeholders blank in templates, and updates the connection settings that
Ship controls. It also suggests client packages missing from your dependency
manifest for the services you selected.

Re-running `ship init` keeps your `docker/ship/Dockerfile`. Use `ship init --force`
to replace it with the version matching the installed package. Ship records the
version that published the Dockerfile in `docker/ship/.ship-version`, and `ship up`,
`ship init` and `ship config:test` warn when it differs from what's installed.

### Multiple instances of a service

`services` holds one selection per group. For a second database, a second
Redis kept apart from the default cache, or a second bucket store, add a
named instance:

```json
"additionalServices": [
    {"group": "database", "service": "postgres", "name": "analytics"}
]
```

After you select a primary service, `ship init` asks **Add another service as
a named instance?**. To start with named instances only, tick **Named service
instances** in the service picker. When no services are selected, choose
**Use only the app** to continue or **Choose services** to reopen the picker.

`ship init` validates the instance name. When editing `ship.json`, `name` must be lowercase
letters, digits and underscores, starting with a letter (`analytics`,
`queue_2`). It becomes two things:

- The variables' prefix: `ANALYTICS_DB_HOST`, `ANALYTICS_DB_PASSWORD`, ...
  instead of `DB_HOST`. Wire them into your settings like any second
  connection — for Django, a second `DATABASES` entry.
- The Compose service: `postgres-analytics`, with its own volume
  (`postgres-analytics_data`), and `ship db analytics` opens its shell.

The built-in providers that support named instances are in `database`, `cache`,
`storage`, `search` and `mail`. Choose a browser driver, frontend toolchain or
RabbitMQ in the main picker. Extensions can also offer named instances.

### Custom service names and an external network

Every Compose service has a fixed name by default: `app`, and each selected
service's key (`postgres`, `redis`, ...). On a shared Docker network, give the
services that need to be reachable distinct names. At **App service name** in
`ship init`, enter a name such as `client-app`, or press Enter to keep the current
name. If you select only the app, this is the only naming prompt. Each selected
service or named instance has its own prompt. Type the original name, such as
`app` or `postgres`, to restore that default. Custom names are saved to `ship.json`:

```json
{
    "serviceNames": {"app": "client-app", "postgres": "client-db"},
    "externalNetwork": "shared_infra"
}
```

- `serviceNames` renames the app, a selected service, or a named instance
  such as `postgres-analytics`. The hostname a
  service injects follows the rename (`DB_HOST=client-db`), as do `ship shell`
  with no argument, `ship db`, `ship manage` and Mutagen sync. Volumes keep
  their original names, so renaming never orphans data. Commands where you
  type the service (`ship exec`, `ship logs`, `ship shell <service>`) take the
  new name.
- `externalNetwork` attaches the app (and every `processes` entry) to a
  Docker network created outside Ship, next to the project's own network —
  for reaching a database or cache that another Compose project runs. Point
  your `.env` at that project's hostnames.

## Dependencies and `ship uv`

The Dockerfile installs your dependencies with uv, in this order:

| Project has | Image runs |
|---|---|
| `uv.lock` + `pyproject.toml` | `uv sync --locked`; production prunes dev groups with `--no-dev` |
| `requirements.txt` | `uv pip install -r requirements.txt` |
| `pyproject.toml` only | `uv sync`; production prunes dev groups with `--no-dev` |
| none of them | nothing — only the web server |

Then it installs the selected web server, so a framework-free app with no
manifest still runs. Dependencies live in `/opt/ship-venv`, outside the
bind-mounted `/app`, so the mount can't hide them.

`ship uv add httpx`, `ship uv lock` and other dependency-metadata commands
run uv and the project's Python in a temporary container with the project
mounted: `pyproject.toml` and `uv.lock` change on the host, and neither host
Python nor a host `.venv` is involved. Run `ship up` afterwards to rebuild
the image. `ship uv sync`, `run`, `pip`, `python`, `tool` and `venv` are
refused, since their effects would vanish with the container — use `ship up`
to install and `ship exec app ...` to run.

## Web servers: ASGI and WSGI

Each framework adapter knows whether the app is ASGI (async) or WSGI (sync),
and `ship init` only offers servers that can run it, recommended first:

| App | Interface | Servers (recommended first) |
|---|---|---|
| FastAPI, Starlette-style apps | ASGI | Uvicorn, Granian, Hypercorn |
| Django with `project.asgi:application` | ASGI | Uvicorn, Granian, Hypercorn |
| Django with `project.wsgi:application` | WSGI | Gunicorn, Granian |
| Flask | WSGI | Gunicorn, Granian |
| A plain callable | detected from its signature: `async def app(scope, receive, send)` is ASGI, `def app(environ, start_response)` WSGI | as above |

Pick one with `ship init --server granian` or `"server": "granian"` in
`ship.json`; without one, Ship uses the recommended server. A server that
can't run the app (Gunicorn for FastAPI, Uvicorn for Flask) is a
configuration error naming the ones that can. Ship installs the selected
server into the image, with reload in development. Granian serves both
interfaces and runs with `--interface asgi` or `--interface wsgi` to match.
A community package can add another server (see [Extending ship](#extending-ship)).

In production, every server reads its tuning from `.env.production`:
Uvicorn and Gunicorn take `WEB_CONCURRENCY` (worker processes) and
`FORWARDED_ALLOW_IPS` (which proxies to trust for `X-Forwarded-*`; set it to
your proxy's address); Granian takes `GRANIAN_WORKERS` and its other
`GRANIAN_*` settings. Uvicorn runs with `--proxy-headers`.

## Background tasks (Celery)

Select Celery with a broker:

```sh
ship init --cache redis --tasks celery                 # Redis as broker and result backend
ship init --broker rabbitmq --cache redis --tasks celery  # RabbitMQ broker, Redis results
```

Ship adds a worker container from the app's image, with its environment and
dependencies. In development it also sees the application source. Scheduling
is independent: add `celery-beat` explicitly as a production process when needed.
The worker and app receive:

| Variable | Value |
|---|---|
| `CELERY_BROKER_URL` | RabbitMQ when it is selected, otherwise Redis (database 1) |
| `CELERY_RESULT_BACKEND` | Redis (database 2) when it is selected, otherwise `rpc://` |
| `CELERY_APP` | What `celery -A` loads. Defaults to the Django project package (`project`) or the app's module (`main`); set it in `.env` when your Celery app lives elsewhere, such as `CELERY_APP=tasks` |

Your app declares `celery` (with `celery[redis]` for Redis) and builds its
Celery app from those variables:

```python
import os
from celery import Celery

celery = Celery("tasks", broker=os.environ["CELERY_BROKER_URL"], backend=os.environ["CELERY_RESULT_BACKEND"])
```

Django projects follow Celery's own Django guide; with
`app.config_from_object("django.conf:settings", namespace="CELERY")`, the
injected `CELERY_BROKER_URL` and `CELERY_RESULT_BACKEND` are picked up as
settings only after your settings module reads those environment variables. Canvas works as usual (`chain`, `group`, `chord`); chords need a
real result backend, so select Redis. Set `CELERY_LOG_LEVEL` to change the
log level. In development the worker restarts on code changes when
`watchfiles` is installed; otherwise run `ship up` after changing tasks. The
worker runs in production too, and a release's `deploy-commands.sh`
starts the broker and database but not them.

## Production releases

Production is two commands, not a flag on `ship up`:

```sh
ship build                  # build every project-owned production image
ship release --tag 1.2.0    # build + assemble the portable release artifact
```

Both build a materially different image from `ship up`'s development one:

- **No bind mount.** The code is copied into the image at build time, through
  the `builder` → `production` stages of `docker/ship/Dockerfile`.
- **No build tools, not root.** The production stage carries the installed
  app and server only: no uv, no pip, and it runs as UID 10001.
- **Framework boot steps run at container *boot*, not build time.** Django
  gets `manage.py check --deploy` (and `collectstatic` with
  `djangoCollectstatic`) before the server starts, because those steps need
  the real environment, which only exists once the container starts.
  `FrameworkAdapter.release_commands()` is the extension point for this.
- **Fresh base images.** Production builds always pull the base image
  (`build.pull`), so a release never ships on a stale cached Python.
- **Development-only services disappear.** Mailpit, Selenium, Playwright and
  Node and Cypress are absent from the production model, along with their variables.
- **No override file.** `docker-compose.override.yml` is a development
  convenience and never reaches a production image.

### Python security floor

Ship enforces the following minimum Python versions for application images.

| Branch | Oldest release Ship builds on |
| --- | --- |
| 3.11 | 3.11.18 |
| 3.12 | 3.12.16 |
| 3.13 | 3.13.18 |
| 3.14 | 3.14.10 |
| 3.15 | 3.15.2 |
| 3.10 and older | none (end of life, no upstream fixes) |

It is enforced at three points:

- **`ship init`, `ship config:test` and every command that generates a
  Compose file** reject an end-of-life `python` branch, or a pinned patch
  release below the floor (`"3.13.4"`).
- **The Dockerfile's `base` stage** runs `docker/ship/check-python-security-floor.py`
  against the Python actually in the image, and fails the build if it is below
  the floor. This catches a stale `python:3.13-slim` that Docker keeps reusing
  from its local cache; the fix is in the message: `docker pull` that image.
- **`ship build`/`ship release` always pull fresh base images.** `ship up`
  doesn't force a pull, so development still works offline.

The floor lives in `python_ship.security` and is raised whenever python.org
ships a security release.

### `.env.production`

`ship init` appends required production setting names to `.env.production`
with empty values, preserving existing values and comments. Fill them before
building. It also merges development settings into `.env.example` and `.env`.
`ship config:test`, `build` and `release` reject missing required credentials
and known development defaults. The release copies the file privately unless
`--no-env` is requested. With no required settings, an absent file is allowed.

Selected services' secrets (`DB_PASSWORD`, `DB_ROOT_PASSWORD`,
`MEILISEARCH_KEY`, `AWS_SECRET_ACCESS_KEY`, `GARAGE_RPC_SECRET`,
`GARAGE_ADMIN_TOKEN`, each with its instance prefix where one applies) are
*required* in production: Compose itself refuses to start without them, and
`ship config:test`/`ship build`/`ship release` check before Docker is invoked
— reporting a missing value, or one still set to a development default such
as `ship`. Non-secret settings (`DB_DATABASE`, `DB_USERNAME`, `AWS_BUCKET`, ...) keep
their defaults unless you set them.

### What `ship release --tag` produces

```text
dist/ship/1.2.0/
├── docker-compose.yml   # no build:, registry images pinned by digest
├── .env                 # optional settings, mode 0600
├── images/app.tar       # one archive per unique project-owned image
├── release.json         # canonical ship-release manifest; no secret values
├── deploy-commands.sh   # optional; mode 0755
└── README.md            # exact deployment commands
```

The folder is private (0700), assembled under a temporary name and published
only after success. `release.json` is written last as the completeness marker.
An existing tag needs explicit `--force`; assembly failure preserves the previous
artifact. A release requires an explicit stable `name` in ship.json.

The manifest records builder/source/platform, immutable image IDs, archive hashes,
pulled images, service roles, named volumes, HTTP endpoints, environment names,
external networks, deploy argv and console commands. The contract is maintained
in [ship-ecosystem/spec](https://github.com/ship-ecosystem/spec).

Only project-built images are archived; database/cache images are digest-pinned
and require registry access on the destination. For example:

```sh
docker load -i images/app.tar
# Create any external networks recorded in release.json first.
sh deploy-commands.sh  # only when present; infrastructure first, then commands
docker compose up -d
```

With `--no-env`, supply destination settings through `.env` for Compose
interpolation and application startup. Public frontend values are compiled at
build time; changing runtime settings cannot change the built assets.

Runtime env files, private registry configuration, `.ship-secrets` and previous
releases are excluded from the build context. Secret values never enter
release.json. Deployment runs with Docker alone; Ship does not SSH to servers.

### CI/CD

The same commands, the same artifact:

```yaml
- run: uv tool install python-ship
- run: ship release --tag ${{ github.ref_name }}
- run: # upload dist/ship/${{ github.ref_name }} however your pipeline deploys
```

`ship release` fails immediately without `--tag` when it isn't attached to a
terminal, instead of prompting and hanging the pipeline.

## HTTPS / TLS

The app listens on plain HTTP on port 8000; Ship doesn't terminate TLS. Put a
TLS-terminating reverse proxy in front — one you already run (a load
balancer, Cloudflare, Caddy, Traefik, nginx) or one you add through the
override file. A proxy on the host can use `publishPorts: true`; for example,
with `APP_PORT=8000` in `.env.production` and DNS pointing at the host, this
Caddyfile serves the release over HTTPS:

```caddyfile
example.com {
    reverse_proxy 127.0.0.1:8000
}
```

Allow public traffic only to the proxy's ports, set `FORWARDED_ALLOW_IPS` so
the app trusts the proxy's forwarded scheme and client address, and configure
your framework's trusted hosts, secure cookies and HTTPS redirects. Serving
the bare published port to the internet means serving plain HTTP.

## Backing up data volumes

Every stateful service (PostgreSQL, MySQL, Redis, Meilisearch, the S3 stores)
keeps its data in a named Docker volume; `docker volume ls` lists them. A
release contains images and configuration, **not** that data. Ship doesn't
back volumes up; use your database's own tools, from the release directory:

```sh
docker compose exec -T postgres sh -c 'exec pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > postgres.dump
docker compose exec -T postgres sh -c 'exec pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --no-owner' < postgres.dump

docker compose exec -T mysql sh -c 'exec mysqldump -u"$MYSQL_USER" -p"$MYSQL_PASSWORD" "$MYSQL_DATABASE"' > mysql.sql
```

For Redis, Meilisearch and storage, use their snapshot procedures, or stop the
service and archive its volumes together (Garage has a data and a metadata
volume):

```sh
docker run --rm -v <project>_redis_data:/data -v "$PWD":/backup alpine tar czf /backup/redis-data.tar.gz -C /data .
```

Restore into fresh volumes with the same service version, and test a full
restore on a separate host. `ship down --volumes` deletes development volumes;
it is not a backup.

## Frontend dev server (Vite HMR)

Select `--frontend node`, then `ship npm install` and `ship npm run dev`. The
Node container publishes `${VITE_PORT:-5173}` on `127.0.0.1` — the same port
inside and outside — but Vite binds the container's loopback by default, which
the published port can't reach. Add this to `vite.config.js` (`ship init`
prints it whenever Vite is installed and the config doesn't bind a host yet):

```js
const port = Number(process.env.VITE_PORT ?? 5173);

export default defineConfig({
    server: {
        host: '0.0.0.0',   // bind inside the container, not just its loopback
        port,              // the port Ship publishes on the host
        strictPort: true,  // fail fast instead of silently picking an unpublished port
        origin: `http://localhost:${port}`, // asset URLs for pages your Python app renders
    },
});
```

That is all HMR needs. Vite's browser client opens its WebSocket to the host
and port it was loaded from, so open the dev server at
`http://localhost:5173`, or load `http://localhost:5173/@vite/client` and your
entry module from a template your app renders (as django-vite does). Vite allows `localhost` origins by default, so a page on
`APP_PORT` can load its modules cross-origin, and `origin` makes imported
assets resolve against Vite rather than your app. Leave out `hmr.host`: the
browser then reconnects to wherever the client came from.

File changes reach Vite's watcher directly on Linux and macOS. Docker Desktop
doesn't forward file events from Windows folders, so on Windows Ship sets
`CHOKIDAR_USEPOLLING=true` for the Node container. Under
[Mutagen](#faster-file-sync-on-windowsmacos-mutagen) the Node container gets
its own sync session instead, so events are native and polling is off.

Set `VITE_PORT` in `.env` to move both sides at once. Node isn't part of the
production stack. To compile assets into the production image, set
`nodeAssets` (`ship init --node-assets`), commit the selected tool’s lockfile, and give
`package.json` a `build` script that writes to `dist/`: the Dockerfile builds
them in a separate Node stage and copies `dist/` into the Python image, so
Node never reaches the runtime.

## File ownership in dev

On Linux, the development app runs as your own UID and GID (`hostUser`,
default `true`), so files the container writes into the bind-mounted project —
migrations, collected static files, a `uv.lock` — stay yours. Set
`"hostUser": false` to use the image's default user instead. On macOS and
Windows, Docker Desktop maps bind-mount ownership itself, and under
`SHIP_MUTAGEN` there's no bind mount, so the setting does nothing there.
Production is unaffected either way: it always runs as UID 10001.

## Debugging (debugpy)

The development app can reach your IDE at `host.docker.internal` on every
platform. To attach a debugger to the app instead, add `debugpy` to your
development dependencies, publish its port with an override file, and start
the server under it:

```yaml
# docker-compose.override.yml
services:
  app:
    ports:
      - "127.0.0.1:5678:5678"
    command: ["python", "-m", "debugpy", "--listen", "0.0.0.0:5678",
              "-m", "uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000", "--reload"]
```

Then attach your IDE to `localhost:5678`. Remove the override to go back to
the plain server.

## Faster file sync on Windows/macOS (Mutagen)

Docker Desktop's file-sharing layer makes bind mounts noticeably slower on
Windows and macOS than on Linux. [Mutagen](https://mutagen.io/) syncs the
project into the containers instead. It's opt-in and a per-machine choice —
pointless on Linux — so it's an environment variable, not a `ship.json` field:

```sh
SHIP_MUTAGEN=1 ship up
```

`ship up` creates a sync session for every container that mounts the project
(the app, each `processes` entry and Celery container, and the Node frontend)
after the stack starts, and waits for the first sync before reporting success;
`ship down` terminates them. Requires the [Mutagen CLI](https://mutagen.io/documentation/introduction/installation/)
on `PATH`. Virtual environments, `node_modules`, caches, build output, `.env`
files and VCS data are excluded — dependencies are installed into the image,
so run `ship up` again after changing them. Never applies in production.

## Running more than one project at once

Every generated Compose file carries a top-level `name:` (`ship.json`'s
`name`, or the sanitized directory name), which scopes networks and volumes,
and production uses the same stable project identity, following PHP Ship. Stop a
development stack before running production on the same daemon. Set `name`
explicitly when it must stay the same wherever the project is checked out.

Every published port has a variable, read from your shell or the project's
`.env`:

| Port | Variable | Default |
|---|---|---|
| App | `APP_PORT` | `8000` |
| Vite dev server | `VITE_PORT` | `5173` |
| Mailpit web UI | `MAILPIT_WEB_PORT` | `8025` |
| Silo console | `SILO_CONSOLE_PORT` | `9001` |

```sh
APP_PORT=8001 VITE_PORT=5174 ship up
```

Development bindings use `127.0.0.1`. In new production configurations,
Ship publishes the app on `${APP_PORT:-8000}`. Set `portPublishing.production`
to `[]` when the app should be reachable only from the Docker network.

## Customizing the stack

Ship generates `docker/ship/docker-compose.generated.yml` from `ship.json`.
Add your changes in a `docker-compose.override.yml`
(`compose.override.yaml` works too) at the project root instead — Compose's
own [merge rules](https://docs.docker.com/compose/how-tos/multiple-compose-files/merge/)
apply, and every development command picks it up:

```yaml
# docker-compose.override.yml
services:
  adminer:
    image: adminer:5
    ports:
      - "127.0.0.1:8099:8080"
```

Key overrides by the *renamed* service when you use `serviceNames`. The
override never applies to `ship build`/`ship release`. For the image itself,
edit `docker/ship/Dockerfile` directly — `ship init` keeps your edits unless you pass
`--force`.

## Extending ship

Third-party packages add services, framework adapters and web servers
without forking Ship. A package registers a Python entry point:

```toml
[project.entry-points."python_ship.services"]
custom = "ship_custom:CustomService"

[project.entry-points."python_ship.adapters"]
custom = "ship_custom:CustomAdapter"

[project.entry-points."python_ship.servers"]
custom = "ship_custom:CustomServer"
```

Install it next to the `ship` command (`uv tool install python-ship --with
ship-custom`) and select it by entry point name:

```json
{
    "extensions": ["custom"],
    "services": {"custom-group": "custom"}
}
```

Nothing loads unless `extensions` names it. A missing, duplicate or broken
extension is a configuration error naming the extension. The contracts —
`ServiceDefinition`, `FrameworkAdapter`, `WebServer`, and the optional
`ProvidesDatabaseShell`/`ValidatesConfiguration`/`DescribesRelease`/`SuggestsProcesses`/`ExposesHttp` — are typed protocols in
[`python_ship.contracts`](https://github.com/ship-ecosystem/python-ship/blob/main/src/python_ship/contracts.py).
Framework adapters can supply service providers through `services()`, env-file
defaults through `environment_defaults(config, root, environment)`, and setup
instructions through `setup_advice(config, root)`. Setup advice uses `SetupAdvice`
entries. Set `before_up=True` to show an instruction again at startup.
See [`docs/adding-a-service.md`](https://github.com/ship-ecosystem/python-ship/blob/main/docs/adding-a-service.md)
for a worked example, and the installable
[service](https://github.com/ship-ecosystem/python-ship/tree/main/examples/community-service) and
[adapter](https://github.com/ship-ecosystem/python-ship/tree/main/examples/community-adapter) examples.

## Architecture

- [`contracts.py`](https://github.com/ship-ecosystem/python-ship/blob/main/src/python_ship/contracts.py) —
  the public extension points and the `ServiceContext` each service receives.
- [`compose.py`](https://github.com/ship-ecosystem/python-ship/blob/main/src/python_ship/compose.py) —
  merges selected services' fragments into the development and production
  Compose models. Fragments merge rather than overwrite; a real conflict is
  an error, not a silent winner.
- [`config.py`](https://github.com/ship-ecosystem/python-ship/blob/main/src/python_ship/config.py) —
  reads and validates `ship.json`, reporting every problem at once.
- [`plugins.py`](https://github.com/ship-ecosystem/python-ship/blob/main/src/python_ship/plugins.py) —
  resolves `extensions` into adapters, services and servers.
- [`release.py`](https://github.com/ship-ecosystem/python-ship/blob/main/src/python_ship/release.py) —
  plans unique images and assembles the release artifact.
- [`templates/Dockerfile`](https://github.com/ship-ecosystem/python-ship/blob/main/src/python_ship/templates/Dockerfile) —
  multi-stage: `base` (with the security check), `builder`, `production` and
  `development`, plus an `assets` stage with `nodeAssets`.

## Contributing

See [adding a service](docs/adding-a-service.md) for service and adapter interfaces.

```sh
python scripts/check_local.py   # Ruff, mypy, unit tests, then build and smoke-test both distributions
SHIP_DOCKER_TEST=1 python -m unittest tests.test_docker_development tests.test_docker_services
SHIP_PRODUCTION_DOCKER_TEST=1 python -m unittest tests.test_docker_production
SHIP_RELEASE_DOCKER_TEST=1 python -m unittest tests.test_docker_release
```

The Docker suites create and remove their own containers, volumes, networks
and images. Maintainers publish with [`docs/releasing.md`](https://github.com/ship-ecosystem/python-ship/blob/main/docs/releasing.md).

## License

MIT. See [`LICENSE.md`](https://github.com/ship-ecosystem/python-ship/blob/main/LICENSE.md).
