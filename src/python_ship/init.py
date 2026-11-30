"""`ship init`: pick services, write ship.json and publish project Docker files."""

from __future__ import annotations

from dataclasses import dataclass, replace
import json
from pathlib import Path
import re
import sys
from typing import Any

import typer

from . import __version__, terminal, wizard
from .capabilities import process_suggestions, setup_advice
from .compose import app_interface, build_compose, project_name
from .config import (
    INSTANCE_NAME,
    SERVICE_NAME,
    SILO_IMAGES,
    AdditionalService,
    ConfigError,
    ShipConfig,
)
from .contracts import FrameworkAdapter
from .environment import ENV_FILES, ensure_environment, environment_rows, environment_warnings
from .layout import DOCKER_DIRECTORY, archive_legacy_directory, publish_launcher
from .plugins import Registry, load_extensions, supports_named_instances
from .ports import Port, available_ports, port_number, suggest_ports
from .production import read_env
from .security import NEW_PROJECT_PYTHON, problem_with
from .service_setup import dependency_advice
from .stubs import asset_stub_problem, publish_stubs, server_stub_problem, stub_version_warning
from .uv import require_uv

NONE = "none"
# Groups `ship init` asks about, in order, with the label used in its prompt.
GROUPS = {
    "database": "database",
    "cache": "cache",
    "broker": "message broker",
    "tasks": "background task queue",
    "storage": "object storage",
    "search": "search engine",
    "mail": "mail capture service",
    "broadcasting": "real-time server",
    "testing": "browser testing driver",
    "frontend": "frontend toolchain",
}

DOCKERIGNORE = (
    ".ship-secrets/\n.env\n.env.*\n!.env.example\n"
    "**/.env\n**/.env.*\n**/.venv\n**/__pycache__\n"
    "**/*.pem\n**/*.key\n**/id_rsa\n**/id_ed25519\nsecrets/\n"
    "node_modules/\n**/node_modules/\nstaticfiles/\n"
    ".npmrc\n**/.npmrc\nauth.json\n**/auth.json\n"
    ".git\ndist/\nship/docker-compose.generated.yml\nship/docker-compose.production.yml\n"
    "docker/ship/docker-compose.generated.yml\ndocker/ship/docker-compose.production.yml\ndocker/ship-legacy/\n"
)
# Re-applied as the file's last lines before every production build, so a hand-edited
# .dockerignore can't re-include a secret or an earlier release into the next image.
RELEASE_IGNORE_GUARD = (
    "# python-ship release guard\n.ship-secrets/\n"
    ".env\n.env.*\n**/.env\n**/.env.*\n"
    "dist/ship/\n.npmrc\n**/.npmrc\nauth.json\n**/auth.json\n"
)
GITIGNORE = (
    "/.ship-secrets/",
    "/.env.production",
    "/dist/ship/",
    "/ship/docker-compose.generated.yml",
    "/ship/docker-compose.production.yml",
    "/docker/ship/docker-compose.generated.yml",
    "/docker/ship/docker-compose.production.yml",
    "/docker/ship-legacy/",
)

VITE_SNIPPET = """\
const port = Number(process.env.VITE_PORT ?? 5173);

export default defineConfig({
    // ...
    server: {
        host: '0.0.0.0',   // bind inside the container, not just its loopback
        port,              // the port Ship publishes on the host
        strictPort: true,  // fail fast instead of silently picking an unpublished port
        origin: `http://localhost:${port}`, // asset URLs for pages your Python app renders
    },
});"""


@dataclass
class InitOptions:
    node: str | None = None
    name: str | None = None
    additional: list[str] | None = None
    remove_instances: list[str] | None = None
    process_options: list[str] | None = None
    remove_processes: list[str] | None = None
    networks: list[str] | None = None
    deploy: list[str] | None = None
    clear_networks: bool = False
    app: str | None = None
    framework: str | None = None
    server: str | None = None
    python: str | None = None
    selections: dict[str, str | None] | None = None
    silo_image: str | None = None
    node_assets: bool | None = None
    force: bool = False
    interactive: bool = False


def _article(noun: str) -> str:
    return "an" if noun[:1].lower() in "aeiou" else "a"


def interactive_terminal() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


