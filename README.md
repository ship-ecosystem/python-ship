# python-ship

[![Quality](https://github.com/ship-ecosystem/python-ship/actions/workflows/quality.yml/badge.svg)](https://github.com/ship-ecosystem/python-ship/actions/workflows/quality.yml)
[![Docker integration](https://github.com/ship-ecosystem/python-ship/actions/workflows/docker-integration.yml/badge.svg)](https://github.com/ship-ecosystem/python-ship/actions/workflows/docker-integration.yml)
[![PyPI Version](https://img.shields.io/pypi/v/python-ship)](https://pypi.org/project/python-ship/)
[![Python Versions](https://img.shields.io/pypi/pyversions/python-ship)](https://pypi.org/project/python-ship/)
[![PyPI Downloads](https://img.shields.io/pypi/dm/python-ship)](https://pypistats.org/packages/python-ship)
[![License](https://img.shields.io/pypi/l/python-ship)](https://github.com/ship-ecosystem/python-ship/blob/main/LICENSE.md)

A cross-platform Docker development environment and portable production
release builder for Python web apps. Ship supports Django, FastAPI, Flask,
and plain ASGI or WSGI apps, with Uvicorn, Hypercorn, Gunicorn, and Granian.
Community packages can add frameworks, servers, or services.

Python Ship and [PHP Ship](https://github.com/ship-ecosystem/php-ship) share
the same CLI workflow, `ship.json` vocabulary, and portable release format.

## Contents

- [Why not just write a Compose file?](#why-not-just-write-a-compose-file)
- [Requirements](#requirements)
- [Quick start](#quick-start)
  - [Upgrading the project layout](#upgrading-the-project-layout)
  - [Choosing services](#choosing-services)
- [Commands](#commands)
  - [Image build output](#image-build-output)
  - [Running setup commands before startup](#running-setup-commands-before-startup)
- [Services](#services)
  - [Broadcasting](#broadcasting)
  - [Web servers and app entry points](#web-servers-asgi-and-wsgi)
  - [Browser testing](#browser-testing-testing)
- [Configuration (`ship.json`)](#configuration-shipjson)
  - [Persisting application state](#persisting-application-state)
  - [Adding a service later](#adding-a-service-later)
  - [Multiple instances of a service](#multiple-instances-of-a-service)
  - [Custom service names and an external network](#custom-service-names-and-an-external-network)
- [Dependencies and `ship uv`](#dependencies-and-ship-uv)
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
uv tool install python-ship
cd your-project
ship init
ship up
```

Open the URL printed by `ship up`, normally `http://127.0.0.1:8000`. Run
`ship manage migrate` if a Django project needs migrations, and `ship down`
when you finish.

`ship init` detects Django, FastAPI and Flask, including Flask app factories,
then suggests an import target and compatible web server. To start from an
empty directory, use a [plain ASGI or WSGI example](docs/standalone-runtimes.md).
You can install the CLI with `pipx install python-ship`, or add it to a uv
project with `uv add --dev python-ship` and run commands as `uv run ship ...`.

Commit `ship.json`, the published files under `docker/ship/`, the project-root
`ship` launcher, and `.env.example`. Use the installed CLI or run the launcher
as `./ship` on Linux and macOS or `python ship` on Windows.

For scripts and CI, use `--no-interaction` (`-n`) with explicit choices.

```sh
ship init -n --framework django --app project.asgi:application \
  --server hypercorn --database postgres --cache redis
```

### Upgrading the project layout

Move any old `ship/` directory aside before running `ship init`. Reapply
your customizations to the files under `docker/ship/` and update any Compose
override paths. See the [upgrade guide](docs/upgrading.md) for details.

### Choosing services

The wizard asks for the project name, framework and app target, then offers
servers compatible with the app's interface. Select the kinds of service you
need, then choose one provider per selected kind. Each provider list ends with
**None**. The wizard offers [named instances](#multiple-instances-of-a-service)
for eligible services in a separate step.

Ship also asks about Python, Compose service names, production processes,
external networks, and the host ports to publish in each environment. New
projects start with Python 3.14 and the app's HTTP port published in both
development and production. Review the summary before writing changes. In the
terminal wizard, press **Ctrl+U** to return to the previous prompt.

After confirmation, the wizard shows a table for each environment file with
its values, the service or group that uses each key, and what changed.
Credentials appear masked.

| File | What Ship fills in |
|---|---|
| `.env` | Development defaults, managed connection settings such as `DB_HOST`, and selected host ports. If the file is missing, Ship starts with `.env.example` when available. |
| `.env.example` | Known connection defaults and blank placeholders for credentials and custom values. |
| `.env.production` | Production connection settings and placeholders for required credentials. Ship omits settings used only by development tools. |

Ship preserves configurable credentials and suggests the Python client
packages your selected services need. Add them to your application
dependencies and rebuild with `ship up`. Use [Production releases](#production-releases)
when you are ready to build a deployment.

## Commands

Run `ship --help` for the grouped command list or `ship help <command>` for
options and examples.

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
| `ship check` | Validates `ship.json`, published files, both Compose models, and required production settings without Docker. Groups errors and warnings. |
| `ship doctor` | Shows project and runtime versions, published templates, and a color-coded table of development service states, health, images, and ports. Lists problems with recovery commands. |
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

### Running setup commands before startup

After `ship init`, use `ship run` for commands that need your development
Python or Node environment. The temporary container mounts the project, so
files it writes there persist. Ship passes through command output and exit
status, and removes the container when the command exits. It starts without
dependent services or published ports. Run migrations and other commands
that need the database after `ship up`.

```sh
ship run python --version
ship run --env DJANGO_SETTINGS_MODULE=project.settings -- python manage.py check
ship run npm ci  # with the Node service selected and a package-lock.json
ship up
```

Frontend setup commands such as `ship npm ci` can also use a disposable Node
container when the frontend service is stopped.

## Services

`ship init` selects one provider per group. Use
[`additionalServices`](#multiple-instances-of-a-service) for extra named
instances of supported providers. Ship creates containers, adds health checks
where available, and supplies connection settings. Your app declares its
client dependencies and connects using those settings.

### Databases (`database`)

| Service | Wired automatically | Still needed in the app |
|---|---|---|
| PostgreSQL (`postgres`, alias `pgsql`) | `DB_HOST`, `DB_PORT`, `DB_DATABASE`, `DB_USERNAME`, `DB_PASSWORD` and `ship db` | A driver such as `psycopg[binary]` |
| MySQL (`mysql`) | The `DB_*` settings, a separate root credential, and `ship db` | A driver such as `mysqlclient` or `PyMySQL` |
| MariaDB (`mariadb`) | The `DB_*` settings, a separate root credential, and `ship db` | A MySQL/MariaDB driver |
| MongoDB (`mongodb`) | Separate app and admin users, `MONGODB_DATABASE`, and an encoded `MONGODB_URI` at app startup | A client such as `pymongo` and your framework's MongoDB backend, if needed |
| SQL Server (`sqlserver`) | An application database and login, `DB_*` settings, and `ship db`. The image uses linux/amd64 and defaults to Developer edition. | A driver such as `pymssql` or `pyodbc` with its native driver. Set `MSSQL_PID` in `.env.production` to select the edition for deployment. |
| ClickHouse (`clickhouse`) | `CLICKHOUSE_*` settings, an authenticated `ship db` console, and a persistent volume | A driver such as `clickhouse-connect` over HTTP or `clickhouse-driver` for the native protocol. Set `CLICKHOUSE_PASSWORD` in `.env.production` |

ClickHouse uses HTTP on `CLICKHOUSE_HTTP_URL` (8123) and the native protocol
on `CLICKHOUSE_HOST` and `CLICKHOUSE_PORT` (9000). Pass `CLICKHOUSE_DB`,
`CLICKHOUSE_USER`, and `CLICKHOUSE_PASSWORD` to the client. Add a named
instance to keep another primary database. [ClickHouse Python integration](https://clickhouse.com/integrations/python)

```sh
ship init --no-interaction --database postgres --additional-service database=clickhouse:warehouse
ship up
ship db warehouse
```

The named instance uses `WAREHOUSE_CLICKHOUSE_*` variables, including the
required `WAREHOUSE_CLICKHOUSE_PASSWORD` in `.env.production`. Select the
HTTP or native port in port publishing when a host client needs access.

For example, Django can configure PostgreSQL and Redis from the container's
environment in `settings.py`.

```python
import os

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "HOST": os.environ["DB_HOST"],
        "PORT": os.environ["DB_PORT"],
        "NAME": os.environ["DB_DATABASE"],
        "USER": os.environ["DB_USERNAME"],
        "PASSWORD": os.environ["DB_PASSWORD"],
    }
}
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": os.environ["REDIS_URL"],
    }
}
```

FastAPI, Flask, and plain apps can pass the same settings directly to their
clients. See the working [Django](tests/fixtures/django_app) and
[FastAPI](tests/fixtures/fastapi_app) examples used in the Docker tests.

### Cache (`cache`)

| Service | Wired automatically | Still needed in the app |
|---|---|---|
| Redis (`redis`) | `REDIS_URL`, `REDIS_HOST`, `REDIS_PORT`, and persistent storage | The `redis` client |
| Valkey (`valkey`) | The same Redis-compatible settings and persistent storage | A Redis-compatible client |
| Memcached (`memcached`) | `MEMCACHED_HOST` and `MEMCACHED_PORT` | A client such as `pymemcache`. Use it for ephemeral cache data. |

### Search (`search`)

| Service | Wired automatically | Still needed in the app |
|---|---|---|
| Meilisearch (`meilisearch`) | `MEILISEARCH_URL`, `MEILISEARCH_HOST` and `MEILISEARCH_KEY` | A Meilisearch client or an HTTP client |
| Elasticsearch (`elasticsearch`) | An authenticated single-node service with `ELASTICSEARCH_HOST`, `ELASTICSEARCH_USERNAME` and `ELASTICSEARCH_PASSWORD` | An Elasticsearch client and enough host resources for the search node |
| Typesense (`typesense`) | Persistent storage and `TYPESENSE_HOST`, `TYPESENSE_PORT`, `TYPESENSE_PROTOCOL` and `TYPESENSE_API_KEY` | A Typesense or HTTP client and the application's collection schemas |

### Object storage (`storage`)

| Service | Wired automatically | Still needed in the app |
|---|---|---|
| Garage (`garage`) | An S3 endpoint with a default key and bucket | An S3 client |
| SeaweedFS (`seaweedfs`), RustFS (`rustfs`), Silo (`silo`) | Authenticated S3 endpoints, with a development console for Silo when published | An S3 client. Create the bucket named by `AWS_BUCKET` before storing objects. |

All four provide `AWS_ENDPOINT`, `AWS_USE_PATH_STYLE_ENDPOINT`,
`AWS_DEFAULT_REGION`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` and
`AWS_BUCKET`. With boto3, set the endpoint explicitly and use path-style
addressing.

```python
import os

import boto3
from botocore.config import Config

s3 = boto3.client(
    "s3",
    endpoint_url=os.environ["AWS_ENDPOINT"],
    config=Config(s3={"addressing_style": "path"}),
)
```

#### Silo on older CPUs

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

### Mail (`mail`)

| Service | Wired automatically | Still needed in the app |
|---|---|---|
| Mailpit (`mailpit`) | `MAIL_HOST` and `MAIL_PORT` for SMTP. Its development web UI defaults to `127.0.0.1:8025` when published. | Point your framework's mail settings or Python's `smtplib` at the SMTP address. |

### Message broker (`broker`) and background workers (`tasks`)

| Service | Wired automatically | Still needed in the app |
|---|---|---|
| RabbitMQ (`rabbitmq`) | `AMQP_URL` and `RABBITMQ_*` connection settings. Its development management UI defaults to `127.0.0.1:15672` when published. | An AMQP client such as `kombu` or `pika`, or Celery |
| Celery (`celery`) | A worker using the app image, with `CELERY_APP`, `CELERY_BROKER_URL` and `CELERY_RESULT_BACKEND` | Celery and your task definitions. See [Background tasks](#background-tasks-celery). |

### Broadcasting

| Service | Wired automatically | Still needed in the app |
|---|---|---|
| Centrifugo (`centrifugo`) | Internal `CENTRIFUGO_URL`, API key and token secret, and browser WebSocket address `VITE_CENTRIFUGO_URL`. Its development endpoint defaults to `127.0.0.1:8001` when published. | Publish from the backend and supply authorized connection tokens to browser clients. |
| Mercure (`mercure`) | A Server-Sent Events hub with internal `MERCURE_URL`, browser-facing `MERCURE_PUBLIC_URL`, and signing settings. Its development endpoint defaults to `localhost:8002` when published. | Publish through the hub with a signed token and subscribe in the browser with an SSE client. |

#### Connecting to Centrifugo

Post JSON with a `channel` and `data` to `CENTRIFUGO_URL` plus
`/api/publish`. Send `CENTRIFUGO_API_KEY` in the `X-API-Key` header and check
the body for an `error` field. The backend signs client connection tokens
using `CENTRIFUGO_TOKEN_SECRET`. Browser clients connect to
`VITE_CENTRIFUGO_URL` and subscribe to channels your application authorizes.
[Centrifugo server API](https://centrifugal.dev/docs/server/server_api)

Set `CENTRIFUGO_API_KEY`, `CENTRIFUGO_TOKEN_SECRET` and a space-separated
`CENTRIFUGO_ALLOWED_ORIGINS` in `.env.production`. Point the browser at your
public `wss://` endpoint and route WebSockets to Centrifugo's container port
`8000`.

#### Centrifugo with Redis

Centrifugo uses its in-memory engine by default. To share broadcasts across
several Centrifugo servers, set `CENTRIFUGO_ENGINE=redis` in `.env` or
`.env.production`. Ship derives the Redis address from the selected Redis
or Valkey cache, including a custom Compose service name. Set
`CENTRIFUGO_REDIS_ADDRESS` explicitly for an external server and to make
multiple Centrifugo deployments use the same Redis instance.

#### Connecting to Mercure

Publish form-encoded `topic` and `data` fields to `MERCURE_URL` with a bearer
token that grants publication on that topic. Use `MERCURE_JWT_ISSUER` as the
token issuer and `MERCURE_PUBLIC_URL` as its audience. Browser clients
subscribe at `MERCURE_PUBLIC_URL`. Development allows anonymous subscriptions
to public updates. [Mercure token authorization](https://mercure.rocks/docs/concepts/authorization)

In `.env.production`, set `MERCURE_PUBLIC_URL` to a public HTTPS URL ending
in `/.well-known/mercure`, set `MERCURE_JWT_ISSUER` and
`MERCURE_JWT_SECRET`, and list app origins in `MERCURE_ALLOWED_ORIGINS`.
Production subscriptions require a token. Route the public URL to port
`80` on the hub and configure the reverse proxy to stream responses.
[Mercure reverse proxy guide](https://mercure.rocks/docs/deployment/reverse-proxy)

### Web servers: ASGI and WSGI

`ship init` offers servers that match the application interface. Ship
installs the selected server and enables reload in development. The server
binds to `0.0.0.0:8000` inside the container in both environments.

| App | Interface | Available servers |
|---|---|---|
| FastAPI, Django's `project.asgi:application`, or a plain ASGI callable | ASGI | Uvicorn (recommended), Granian, Hypercorn |
| Flask, Django's `project.wsgi:application`, or a plain WSGI callable | WSGI | Gunicorn (recommended), Granian |

Choose a server with `ship init --server hypercorn` or Ship's `server`
setting in `ship.json`. See the
[runtime guide](docs/standalone-runtimes.md) for copyable entry points,
server options, and production settings.

### Browser testing (`testing`)

| Service | Wired automatically | Still needed in the app |
|---|---|---|
| Selenium (`selenium`) | A Chromium grid with `SELENIUM_REMOTE_URL` and `APP_URL` | Install the Python `selenium` client and connect to the remote grid. |
| Playwright (`playwright`) | A remote browser server with `PLAYWRIGHT_WS_URL`, `PW_TEST_CONNECT_WS_ENDPOINT` and `PLAYWRIGHT_BASE_URL` | Match the Python Playwright client version to the browser image. |
| Cypress (`cypress`) | An on-demand container with the project mounted at `/e2e` and `CYPRESS_BASE_URL` set | Add a Cypress config and specs, then run `ship test`. |

Browser tests use the internal address `http://ship-app.test:8000` with
the selected testing service. Run `ship test` for Cypress. For Selenium
and Playwright, the same command runs pytest in the app, so declare pytest
and your browser client in the project's dev dependencies.

### Frontend (`frontend`)

Select Node (`node`) to run npm, pnpm or Yarn and Vite in a separate
development container. See [Vite HMR](#frontend-dev-server-vite-hmr) for setup
and the required port mapping. The Node image follows the `node` field in
`ship.json`. Set `nodeAssets` to build frontend assets into the production
image.

#### JavaScript package managers

Ship defaults to npm. A pnpm or Yarn project pins its tool in
`package.json` using an exact `packageManager` value and commits the matching
lockfile. Modern Yarn also needs `nodeLinker: node-modules` in `.yarnrc.yml`.

Run `ship package-manager pnpm@VERSION` with the exact version you want
to switch tools. The command asks before replacing lockfiles and reinstalling
dependencies. The `ship npm`, `ship pnpm` and `ship yarn` proxies check the
project's selection.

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
- `appVolumes` — named volume mounts for [persistent application state](#persisting-application-state).
- `name` — the Compose project name; defaults to the directory name. See
  [Running more than one project at once](#running-more-than-one-project-at-once).
- `siloImage` — `"standard"` (default, omitted) or `"distroless"`. See
  [Silo on older CPUs](#silo-on-older-cpus).
- `portPublishing` — selects generated host ports independently for development
  and production. When omitted, development uses its default mappings and
  production publishes no ports. Use the Compose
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

### Persisting application state

Use `appVolumes` in `ship.json` for files the application writes and needs
across releases, such as browser profiles or uploads.

```json
{
  "app": "main:app",
  "appVolumes": {
    "browser_profiles": "/app/storage/browser-profiles"
  }
}
```

The app, its Ship-managed processes and its deploy commands share these named
volumes. Docker scopes them to the Compose project. Use distinct project
names when you need separate development and production state on the same
Docker host. Mount data under distinct, non-overlapping subdirectories of
`/app`. A mount hides any code or assets already at that path. Keep the
Compose project name and volume name stable across deploys, and back up the
volume separately from the release artifact.

If your project has an older Dockerfile, review your edits and run
`ship init --force` to publish the template that prepares writable mount
directories for the app user.

### Adding a service later

Add the entry to `ship.json`'s `services` (e.g. `"cache": "redis"`) and run
`ship up` — it reads `ship.json` fresh every time. The exception is Garage,
which needs build files in `docker/ship/garage/`; add that one by re-running
`ship init`.

Re-running `ship init` works for every service. Every prompt defaults to the
current selection, so pressing Enter keeps it. Settings such as `appVolumes`,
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
`ship init` and `ship check` warn when it differs from what's installed.

### Multiple instances of a service

`services` holds one selection per group. For a second database, a second
Redis kept apart from the default cache, or a second bucket store, add a
named instance:

```json
"additionalServices": [
    {"group": "database", "service": "postgres", "name": "analytics"}
]
```

`ship init` asks whether to add a named instance after the primary service
menus. You can continue there with only named instances. When you leave both
sets empty, choose **Use only the app** or **Choose services** to reopen the
picker.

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
  the `builder` → `production` stages of `docker/ship/Dockerfile`. Use [appVolumes](#persisting-application-state)
  for persistent application files.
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

- **`ship init`, `ship check` and every command that generates a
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
`ship check`, `build` and `release` reject missing required credentials
and known development defaults. The release copies the file privately unless
`--no-env` is requested. With no required settings, an absent file is allowed.

Selected services' secrets (`DB_PASSWORD`, `DB_ROOT_PASSWORD`,
`MEILISEARCH_KEY`, `AWS_SECRET_ACCESS_KEY`, `GARAGE_RPC_SECRET`,
`GARAGE_ADMIN_TOKEN`, each with its instance prefix where one applies) are
*required* in production: Compose itself refuses to start without them, and
`ship check`/`ship build`/`ship release` check before Docker is invoked
— reporting a missing value, or one still set to a development default such
as `ship`. Non-secret settings (`DB_DATABASE`, `DB_USERNAME`, `AWS_BUCKET`, ...) keep
their defaults unless you set them.

<a id="what-ship-release---tag-produces"></a>

### Release artifact contents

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
override file. For a proxy on the host, include `app:8000` in
`portPublishing.production`. With `APP_PORT=8000` in `.env.production` and DNS pointing at the host, this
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
| RabbitMQ management UI | `RABBITMQ_MANAGEMENT_PORT` | `15672` |
| Centrifugo | `CENTRIFUGO_PORT` | `8001` |
| Mercure | `MERCURE_PORT` | `8002` |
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