def select(label: str, choices: dict[str, str], default: str | None = None) -> str:
    """A numbered picker; accepts the number, the key or the label."""
    session = wizard.active.get()
    if session and session.rich:
        return session.ask("select", label, default if default in choices else next(iter(choices)), choices)
    keys = list(choices)
    default = default if default in choices else keys[0]
    typer.echo(f"\n{label}:")
    for index, key in enumerate(keys, 1):
        marker = "*" if key == default else " "
        typer.echo(f" {marker} [{index}] {choices[key]}")
    while True:
        answer = str(wizard.prompt(label, default=str(keys.index(default) + 1))).strip()
        if answer.isdigit() and 1 <= int(answer) <= len(keys):
            return keys[int(answer) - 1]
        for key, text in choices.items():
            if answer.lower() in (key.lower(), text.lower()):
                return key
        typer.echo(f"{answer!r} is not a valid choice.", err=True)


def _detect_framework(registry: Registry, root: Path) -> FrameworkAdapter:
    # Specific frameworks first; the generic adapter detects everything.
    adapters = sorted(registry.adapters.values(), key=lambda adapter: adapter.key == "generic")
    for adapter in adapters:
        try:
            if adapter.detect(root):
                return adapter
        except Exception:
            continue
    return registry.adapters["generic"]


def _default_app(adapter: FrameworkAdapter, root: Path) -> str | None:
    try:
        target = adapter.default_app(root)
    except Exception:
        return None
    return target if isinstance(target, str) and target else None


def _groups(registry: Registry) -> dict[str, str]:
    groups = dict(GROUPS)
    for service in registry.services.values():
        groups.setdefault(service.group, service.group)
    return groups


def _select_many(label: str, choices: dict[str, str], defaults: list[str]) -> list[str]:
    session = wizard.active.get()
    if session and session.rich:
        return list(session.ask("checkbox", label, defaults, choices))

    typer.echo(f"\n{label}:")
    aliases = {}
    for index, (key, text) in enumerate(choices.items(), 1):
        typer.echo(f"  [{index}] {text}")
        aliases.update({str(index): key, key.casefold(): key, text.casefold(): key})
    none = str(len(choices) + 1)
    typer.echo(f"  [{none}] None")
    while True:
        answer = str(wizard.prompt(f"{label} (comma-separated, or none)", default=",".join(defaults) or NONE))
        items = [item.strip().casefold() for item in answer.split(",")]
        if items in ([NONE], [none]):
            return []
        if all(item in aliases for item in items):
            return list(dict.fromkeys(aliases[item] for item in items))
        typer.echo("Choose by number or name, or enter none.", err=True)


def _prompt_additional(
    groups: dict[str, str], choices: dict[str, dict[str, str]], existing: list[AdditionalService], *, has_primary: bool,
) -> list[AdditionalService]:
    additional = [entry for entry in existing if wizard.confirm(f"Keep instance {entry.name} ({entry.service})?", default=True)]
    used = {entry.name for entry in additional}
    while choices:
        if additional:
            question = "Add another named service instance?"
        elif has_primary:
            question = "Add another service as a named instance?"
        else:
            question = "Add a named service instance?"
        if not wizard.confirm(question, default=False):
            break
        group = select("Which kind of service?", groups)
        service = select("Which one?", choices[group])
        while True:
            name = str(wizard.prompt(
                "Name this instance (its env var prefix and Compose service suffix, e.g. \"analytics\")"
            )).strip().lower()
            if not INSTANCE_NAME.fullmatch(name):
                typer.echo(f"\"{name}\" must use lowercase letters, digits and underscores, starting with a letter.", err=True)
            elif name in used:
                typer.echo(f"\"{name}\" is already used; pick a different name.", err=True)
            else:
                break
        used.add(name)
        additional.append(AdditionalService(group, service, name))
    return additional


def _resolve_services(base: ShipConfig, options: InitOptions, registry: Registry) -> tuple[dict[str, str], list[AdditionalService]]:
    groups = _groups(registry)
    primary = {group: {item.key: item.label for item in registry.in_group(group)} for group in groups}
    named: dict[str, dict[str, str]] = {}
    for group, choices in primary.items():
        eligible = {key: label for key, label in choices.items() if supports_named_instances(registry.services[key])}
        if eligible:
            named[group] = eligible
    named_groups = {group: groups[group] for group in named}
    flags = options.selections or {}
    kinds = {group: groups[group] for group, choices in primary.items() if choices and flags.get(group) is None}
    defaults = [group for group in kinds if base.services.get(group) in primary[group]]

    existing = [entry for entry in base.additional_services if entry.name not in (options.remove_instances or [])]
    for raw in options.additional or []:
        try:
            group, rest = raw.split("=", 1)
            service, instance = rest.split(":", 1)
        except ValueError as exc:
            raise ConfigError("--additional-service requires GROUP=PROVIDER:NAME.") from exc
        existing.append(AdditionalService(group, service, instance))

    session = wizard.active.get()
    checkpoint = session.cursor if session else 0
    while True:
        services = {} if options.interactive else dict(base.services)
        selected = _select_many("Select kinds of service", kinds, defaults) if options.interactive and kinds else []
        for group, providers in primary.items():
            answer = flags.get(group)
            if answer is not None and answer != NONE and answer not in providers:
                raise ConfigError(f"Unknown {group} service {answer!r}; use one of {', '.join([*providers, NONE])}.")
            if answer is None and group in selected:
                label = groups[group]
                answer = select(f"Select {_article(label)} {label}", {**providers, NONE: "None"}, base.services.get(group, NONE))
            if answer == NONE:
                services.pop(group, None)
            elif answer is not None:
                services[group] = answer

        if not options.interactive:
            return services, existing
        additional = existing
        if existing or named:
            additional = _prompt_additional(named_groups, named, existing, has_primary=bool(services))
        if services or additional or not kinds:
            return services, additional
        if select("Set up this project with just the app?", {"app-only": "Use only the app", "choose-services": "Choose services"}) == "app-only":
            return services, additional
        if session:
            session.restart_from(checkpoint)


def _prompt_silo_image(current: str) -> str:
    typer.echo(
        "\nSilo publishes two images of the same release. The standard one is built on RHEL 9, which\n"
        "requires a CPU with the x86-64-v2 instruction set: on an older CPU, or a virtual machine that\n"
        "exposes a generic CPU model, its container fails to start. The distroless one has no such\n"
        "requirement, but no shell either, so `ship shell` can't open one in it.\n"
        "Pick distroless if any machine that will run this stack (yours, a teammate's, the production\n"
        "server) might be affected. On Linux, check a machine with:\n"
        "    /lib64/ld-linux-x86-64.so.2 --help | grep x86-64-v2\n"
        "You can switch later with ship.json's \"siloImage\"; both images use the same data volume."
    )
    return select("Which Silo image?", {
        "standard": "Standard (needs an x86-64-v2 CPU)",
        "distroless": "Distroless (any CPU, no shell)",
    }, current)


def _prompt_python(current: str) -> str:
    while True:
        answer = str(wizard.prompt("Python version", default=current)).strip()
        problem = problem_with(answer)
        if problem is None:
            return answer
        typer.echo(problem, err=True)


def _silo_selected(services: dict[str, str], additional: list[AdditionalService]) -> bool:
    return services.get("storage") == "silo" or any(entry.service == "silo" for entry in additional)


def _prompt_service_names(config: ShipConfig, name: str) -> dict[str, str]:
    defaults = list(dict.fromkeys([
        "app", *config.services.values(), *(f"{entry.service}-{entry.name}" for entry in config.additional_services),
    ]))
    names = {key: config.service_names[key] for key in defaults if key in config.service_names}
    typer.echo('Docker Compose uses the app service name as a hostname. Keep the default "app" if you are unsure. '
               f'Use a unique name such as "{name}-app" when sharing a Docker network with other projects.')
    for key in defaults:
        current = names.get(key, key)
        taken = {names.get(other, other) for other in defaults if other != key} | config.processes.keys()
        label = "App service name" if key == "app" else f"Compose service name for {key}"
        while True:
            answer = str(wizard.prompt(label, default=current)).strip() or current
            if answer != key and not SERVICE_NAME.fullmatch(answer):
                typer.echo("Use lowercase letters and digits, with words separated by a hyphen or underscore.", err=True)
            elif answer in taken:
                typer.echo(f'The name "{answer}" is already used by a service or process in this project.', err=True)
            else:
                break
        names[key] = answer
    return {key: value for key, value in names.items() if key != value}


def _port_label(port: Port, config: ShipConfig) -> str:
    if port.variable == "APP_PORT":
        return f"App HTTP ({port.service})"
    if port.variable == "VITE_PORT":
        return f"Vite ({port.service})"
    original = next((key for key, name in config.service_names.items() if name == port.service), port.service)
    provider = next((entry.service for entry in config.additional_services if f"{entry.service}-{entry.name}" == original), original)
    label = {
        ("garage", 3900): "Garage S3 API", ("garage", 3903): "Garage admin UI and API",
        ("seaweedfs", 8333): "SeaweedFS S3 API", ("seaweedfs", 8888): "SeaweedFS filer UI",
        ("meilisearch", 7700): "Meilisearch API and search preview",
    }.get((provider, port.target))
    return f"{label} ({port.service})" if label else port.service


def _host_ports(ports: list[Port], config: ShipConfig, settings: dict[str, str], environment: str) -> dict[str, str]:
    addresses = {}
    preferences = {}
    claimed: set[tuple[str, int]] = set()
    result: dict[str, str] = {}
    for port in ports:
        default = settings.get(port.variable, "")
        host = re.fullmatch(r"((?:\[[0-9a-fA-F:.]+\]|[0-9.]+):)([0-9]+)", default)
        configured = port_number(host[2] if host else default)
        addresses[port.id] = host[1] if host and environment == "production" and isinstance(port.mapping, str) and port.mapping.startswith("${") else ""
        preferences[port.id] = (configured or port.default_host, port.protocol, configured is not None)
    for port in ports:
        fallback = suggest_ports(preferences, claimed)[port.id]
        label = f"{environment.capitalize()} host port for {_port_label(port, config)} · {port.target}/{port.protocol.upper()}"
        while True:
            answer = port_number(str(wizard.prompt(label, default=str(fallback))).strip())
            if answer is None:
                typer.echo("Enter a port number from 1 to 65535.", err=True)
            elif (port.protocol, answer) in claimed:
                typer.echo(f"Port {answer}/{port.protocol} is already assigned.", err=True)
            else:
                break
        claimed.add((port.protocol, answer))
        result[port.variable] = addresses[port.id] + str(answer)
        del preferences[port.id]
    return result


def _prompt_ports(config: ShipConfig, root: Path) -> tuple[ShipConfig, dict[str, dict[str, str]]]:
    previous = ShipConfig.lenient(root)
    base = replace(config, publish_ports=True, port_publishing=None)
    publishing: dict[str, list[str]] = {}
    settings: dict[str, dict[str, str]] = {}
    for environment in ("development", "production"):
        production = environment == "production"
        model = build_compose(base, root, production=production)
        available = available_ports(model["services"], production=production)
        if config.port_publishing is not None:
            defaults = []
            old_names = {name: key for key, name in previous.service_names.items()} if previous else {}
            for value in config.port_publishing[environment]:
                service, target = value.split(":", 1)
                key = old_names.get(service, service)
                defaults.append(f"{config.service_names.get(key, key)}:{target}")
        else:
            defaults = [port.id for port in available.values() if port.legacy and (not production or config.publish_ports)]
        if production:
            terminal.note("Published production ports may be public. Clear App HTTP to use a proxy on the Docker network.")
        labels = {key: f"{_port_label(port, config)} · {port.target}/{port.protocol.upper()}" for key, port in available.items()}
        selected = _select_many(f"Publish ports in {environment}", labels, [key for key in defaults if key in labels]) if labels else []
        ports = [available[key] for key in selected]
        if len({port.variable for port in ports}) != len(ports):
            raise ConfigError(f"Selected {environment} ports share a host port setting. Select only one endpoint per setting.")
        path = root / (".env.production" if production else ".env")
        if not production and not path.is_file():
            path = root / ".env.example"
        publishing[environment] = selected
        settings[environment] = _host_ports(ports, config, read_env(path), environment)
    return replace(config, port_publishing=publishing, publish_ports=False), settings


def resolve_config(root: Path, options: InitOptions) -> ShipConfig:
    """Combine flags, answers, the existing ship.json and detection into the new config."""
    existing = ShipConfig.lenient(root) if (root / "ship.json").exists() else None
    base = existing or ShipConfig(python=NEW_PROJECT_PYTHON)
    name = options.name or base.name or project_name(base, root)
    wizard.stage("Application")
    if interactive := options.interactive:
        if not options.name:
            name = str(wizard.prompt("Project name (keep stable after deployment)", default=name)).strip()

    registry = load_extensions(base)
    interactive = options.interactive

    if options.framework and options.framework not in registry.adapters:
        raise ConfigError(f"Unknown framework {options.framework!r}; use one of {', '.join(sorted(registry.adapters))}.")
    detected = _detect_framework(registry, root)
    framework = options.framework or (existing.framework if existing else detected.key)
    if interactive and not options.framework:
        framework = select("Select a framework", {key: adapter.label for key, adapter in registry.adapters.items()}, framework)
    adapter = registry.adapters[framework]

    suggested = existing.app if existing and existing.framework == framework else _default_app(adapter, root)
    app = options.app
    if app is None and interactive:
        app = str(wizard.prompt("App target (module:callable)", default=suggested or "main:app")).strip()
    app = app or suggested
    if not app:
        raise ConfigError(
            f"Could not find the {adapter.label} app to serve; pass it with --app, such as `--app main:app`."
        )

    # Suggest servers that can run this app: ASGI (FastAPI, Django's asgi.py) or WSGI (Flask, wsgi.py).
    interface = app_interface(replace(base, framework=framework, app=app), root, registry)
    compatible = registry.servers_for(interface)
    if options.server and options.server not in registry.servers:
        raise ConfigError(f"Unknown web server {options.server!r}; use one of {', '.join(sorted(registry.servers))}.")
    current = base.server if base.server and base.server in [item.key for item in compatible] else None
    server = options.server or current or compatible[0].key
    if interactive and not options.server:
        choices = {item.key: item.label + (" (recommended)" if index == 0 else "") for index, item in enumerate(compatible)}
        server = select(f"Select a web server for this {interface.upper()} app", choices, server)
    registry.server(replace(base, server=server), interface)  # Rejects a server that can't run this app.

    if framework != base.framework:
        registry = load_extensions(replace(base, framework=framework))
    wizard.stage("Services")
    services, additional = _resolve_services(base, options, registry)

    silo_image = options.silo_image or base.silo_image
    if options.silo_image and options.silo_image not in SILO_IMAGES:
        raise ConfigError("--silo-image must be standard or distroless.")
    if interactive and not options.silo_image and _silo_selected(services, additional):
        silo_image = _prompt_silo_image(silo_image)

    python = options.python or base.python
    if options.python:
        problem = problem_with(options.python)
        if problem:
            raise ConfigError(problem)
    elif interactive:
        python = _prompt_python(base.python)

    processes = {key: value for key, value in base.processes.items() if key not in (options.remove_processes or [])}
    for raw in options.process_options or []:
        key, sep, value = raw.partition("=")
        if not sep:
            raise ConfigError("--process requires NAME=COMMAND or NAME=JSON.")
        try:
            processes[key] = json.loads(value) if value.startswith(("{", "[")) else value
        except ValueError as exc:
            raise ConfigError(f"Invalid JSON process {key!r}.") from exc
    networks = None if options.clear_networks else options.networks if options.networks is not None else base.external_network
    if interactive:
        wizard.stage("Processes and networking")
        processes = {key: value for key, value in processes.items() if wizard.confirm(f"Keep process {key}?", default=True)}
        for key, value in process_suggestions(adapter, replace(base, framework=framework, app=app, services=services), root).items():
            if key not in processes and wizard.confirm(f"Run suggested process {key} in production?", default=False):
                processes[key] = value
        while wizard.confirm("Add a custom production process?", default=False):
            key = str(wizard.prompt("Process name")).strip()
            command = str(wizard.prompt("Process command")).strip()
            definition: dict[str, Any] = {"command": command}
            if wizard.confirm("Does this process receive HTTP or WebSocket traffic?", default=False):
                while (port := port_number(str(wizard.prompt("Container port")).strip())) is None:
                    terminal.warning("Enter a port number from 1 to 65535.")
                definition["http"] = {"port": port,
                    "role": str(wizard.prompt("HTTP role", default="websocket")),
                    "health": str(wizard.prompt("Healthy path (empty when unknown)", default="")) or None,
                    "urlSetting": str(wizard.prompt("Public URL setting name (empty when unknown)", default="")) or None}
            health = str(wizard.prompt("Healthcheck command (optional)", default="")).strip()
            if health:
                definition["healthcheck"] = health
            processes[key] = definition
    result = replace(
        base,
        name=name,
        node=options.node or base.node,
        processes=processes,
        external_network=networks,
        deploy_commands=list(options.deploy) if options.deploy is not None else base.deploy_commands,
        framework=framework,
        app=app,
        server=server,
        python=python,
        services=services,
        additional_services=additional,
        silo_image=silo_image,
        node_assets=base.node_assets if options.node_assets is None else options.node_assets,
        django_collectstatic=base.django_collectstatic and framework == "django",
    )
    if interactive:
        result = replace(result, service_names=_prompt_service_names(result, name))
        if options.networks is None and not options.clear_networks:
            current = ",".join(base.external_networks)
            answer = str(wizard.prompt("External networks (comma-separated, optional)", default=current)).strip()
            result = replace(result, external_network=[item.strip() for item in answer.split(",") if item.strip()] or None)
    checked, problems = ShipConfig.from_data(result.to_json())
    if problems:
        raise ConfigError(" ".join(problems))
    assert checked is not None
    return checked


def ensure_dockerignore(root: Path) -> None:
    path = root / ".dockerignore"
    existing = path.read_text(encoding="utf-8") if path.exists() else ""
    missing = [line for line in DOCKERIGNORE.splitlines() if line not in existing.splitlines()]
    if missing:
        with path.open("a", encoding="utf-8") as stream:
            if existing and not existing.endswith("\n"):
                stream.write("\n")
            stream.write("\n".join(missing) + "\n")
    current = path.read_text(encoding="utf-8")
    if not current.endswith(RELEASE_IGNORE_GUARD):
        current = current.replace(RELEASE_IGNORE_GUARD, "")
        path.write_text(current.rstrip("\n") + "\n" + RELEASE_IGNORE_GUARD, encoding="utf-8")


def ensure_gitignore(root: Path) -> None:
    """Merge the secret and generated-file rules into .gitignore without touching other entries."""
    path = root / ".gitignore"
    current = path.read_text(encoding="utf-8") if path.is_file() else ""
    lines = {line.strip() for line in current.splitlines()}
    missing = [rule for rule in GITIGNORE if rule not in lines and rule.lstrip("/") not in lines]
    if not missing:
        return
    header = "# Added by `ship init`: production secrets, release output and generated files.\n"
    with path.open("a", encoding="utf-8") as stream:
        if current and not current.endswith("\n"):
            stream.write("\n")
        if current:
            stream.write("\n")
        stream.write(header + "\n".join(missing) + "\n")


def _vite_reminder(root: Path, config: ShipConfig) -> str | None:
    package = root / "package.json"
    if config.services.get("frontend") != "node" or not package.is_file():
        return None
    try:
        data = json.loads(package.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    dependencies = {**data.get("dependencies", {}), **data.get("devDependencies", {})} if isinstance(data, dict) else {}
    if "vite" not in dependencies:
        return None
    node = config.service_names.get("node", "node")
    if config.port_publishing is not None and f"{node}:5173" not in config.port_publishing["development"]:
        return "Publish the Vite endpoint in development to reach the dev server and HMR from the host browser."
    for name in ("vite.config.js", "vite.config.ts", "vite.config.mjs", "vite.config.mts", "vite.config.cjs", "vite.config.cts"):
        config_file = root / name
        if config_file.is_file() and re.search(r"0\.0\.0\.0|host:\s*true", config_file.read_text(encoding="utf-8")):
            return None
    return ("Vite runs in the node container, so its dev server must bind 0.0.0.0 on the port Ship publishes "
            "for the page and its HMR WebSocket to reach the browser. Add this to your vite.config.js:\n\n" + VITE_SNIPPET)


def run_init(root: Path, options: InitOptions) -> int:
    # Redirected streams retain the simple prompt implementation, useful for scripts/tests.
    if not options.interactive:
        return _run_init(root, options)
    session = wizard.terminal_wizard()
    token = wizard.active.set(session)
    try:
        terminal.heading("Ship · Initialize project")
        while True:
            try:
                return _run_init(root, options)
            except wizard.Back:
                session.rewind()
    finally:
        wizard.active.reset(token)


def _run_init(root: Path, options: InitOptions) -> int:
    dockerfile = root / DOCKER_DIRECTORY / "Dockerfile"
    had_config = (root / "ship.json").exists()
    if dockerfile.exists() and not had_config and not options.force:
        raise ConfigError("docker/ship/Dockerfile already exists; use --force to replace it.")
    config = resolve_config(root, options)
    if not had_config and config.port_publishing is None:
        development = available_ports(build_compose(config, root)["services"], production=False)
        config = replace(config, port_publishing={
            "development": [port.id for port in development.values() if port.legacy],
            "production": [f"{config.app_service}:8000"],
        })
    host_ports = None
    if options.interactive:
        wizard.stage("Published ports")
        config, host_ports = _prompt_ports(config, root)
    # Validate the complete model before writing any project file.
    models = {"development": build_compose(config, root), "production": build_compose(config, root, production=True)}
    advice = setup_advice(config, root)
    for problem in (server_stub_problem(root, config), asset_stub_problem(root, config)):
        if problem and dockerfile.exists() and not options.force:
            raise ConfigError(problem)
    _show_plan(config, root, models, host_ports)
    if options.interactive and not wizard.confirm("Write configuration, templates and missing environment settings?", default=True):
        typer.echo("Initialization cancelled. No project files were written.")
        return 0
    terminal.note("Preparing Ship project files…")
    require_uv(interactive=options.interactive)
    published = publish_stubs(root, config, force=options.force)
    config.write(root)
    if archive_legacy_directory(root):
        typer.echo("Moved previous Docker files to docker/ship-legacy/. Review any customizations and update paths in your Compose override.")
    if not publish_launcher(root):
        typer.echo("Kept the existing project path `ship`. Use the installed `ship` command.")
    ensure_dockerignore(root)
    ensure_gitignore(root)
    previous_settings = {filename: read_env(root / filename) for filename in ENV_FILES}
    managed = ensure_environment(config, root, host_ports)
    for filename in ENV_FILES:
        rows = environment_rows(config, root, filename, previous_settings[filename], managed[filename])
        terminal.table(filename, ("Key", "Value", "Used for", "Status"), rows)
    for message in environment_warnings(config, root):
        terminal.warning(message)
    if not published:
        warning = stub_version_warning(root)
        if warning:
            terminal.warning(warning)
    reminder = _vite_reminder(root, config)
    dependencies = dependency_advice(config, root)
    if dependencies:
        terminal.table("Suggested application dependencies", ("Service", "Package"), dependencies)
        if (root / "pyproject.toml").is_file():
            terminal.note("Add the clients your app uses with `ship uv add PACKAGE`. Use `--dev` for test-only packages.")
        else:
            terminal.note("Add the clients your app uses to requirements.txt. Rebuild with `ship up` after changing dependencies.")
    if reminder or advice:
        terminal.heading("Application setup")
    if reminder:
        terminal.note(reminder, err=True)
    for item in advice:
        terminal.note(item.message, err=True)
    if published:
        terminal.success(f"Wrote ship.json and published docker/ship/ (python-ship {__version__}). "
                         "Run `ship up` to build and start the environment.")
    else:
        terminal.success("Updated ship.json and kept your docker/ship/Dockerfile. Run `ship up` to apply the changes.")
    return 0


def _show_plan(config: ShipConfig, root: Path, models: dict[str, dict[str, Any]],
               host_ports: dict[str, dict[str, str]] | None) -> None:
    rows = [("Project", config.name or root.name), ("Application", f"{config.framework} · {config.app} ({config.app_service})"),
            ("Runtime", f"Python {config.python} · {config.server or 'automatic server'}")]
    services = [f"{key} ({config.service_names[key]})" if key in config.service_names else key
                for key in config.services.values()]
    services.extend(f"{entry.service} ({config.service_names.get(f'{entry.service}-{entry.name}', entry.name)})"
                    for entry in config.additional_services)
    rows.append(("Services", ", ".join(services) or "App only"))
    for environment, model in models.items():
        development = environment == "development"
        values = read_env(root / (".env" if development else ".env.production"))
        values.update((host_ports or {}).get(environment, {}))
        ports = available_ports(model["services"], production=not development)
        published = []
        for port in ports.values():
            if port.legacy:
                value = values.get(port.variable, "")
                host = value if re.fullmatch(r"(?:(?:\[[0-9a-fA-F:.]+\]|[0-9.]+):)?[0-9]{1,5}", value) else str(port.default_host)
                published.append(f"{port.id} → {host}")
        rows.append((f"{environment.capitalize()} ports", ", ".join(published) or "None"))
    if config.processes:
        rows.append(("Production processes", ", ".join(config.processes)))
    if config.external_networks:
        rows.append(("External networks", ", ".join(config.external_networks)))
    if config.deploy_commands:
        rows.append(("Deploy commands", str(len(config.deploy_commands))))
    terminal.table("Review setup", ("Setting", "Selection"), rows)
    terminal.note("Writes ship.json, docker/ship/, the launcher, ignore files, and environment settings.")

